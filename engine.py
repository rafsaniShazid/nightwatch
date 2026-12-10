"""Per-night state, rule evaluation and the decision pipeline (Problem Statement §10)."""
import unicodedata
from datetime import datetime

from compiler import CompileError, compile_ruleset
from features import DHAKA, fact_value, graded_fact
from validate import MONEY_IN, MONEY_OUT, ApiError, parse_ts

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def is_num(v):
    return isinstance(v, int) and not isinstance(v, bool)


def same(a, b):
    return type(a) is type(b) and a == b if not (is_num(a) and is_num(b)) else a == b


def eval_cond(c, get):
    if "all" in c:
        return all(eval_cond(x, get) for x in c["all"])
    if "any" in c:
        return any(eval_cond(x, get) for x in c["any"])
    if "not" in c:
        return not eval_cond(c["not"], get)
    op, val = c["op"], c.get("value")
    v = get(c["fact"])
    if op == "is_missing":
        return v is None
    if v is None:
        return False
    if op in ("eq", "neq"):
        if is_num(v) != is_num(val) or (not is_num(v) and type(v) is not type(val)):
            return False
        return (v == val) if op == "eq" else (v != val)
    if op in ("gt", "gte", "lt", "lte"):
        if not is_num(v) or not is_num(val):
            return False
        return {"gt": v > val, "gte": v >= val, "lt": v < val, "lte": v <= val}[op]
    if op in ("in", "not_in"):
        if not isinstance(val, list):
            return False
        hit = any(same(v, x) for x in val)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(val, list):
            return False
        hv = unicodedata.normalize("NFC", v).lower()
        for x in val:
            if isinstance(x, str) and unicodedata.normalize("NFC", x).lower() in hv:
                return True
        return False
    return False


def facts_read(c, acc):
    if "all" in c:
        for x in c["all"]:
            facts_read(x, acc)
    elif "any" in c:
        for x in c["any"]:
            facts_read(x, acc)
    elif "not" in c:
        facts_read(c["not"], acc)
    else:
        if c["fact"] not in acc:
            acc.append(c["fact"])
    return acc


class Ruleset:
    def __init__(self, raw, compiled):
        self.default = raw.get("default") or {"decision": "APPROVE", "reason": "NONE"}
        rules = []
        for r, cr in zip(raw.get("rules", []), compiled):
            if not r.get("enabled", True):
                continue
            rules.append((r.get("priority", 0), r["id"], cr))
        rules.sort(key=lambda x: (x[0], x[1]))
        self.rules = [cr for _, _, cr in rules]
        self.facts = []
        for cr in self.rules:
            facts_read(cr["when"], self.facts)
        self.facts = [f for f in self.facts if graded_fact(f)]


def build_ruleset(raw):
    compiled = compile_ruleset(raw)  # raises CompileError
    return Ruleset(raw, compiled)


class Session:
    def __init__(self, ev):
        cfg = ev["config"]
        self.cfg = cfg
        self.capacity = cfg["hold_capacity_per_hour"]
        self.gap_ms = cfg["gap_timeout_ms"]
        self.accounts = {a["account_id"]: a for a in cfg["accounts"]}
        self.avail = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.frozen = set()
        self.holds_used = {}  # (date, hour) -> count
        self.open_holds = {}  # seq -> event
        self.fraud_payees = set()
        self.history = []  # (event, ts_epoch)
        self.by_seq = {}  # seq -> (event, response)
        raw_default = (cfg.get("rules") or {}).get("default") or {"decision": "APPROVE", "reason": "NONE"}
        self.ruleset = Ruleset({"default": raw_default, "rules": []}, [])

    # ---- processing of one valid, new, in-order event ----
    def process(self, ev):
        t = parse_ts(ev["ts"])
        typ = ev["type"]
        status, body = 200, None
        if typ == "SESSION_START":
            try:
                self.ruleset = build_ruleset(self.cfg["rules"])
                body = dict(ACK)
            except CompileError:
                status, body = 422, {"error": "COMPILATION_FAILED"}
        elif typ == "RULES_UPDATE":
            try:
                self.ruleset = build_ruleset(ev["rules"])
                body = dict(ACK)
            except CompileError:
                status, body = 422, {"error": "COMPILATION_FAILED"}
        elif typ == "ANALYST_VERDICT":
            self.verdict(ev)
            body = dict(ACK)
        elif typ in MONEY_IN:
            acc = ev["account_id"]
            self.avail[acc] += ev["amount"]
            body = {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                    "actions": [], "balance_after": self.avail[acc], "facts": {},
                    "explanation": f"Incoming {typ} of {ev['amount']} Taka credited; money coming in is always approved."}
        elif typ in MONEY_OUT:
            body = self.money_out(ev, t)
        else:
            body = dict(ACK)
        self.history.append((ev, t))
        self.by_seq[ev["seq"]] = (ev, body)
        return status, body

    def money_out(self, ev, t):
        acc = ev["account_id"]
        amt = ev["amount"]
        if acc in self.frozen:
            return {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [],
                    "actions": [], "balance_after": self.avail[acc], "facts": {},
                    "explanation": f"Declined: account {acc} is frozen."}
        if self.avail[acc] < amt:
            return {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [],
                    "actions": [], "balance_after": self.avail[acc], "facts": {},
                    "explanation": f"Declined: available balance {self.avail[acc]} is lower than {amt}."}
        cache = {}

        def get(name):
            if name not in cache:
                cache[name] = fact_value(name, ev, t, self)
            return cache[name]

        rs = self.ruleset
        matched = []
        for cr in rs.rules:
            if eval_cond(cr["when"], get):
                matched.append(cr)
                if cr["stop"]:
                    break
        facts = {f: get(f) for f in rs.facts}
        if matched:
            decision = max((m["then"]["decision"] for m in matched), key=lambda d: SEVERITY[d])
            reasons = []
            for m in matched:
                r = m["then"]["reason"]
                if r != "NONE" and r not in reasons:
                    reasons.append(r)
            reasons = reasons or ["NONE"]
        else:
            decision = rs.default.get("decision", "APPROVE")
            reasons = [rs.default.get("reason", "NONE")]
        mids = [m["id"] for m in matched]
        # step 5: hold capacity
        if decision == "HOLD":
            dt = datetime.fromtimestamp(t, DHAKA)
            hk = (dt.date().isoformat(), dt.hour)
            if self.holds_used.get(hk, 0) >= self.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.holds_used[hk] = self.holds_used.get(hk, 0) + 1
        # step 6: freeze
        actions = []
        if decision == "DECLINE" and any(m["then"]["decision"] == "DECLINE" and m["then"].get("freeze") for m in matched):
            actions = [{"type": "FREEZE", "account_id": acc}]
            self.frozen.add(acc)
        # step 7: money effect
        if decision == "APPROVE":
            self.avail[acc] -= amt
            if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
                self.avail[ev["counterparty"]["account_id"]] += amt
        elif decision == "HOLD":
            self.avail[acc] -= amt
            self.open_holds[ev["seq"]] = ev
        fact_txt = ", ".join(f"{k}={v}" for k, v in facts.items())
        expl = f"{decision} by {', '.join(mids) if mids else 'default rule'} ({', '.join(reasons)})"
        expl += f"; facts: {fact_txt}." if fact_txt else "."
        return {"decision": decision, "reason_codes": reasons, "matched_rules": mids,
                "actions": actions, "balance_after": self.avail[acc], "facts": facts,
                "explanation": expl}

    def verdict(self, ev):
        ref = ev["ref_seq"]
        if ref not in self.by_seq:
            return
        orig, body = self.by_seq[ref]
        if ref in self.open_holds:
            del self.open_holds[ref]
            if ev["verdict"] == "FRAUD":
                self.avail[orig["account_id"]] += orig["amount"]
            else:
                if orig["type"] == "TRANSFER" and orig["rail"] == "INTERNAL":
                    self.avail[orig["counterparty"]["account_id"]] += orig["amount"]
        if ev["verdict"] == "FRAUD" and orig["type"] == "TRANSFER":
            from features import tkey
            self.fraud_payees.add(tkey(orig["counterparty"]["account_id"]))
