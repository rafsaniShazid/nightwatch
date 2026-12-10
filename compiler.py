"""Deterministic compiler: the desk's spoken English rule text -> exact rule (Rule Language §1).

Approach:
1. Protect quoted values, fixed phrases ("or more", the four outgoing kinds, value lists) as tokens.
2. Pull the outcome (decision, reason, freeze, stop) out of the text with the fixed outcome words.
3. Parse what is left into all / any / not groups with a small backtracking parser that follows the
   desk's grouping words ("both ... and", "either ... or", "three things:", "it is not the case that").
4. Turn each leaf into (fact, op, value): find the comparison words, then map the remaining words to
   exactly one keyword of the table. Unknown features map to a name outside the table (always missing).
Anything that cannot be parsed raises CompileError -> 422.
"""
import re
from functools import lru_cache


class CompileError(Exception):
    pass


ENUM_WORDS = {
    "npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL",
    "online": "ONLINE", "pos": "POS", "point of sale": "POS",
    "fraud": "FRAUD", "legit": "LEGIT", "legitimate": "LEGIT",
    "student": "STUDENT", "students": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
    "elderly": "ELDERLY", "expat_family": "EXPAT_FAMILY", "expat family": "EXPAT_FAMILY",
    "expat-family": "EXPAT_FAMILY", "general": "GENERAL",
    "18-25": "18-25", "26-35": "26-35", "36-45": "36-45", "46-59": "46-59", "60+": "60+",
}
TYPE_WORDS = {
    "transfer": "TRANSFER", "mfs cash-out": "MFS_CASHOUT", "mfs cashout": "MFS_CASHOUT",
    "card payment": "CARD_TXN", "bill payment": "BILL_PAY", "login": "LOGIN",
    "salary credit": "SALARY_CREDIT", "incoming remittance": "REMITTANCE_IN",
}
EL = r"(?:«\d+»|18-25|26-35|36-45|46-59|60\+|the number -?\d+|the string «\d+»|-?\d+(?![\d-])|true|false|null|npsb|beftn|rtgs|internal|online|pos|fraud|legit|students?|salaried|business|elderly|expat[_ -]family|general|18-25|26-35|36-45|46-59|60\+)"
SEP = r"(?:,? and |,? or |, )"

REASONS = [
    (r"as (?:an )?account takeover", "ACCOUNT_TAKEOVER"),
    (r"as (?:a )?mule activity", "MULE_ACTIVITY"),
    (r"as (?:an? )?social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    (r"as (?:a )?card testing", "CARD_TESTING"),
    (r"as (?:a )?dormant reactivation", "DORMANT_REACTIVATION"),
    (r"with no fraud reason", "NONE"),
]


class Ctx:
    def __init__(self):
        self.strings = []
        self.lists = []


def parse_value(tok, ctx):
    tok = tok.strip()
    m = re.fullmatch(r"(?:the string )?«(\d+)»", tok)
    if m:
        return ctx.strings[int(m.group(1))]
    m = re.fullmatch(r"(?:the number )?(-?\d+)", tok)
    if m:
        return int(m.group(1))
    if tok == "true":
        return True
    if tok == "false":
        return False
    if tok == "null":
        return None
    if tok in ENUM_WORDS:
        return ENUM_WORDS[tok]
    if tok in TYPE_WORDS:
        return TYPE_WORDS[tok]
    raise CompileError(f"value {tok!r}")


def normalize(text, ctx):
    t = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')

    def qs(m):
        ctx.strings.append(m.group(1))
        return f"«{len(ctx.strings) - 1}»"

    t = re.sub(r'"([^"]*)"', qs, t)
    t = t.lower()
    t = re.sub(r"\s+", " ", t)
    t = t.replace("cash-outs", "cash-out").replace("cashouts", "cash-out").replace("cash outs", "cash-out")
    t = t.replace("cash out", "cash-out")
    # four outgoing kinds
    t = re.sub(r"\(?(?:an? )?transfers?, (?:an? )?mfs cash-out, (?:an? )?card payments?,? (?:or|and) (?:an? )?bill payments?\)?",
               " outkinds ", t)
    t = re.sub(r"transfers? or (?:an? )?mfs cash-out", "trcash", t)
    t = re.sub(r"transfers? or logins?", "trlogin", t)
    t = re.sub(r"logins? or transfers?", "trlogin", t)
    # empty lists
    t = re.sub(r"(?:is )?(one|none) of an empty list of values,? which is (?:never|always) true",
               lambda m: _addlist(ctx, m.group(1) == "none", []), t)
    t = re.sub(r"contains any of an empty list of values,? which is never true",
               lambda m: _addlist(ctx, "ca", []), t)
    t = re.sub(r"all of an empty list of conditions (?:are|is) met,? which is always true", " emptyall ", t)
    t = re.sub(r"any (?:one )?of an empty list of conditions (?:is|are) met,? which is never true", " emptyany ", t)
    # contains_any lists
    t = re.sub(r"contains any of these,? ignoring case:? (" + EL + r"(?:" + SEP + EL + r")*)",
               lambda m: _addlist(ctx, "ca", _split_els(m.group(1), ctx)), t)
    # in / not_in lists
    t = re.sub(r"(?:is |are )?(one|none) of (?:these(?: values)?|the following|the values)?:? ?(" + EL + r"(?:" + SEP + EL + r")*)",
               lambda m: _addlist(ctx, m.group(1) == "none", _split_els(m.group(2), ctx)), t)
    t = re.sub(r"is missing or null", " ismissingnull ", t)
    t = re.sub(r" or more\b(?! than)", " ormore", t)
    t = re.sub(r" or (?:less|fewer)\b(?! than)", " orless", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _split_els(s, ctx):
    parts = re.findall(EL, s)
    return [parse_value(p, ctx) for p in parts]


def _addlist(ctx, kind, vals):
    ctx.lists.append((kind, vals))
    return f" list{len(ctx.lists) - 1} "


def extract_outcome(t):
    m = re.search(r"\b(approve|hold|decline) it\b", t)
    if not m:
        raise CompileError("no decision")
    decision = m.group(1).upper()
    reason = None
    for pat, code in REASONS:
        if re.search(pat, t):
            reason = code
            break
    if reason is None:
        raise CompileError("no reason")
    freeze = bool(re.search(r"freeze the account", t))
    if re.search(r"(?:don't|do not|dont) check any further rules", t):
        stop = True
    elif re.search(r"keep checking the rest", t):
        stop = False
    else:
        raise CompileError("no stop")
    # strip outcome words
    c = t
    c = re.sub(r"\b(?:then )?(?:approve|hold|decline) it(?: for (?:the )?analysts?(?: to review| review)?)?", " | ", c)
    for pat, _ in REASONS:
        c = re.sub(pat, " | ", c)
    c = re.sub(r"(?:and )?freeze the account", " | ", c)
    c = re.sub(r"(?:once (?:that|this|it|the rule) (?:matches|has matched|fires),? |if (?:that|this|it) matches,? |when (?:that|this|it) matches,? )?(?:and )?(?:don't|do not|dont) check any further rules", " | ", c)
    c = re.sub(r"(?:and )?keep checking the rest", " | ", c)
    # condition = the largest chunk between outcome markers
    chunks = [x for x in c.split("|")]
    chunks = [re.sub(r"^[\s,.;:]+|[\s,.;:]+$", "", x) for x in chunks]
    chunks = [x for x in chunks if re.search(r"[a-z0-9«]", x)]
    if not chunks:
        cond = "emptyall"
    else:
        cond = max(chunks, key=len)
    cond = re.sub(r"^(?:and |then |,|\.|\s)+", "", cond)
    cond = re.sub(r"^(?:if|when|whenever|in case|provided that)\b,?\s*", "", cond)
    cond = re.sub(r"\b(?:then|and)$", "", cond).strip(" ,.;:")
    then = {"decision": decision, "reason": reason, "freeze": freeze if decision == "DECLINE" else False}
    return cond, then, stop


LEAD = re.compile(r"^(?:and |or |also |then |plus |as well as |in addition,? |on top of (?:both of |all of |each of )?(?:those|that|these|this|them),? |besides that,? )+")
ALL_PRE = re.compile(r"^(?:all of (?:these|the following)(?: (?:\w+ )?(?:things|conditions))?(?: (?:are true|hold|are met|apply|come together|are all true))?|(?:two|three|four|five|six|seven|\d+) (?:things|conditions)(?: (?:are true|hold|come together|at once|all hold|are all true|are met|apply))?(?: at once| together)?|all of these)\s*:\s*")
ANY_PRE = re.compile(r"^(?:any one of (?:these|the following)(?: (?:\w+ )?(?:things|conditions))?(?: (?:is true|holds|is met|applies))?|any of (?:these|the following)(?: (?:\w+ )?(?:things|conditions))?(?: (?:is true|holds|is met|applies))?|at least one of (?:these|the following)(?: (?:\w+ )?(?:things|conditions))?(?: (?:is true|holds|is met|applies))?|one of these(?: (?:\w+ )?(?:things|conditions))?(?: (?:is true|holds|is met|applies))?)\s*:\s*")
AND_SEPS = [";", ", and ", " and ", ", "]
OR_SEPS = [";", ", or ", " or ", ", "]


def clean(s):
    s = s.strip(" ,.;:")
    prev = None
    while prev != s:
        prev = s
        s = LEAD.sub("", s).strip(" ,.;:")
        s = re.sub(r"(?: and| or)$", "", s).strip(" ,.;:")
    return s


class Parser:
    def __init__(self, ctx):
        self.ctx = ctx
        self.memo = {}

    def parse(self, s, allow_split=True):
        s = clean(s)
        key = (s, allow_split)
        if key in self.memo:
            return self.memo[key]
        self.memo[key] = None
        r = self._parse(s, allow_split)
        self.memo[key] = r
        return r

    def _parse(self, s, allow_split):
        if not s:
            return None
        if s == "emptyall":
            return {"all": []}
        if s == "emptyany":
            return {"any": []}
        grouped = bool(ALL_PRE.match(s) or ANY_PRE.match(s) or s.startswith("both ") or s.startswith("either "))
        if allow_split and not grouped:
            for seps, kind in ((AND_SEPS, "all"), (OR_SEPS, "any")):
                items = self.split_list(s, seps, min_items=2)
                if items:
                    return {kind: items}
        m = re.match(r"^it(?:'s| is) not the case that,? ", s)
        if m:
            inner = self.parse(s[m.end():], allow_split=False)
            if inner is not None:
                return {"not": inner}
        m = ALL_PRE.match(s)
        if m:
            items = self.split_list(s[m.end():], AND_SEPS)
            if items:
                return {"all": items}
        m = ANY_PRE.match(s)
        if m:
            items = self.split_list(s[m.end():], OR_SEPS)
            if items:
                return {"any": items}
        if s.startswith("both "):
            pair = self.split_two(s[5:], [", and ", " and "])
            if pair:
                return {"all": pair}
        if s.startswith("either "):
            pair = self.split_two(s[7:], [", or ", " or "])
            if pair:
                return {"any": pair}
        try:
            return parse_leaf(s, self.ctx)
        except CompileError:
            return None

    def split_two(self, s, seps):
        for sep in seps:
            start = 0
            while True:
                i = s.find(sep, start)
                if i < 0:
                    break
                a = self.parse(s[:i], allow_split=False)
                if a is not None:
                    b = self.parse(s[i + len(sep):], allow_split=False)
                    if b is not None:
                        return [a, b]
                start = i + 1
        return None

    def split_list(self, s, seps, min_items=1):
        res = self._split_list(clean(s), tuple(seps))
        if res and len(res) >= min_items:
            return res
        return None

    @lru_cache(maxsize=None)
    def _split_list_cached(self, s, seps):
        return self._split_list(s, seps)

    def _split_list(self, s, seps):
        whole = self.parse(s, allow_split=False)
        # prefer splitting at the earliest separator that yields valid parts
        positions = []
        for sep in seps:
            start = 0
            while True:
                i = s.find(sep, start)
                if i < 0:
                    break
                positions.append((i, sep))
                start = i + 1
        positions.sort()
        for i, sep in positions:
            a = self.parse(s[:i], allow_split=False)
            if a is None:
                continue
            rest = self._split_list(clean(s[i + len(sep):]), seps)
            if rest:
                return [a] + rest
        if whole is not None:
            return [whole]
        return None


# ---------------- leaves ----------------

NUM = r"(?:the number )?(-?\d+)"


def find_comparator(s, ctx):
    """Return (op, value, residual_text) or None."""
    m = re.search(r"\blist(\d+)\b", s)
    if m:
        kind, vals = ctx.lists[int(m.group(1))]
        op = "contains_any" if kind == "ca" else ("not_in" if kind is True else "in")
        r = s[:m.start()] + s[m.end():]
        r = re.sub(r"\b(?:is|are|was)\s*$", "", r.strip())
        return op, vals, r
    m = re.search(r"\bismissingnull\b", s)
    if m:
        r = s[:m.start()] + s[m.end():]
        r = re.sub(r"\b(?:is|are|was)\s*$", "", r.strip())
        return "is_missing", None, r
    m = re.search(r"\b(?:is not equal to|is something other than|does not equal|is not) (" + EL + r")", s)
    if m:
        return "neq", parse_value(m.group(1), ctx), s[:m.start()] + s[m.end():]
    pats = [
        (r"\b(?:at least|no less than|not less than) " + NUM, "gte", None),
        (r"\b(?:no more than|at most|not more than) " + NUM, "lte", None),
        (r"\bmore than " + NUM, "gt", None),
        (r"\b(?:less|fewer) than " + NUM, "lt", None),
        (r"(?<![\w-])" + NUM + r"((?: [a-z']+){0,3}) ormore\b", "gte", 2),
        (r"(?<![\w-])" + NUM + r"((?: [a-z']+){0,3}) orless\b", "lte", 2),
    ]
    found = []
    for pat, op, keep in pats:
        for m in re.finditer(pat, s):
            found.append((m, op, keep))
    if found:
        found = [f for f in found if not any(
            (g[0].start() <= f[0].start() and f[0].end() <= g[0].end()) and (g[0].span() != f[0].span())
            for g in found)]
        if len(found) > 1:
            # keep the non-overlapping distinct ones; more than one comparison -> not a single leaf
            spans = {(f[0].start(), f[0].end()) for f in found}
            if len(spans) > 1:
                raise CompileError("two comparisons in one leaf")
        m, op, keep = found[0]
        mid = m.group(keep) if keep else ""
        r = s[:m.start()] + (mid or "") + s[m.end():]
        return op, int(m.group(1)), r
    m = re.search(r"\b(?:is equal to|equals|is exactly|is|was|are|of|=) (" + EL + r")$", s)
    if m:
        return "eq", parse_value(m.group(1), ctx), s[:m.start()]
    m = re.search(r"\b(?:(?:is |was |gets |got )?(?:sent|made|paid|routed|moved)|goes|go|going|went|travels|runs|moves) (?:by|over|via|on|through|using) (?:the )?(npsb|beftn|rtgs|internal)\b", s)
    if m:
        return "eq", ENUM_WORDS[m.group(1)], s[:m.start()] + " rail " + s[m.end():]
    return None


def window_of(r):
    m = re.search(r"(\d+) minutes? (?:before|prior|leading)", r) or re.search(r"(?:last|past|previous|preceding) (\d+) minutes?", r)
    return int(m.group(1)) if m else None


def includes_current(r):
    if re.search(r"not (?:counting|including)|excluding|leaving out|other than this", r):
        return False
    return bool(re.search(r"includ|counting this|this one too|this one counts|as well as this|this one itself|plus this|along with this|this one also", r))


def feature_for(r):
    """Map a residual phrase about history to a feature keyword, or None if it is not about history."""
    n = window_of(r)
    inc = includes_current(r)
    distinct = bool(re.search(r"different|distinct|unique|separate", r))
    mx = bool(re.search(r"largest|biggest|highest|maximum|\bmax\b|most expensive", r))
    sm = bool(re.search(r"\bsum\b|\btotal\b|combined|added up|add up|altogether", r))
    since = bool(re.search(r"\bago\b|\bsince\b|minutes have passed|minutes passed|how long|how many minutes", r))
    last = bool(re.search(r"\b(?:latest|last|previous|most recent|earlier)\b", r))
    failed = bool(re.search(r"fail|unsuccessful|did not work|didn't work|wrong password", r))
    succ = bool(re.search(r"success|worked|logged in", r)) and not failed
    card = "card" in r
    cash = "cash-out" in r
    bill = "bill" in r
    out = "outkinds" in r or "outgoing payment" in r
    trcash = "trcash" in r
    trlogin = "trlogin" in r
    transfer = "transfer" in r
    login = bool(re.search(r"log ?in|logged|sign ?in", r))
    sim = "sim" in r
    devchg = bool(re.search(r"device change|changed (?:their |the |its )?device|moved (?:the account|their account|it) |switched (?:their |the )?device|change of device", r))
    reset = bool(re.search(r"password", r)) or "reset" in r
    benef = bool(re.search(r"beneficiar|saved (?:this|the) payee|added (?:this|the) payee", r))
    payee = bool(re.search(r"payee|recipient|receiving account|same counterparty|to the same account", r))
    device = "device" in r
    customer = "customer" in r
    big = "bigfilter" in r
    small = "smallfilter" in r
    memo = bool(re.search(r"memo|\bnote\b|wrote", r))
    method = "method" in r or "how the password" in r or "how it was reset" in r

    def win(name_by_n):
        return name_by_n.get(n, "x.undefined")

    if benef and since:
        return "counterparty.mins_since_beneficiary_add"
    if out:
        if n is None and (since or last):
            return "f.mins_since_out"
        if sm:
            if n == 30 and inc:
                return "f.out_sum_30m_inc"
            return win({15: "f.out_sum_15m", 30: "f.out_sum_30m", 60: "f.out_sum_60m", 90: "f.out_sum_90m"})
        if n is not None:
            return win({10: "f.out_count_10m", 15: "f.out_count_15m", 20: "f.out_count_20m",
                        25: "f.out_count_25m", 30: "f.out_count_30m", 60: "f.out_cnt_60m"})
        return None
    if trcash:
        if memo:
            return "f.last_out_memo"
        if n is not None:
            return win({60: "f.dev_big_60m"}) if (device or big) else "x.undefined"
    if trlogin:
        if distinct or (device and customer):
            return win({60: "f.dev_people_60m"})
        if n is not None:
            return win({60: "f.cust_amt_60m"})
    if card and n is not None:
        if mx:
            return win({120: "f.card_max_120m", 30: "f.card_max_30m"})
        if small:
            return win({10: "f.small_card_10m"})
        return win({30: "f.card_30m", 5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m"})
    if cash and n is not None:
        if distinct or "agent" in r:
            return win({90: "f.agents_90m"})
        if mx:
            return win({45: "f.cash_max_45m"})
        if n == 60:
            return "f.cash_count_60m"
        return win({10: "f.cashouts_10m"})
    if bill and n is not None:
        return win({20: "f.bills_20m"})
    if transfer and memo and (last or n is None) and not trcash:
        return "f.last_memo"
    if transfer and n is not None:
        if mx:
            return win({60: "f.tr_max_60m"})
        if sm:
            return win({90: "f.out_new_sum_90m"})
        if distinct or payee or "sender" in r or "account" in r:
            if n == 60:
                return "f.senders_to_cp_60m" if inc else "f.payers_60m"
            return win({30: "f.cp_senders_30m", 15: "f.senders_15m"})
        return "x.undefined"
    if login:
        if n is not None:
            if distinct and device:
                return win({60: "f.devices_60m"})
            if failed and device and not customer:
                return win({30: "f.dev_fail_30m"})
            if failed:
                return win({25: "f.failed_25m", 20: "f.failed_logins_20m", 30: "f.failed_logins_30m",
                            45: "f.failed_logins_45m", 60: "f.failed_logins_60m"})
            return "x.undefined"
        if since:
            if failed:
                return "f.mins_since_fail"
            return "f.mins_since_login"
    if sim and (since or n is None):
        return "f.mins_since_sim_swap"
    if (devchg or ("new device" in r and last)) and not re.search(r"old device|previous device|device before", r):
        if since:
            return "f.mins_since_device_change"
        return "f.new_device"
    if reset and "password" in r:
        if since:
            return "f.mins_since_reset"
        if method and (last or "earlier" in r):
            return "f.last_reset_method"
    if n is not None:
        return "x.undefined"
    return None


def field_for(r, value):
    if re.search(r"balance|could still spend|available", r):
        return "account.balance"
    if re.search(r"\bhour\b|o'clock", r):
        return "txn.hour"
    if re.search(r"percent|%|percentage", r):
        return "txn.amount_pct_of_monthly_avg"
    if "first paid" in r or "first sent" in r:
        if "days" in r:
            return "counterparty.first_seen_days"
        return "event.counterparty.first_seen"
    if "confirmed" in r:
        return "counterparty.confirmed_fraud"
    if re.search(r"never paid|new payee|payee is new|paid before|not paid", r):
        return "counterparty.is_new"
    if "home" in r and isinstance(value, bool):
        return "txn.geo_is_home"
    if re.search(r"average monthly|monthly average", r):
        return "event.customer.avg_monthly_out"
    if "segment" in r:
        return "event.customer.segment"
    if re.search(r"age band|age group|\baged?\b", r) and "account" not in r:
        return "event.customer.age_band"
    if re.search(r"(?:opened|account age|account is|old)", r) and "days" in r and "active" not in r:
        return "event.customer.account_age_days"
    if "active" in r:
        return "event.customer.last_active_days"
    if "home" in r:
        return "event.customer.home_geo"
    if "beneficiar" in r or re.search(r"saved payee|added payee|payee (?:being )?(?:saved|added)", r):
        if "bank" in r:
            return "event.beneficiary.bank"
        if "name" in r:
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"
    if "merchant" in r or "sells" in r:
        if "categor" in r or "sells" in r:
            return "event.merchant.category"
        if "country" in r:
            return "event.merchant.country"
        return "event.merchant.id"
    if "payee" in r or "counterparty" in r or "recipient" in r:
        if "bank" in r:
            return "event.counterparty.bank"
        if "name" in r:
            return "event.counterparty.name"
        return "event.counterparty.account_id"
    if re.search(r"memo|\bnote\b|wrote", r):
        return "event.memo"
    if "rail" in r:
        return "event.rail"
    if "agent" in r:
        return "event.agent_id"
    if "card" in r and not re.search(r"entry|how the card", r):
        return "event.card_id"
    if re.search(r"entry mode|how the card|online or|point of sale", r):
        return "event.entry_mode"
    if "bill" in r:
        return "event.biller_category"
    if re.search(r"salary|who paid", r):
        return "event.source"
    if "remittance" in r or ("country" in r and "came from" in r) or "source country" in r:
        return "event.source_country"
    if re.search(r"old device|previous device|device before", r):
        return "event.old_device_id"
    if re.search(r"new device|device after", r):
        return "event.new_device_id"
    if "method" in r or "how the password" in r:
        return "event.method"
    if "device" in r:
        return "event.device_id"
    if re.search(r"login (?:worked|succeeded|success)|whether the login|success", r):
        return "event.success"
    if "verdict" in r:
        return "event.verdict"
    if "ref" in r and "seq" in r:
        return "event.ref_seq"
    if re.search(r"event type|type of (?:the )?event|kind of event", r):
        return "event.type"
    if re.search(r"\bgeo\b|city|district|place|where|location", r):
        return "event.geo"
    if "customer" in r and ("id" in r or "identifier" in r or isinstance(value, str)):
        return "event.customer.id"
    if "account" in r and isinstance(value, str):
        return "event.account_id"
    if "amount" in r or "taka" in r or "payment is" in r or "size" in r:
        return "event.amount"
    return None


SEG_WORDS = r"(elderly|students?|salaried|business|expat[_ -]family|general)"


def parse_leaf(s, ctx):
    s = s.strip()
    if re.match(r"^(?:both|either|it(?:'s| is) not the case|all of|any one of|any of|at least one of|one of these|\w+ things)\b", s):
        raise CompileError("group start in leaf")
    m = re.fullmatch(r"(?:the )?customer (?:is |belongs to |falls in )?(?:in |from )?(?:the |an? )?" + SEG_WORDS + r"(?: segment| customers?)?", s)
    if m:
        return {"fact": "event.customer.segment", "op": "eq", "value": ENUM_WORDS[m.group(1).replace("-", " ").replace("_", " ") if m.group(1).startswith("expat") else m.group(1)]}
    m = re.fullmatch(r"(?:the |this )?(?:card (?:payment )?(?:was |is )?(?:used |made |entered )?)(online|at (?:a |the )?point of sale|in person at (?:a |the )?point of sale|at a pos terminal)", s)
    if m:
        return {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE" if m.group(1) == "online" else "POS"}
    if re.fullmatch(r"(?:the |this )?(?:payee|recipient)(?: account)? is (?:a )?new(?: payee| one)?", s):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    m = re.fullmatch(r"(?:the |this )?customer (?:is |was )?aged (18-25|26-35|36-45|46-59|60\+)", s)
    if m:
        return {"fact": "event.customer.age_band", "op": "eq", "value": m.group(1)}
    if re.search(r"never paid|has not paid .* before|hasn't paid .* before", s) and not re.search(r"\b(?:true|false|\d+)\b|list\d|ismissingnull", s):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    # implicit booleans
    if re.fullmatch(r"(?:it'?s |it is |this is )?(?:a |the )?(?:transfer )?(?:is )?(?:going |sent )?to a payee (?:that |whom |who )?(?:they|the customer|this customer|he|she) (?:have|has) never paid before", s) \
            or re.search(r"(?:payee|recipient) (?:that |whom |who )?(?:they|the customer|this customer) (?:have|has) never paid(?: before)?$", s):
        if not re.search(r"\b(?:is|equals) (?:true|false)\b", s):
            return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if re.search(r"(?:payee|recipient) (?:that |whom |who )?(?:they|the customer|this customer) (?:have|has) (?:already )?paid before$", s):
        return {"fact": "counterparty.is_new", "op": "eq", "value": False}
    if re.search(r"(?:payee|recipient|payee's account) (?:has been|was|is) confirmed (?:as )?(?:a )?(?:fraudster|fraud)", s) and not re.search(r"\b(?:true|false)$", s):
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}
    m = re.fullmatch(r"(?:it'?s|it is|this is|the event is|the payment is) an? (transfer|mfs cash-out|card payment|bill payment)", s)
    if m:
        return {"fact": "event.type", "op": "eq", "value": TYPE_WORDS[m.group(1)]}

    # pre-mark fixed filters
    s2 = s
    if "device" in s2:
        s2 = re.sub(r"(?:of |worth |for |amounting to )(?:at least 10000|no less than 10000|10000(?: taka)? ormore)(?: taka)?", " bigfilter ", s2)
    if "card" in s2:
        s2 = re.sub(r"(?:of |worth |for |amounting to )(?:at most 100|no more than 100|100(?: taka)? orless)(?: taka)?(?![\d])", " smallfilter ", s2)
    comp = find_comparator(s2, ctx)
    if comp is None:
        raise CompileError(f"no comparison in {s!r}")
    op, value, r = comp
    r = re.sub(r"\s+", " ", r).strip()
    if re.search(r" and | or |;", r):
        raise CompileError(f"connective left in leaf {r!r}")
    fact = feature_for(r)
    if fact is None:
        fact = field_for(r, value if not isinstance(value, list) else (value[0] if value else None))
    if fact is None:
        if re.search(r" and | or |,|;", r):
            raise CompileError(f"no fact for {r!r}")
        fact = "x.undefined"  # something the keyword table does not define: always missing
    if fact == "event.customer.age_band" and op == "gte" and value == 60:
        op, value = "eq", "60+"
    if fact == "event.customer.segment" and isinstance(value, str):
        value = ENUM_WORDS.get(value.lower(), value)
    return {"fact": fact, "op": op, "value": value}


def compile_text(text):
    ctx = Ctx()
    t = normalize(text, ctx)
    cond, then, stop = extract_outcome(t)
    p = Parser(ctx)
    when = p.parse(cond)
    if when is None:
        raise CompileError(f"cannot parse condition: {cond!r}")
    return when, then, stop


def compile_ruleset(raw):
    out = []
    for r in raw.get("rules", []):
        if not r.get("enabled", True):
            out.append({"id": r["id"], "when": {"any": []}, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False})
            continue
        try:
            when, then, stop = compile_text(r["text"])
        except CompileError:
            raise
        except Exception as e:
            raise CompileError(str(e))
        out.append({"id": r["id"], "when": when, "then": then, "stop": stop})
    return out
