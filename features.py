"""Built-in facts and features (Rule Language §1.5, §1.6 and the keyword table)."""
from datetime import datetime, timedelta, timezone

from validate import MONEY_OUT, parse_ts

DHAKA = timezone(timedelta(hours=6))
OUT = MONEY_OUT  # TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY


def get_path(ev, path):
    cur = ev
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def key_of(ev, key):
    if key == "account":
        return ev.get("account_id")
    if key == "customer":
        c = ev.get("customer")
        return c.get("id") if isinstance(c, dict) else None
    if key == "card":
        return ev.get("card_id")
    if key == "device":
        return ev.get("device_id")
    if key == "payee":
        cp = ev.get("counterparty")
        return cp.get("account_id") if isinstance(cp, dict) else None
    return None


def tkey(v):
    return (type(v).__name__, v)


# spec: (kind, types, key, window_minutes, include_current, filter, field)
#  kind: count | sum | max | distinct | since | last
def _failed(e):
    return e.get("success") is False


def _succ(e):
    return e.get("success") is True


def _big(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a >= 10000


def _small(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a <= 100


def _newpayee(e):
    cp = e.get("counterparty")
    return isinstance(cp, dict) and cp.get("first_seen") is None


FEATURES = {
    "f.agents_90m": ("distinct", {"MFS_CASHOUT"}, "account", 90, True, None, "agent_id"),
    "f.bills_20m": ("count", {"BILL_PAY"}, "account", 20, False, None, None),
    "f.card_30m": ("count", {"CARD_TXN"}, "card", 30, False, None, None),
    "f.card_cnt_5m": ("count", {"CARD_TXN"}, "card", 5, False, None, None),
    "f.card_count_10m": ("count", {"CARD_TXN"}, "card", 10, False, None, None),
    "f.card_max_120m": ("max", {"CARD_TXN"}, "card", 120, True, None, "amount"),
    "f.card_max_30m": ("max", {"CARD_TXN"}, "card", 30, False, None, "amount"),
    "f.card_txn_15m": ("count", {"CARD_TXN"}, "card", 15, False, None, None),
    "f.cash_count_60m": ("count", {"MFS_CASHOUT"}, "customer", 60, False, None, None),
    "f.cash_max_45m": ("max", {"MFS_CASHOUT"}, "account", 45, False, None, "amount"),
    "f.cashouts_10m": ("count", {"MFS_CASHOUT"}, "account", 10, False, None, None),
    "f.cp_senders_30m": ("distinct", {"TRANSFER"}, "payee", 30, True, None, "account_id"),
    "f.cust_amt_60m": ("sum", {"TRANSFER", "LOGIN"}, "customer", 60, False, None, "amount"),
    "f.dev_big_60m": ("count", {"TRANSFER", "MFS_CASHOUT"}, "device", 60, False, _big, None),
    "f.dev_fail_30m": ("count", {"LOGIN"}, "device", 30, False, _failed, None),
    "f.dev_people_60m": ("distinct", {"LOGIN", "TRANSFER"}, "device", 60, False, None, "customer.id"),
    "f.devices_60m": ("distinct", {"LOGIN"}, "customer", 60, False, None, "device_id"),
    "f.failed_25m": ("count", {"LOGIN"}, "customer", 25, False, _failed, None),
    "f.last_memo": ("last", {"TRANSFER"}, "account", None, False, None, "memo"),
    "f.last_out_memo": ("last", {"TRANSFER", "MFS_CASHOUT"}, "account", None, False, None, "memo"),
    "f.last_reset_method": ("last", {"PASSWORD_RESET"}, "customer", None, False, None, "method"),
    "f.mins_since_device_change": ("since", {"DEVICE_CHANGE"}, "customer", None, False, None, None),
    "f.mins_since_fail": ("since", {"LOGIN"}, "customer", None, False, _failed, None),
    "f.mins_since_login": ("since", {"LOGIN"}, "customer", None, False, _succ, None),
    "f.mins_since_out": ("since", OUT, "account", None, False, None, None),
    "f.mins_since_reset": ("since", {"PASSWORD_RESET"}, "customer", None, False, None, None),
    "f.mins_since_sim_swap": ("since", {"SIM_SWAP"}, "customer", None, False, None, None),
    "f.new_device": ("last", {"DEVICE_CHANGE"}, "customer", None, False, None, "new_device_id"),
    "f.out_cnt_60m": ("count", OUT, "account", 60, False, None, None),
    "f.out_new_sum_90m": ("sum", {"TRANSFER"}, "account", 90, False, _newpayee, "amount"),
    "f.out_sum_30m_inc": ("sum", OUT, "account", 30, True, None, "amount"),
    "f.payers_60m": ("distinct", {"TRANSFER"}, "payee", 60, False, None, "account_id"),
    "f.senders_15m": ("distinct", {"TRANSFER"}, "payee", 15, True, None, "account_id"),
    "f.senders_to_cp_60m": ("distinct", {"TRANSFER"}, "payee", 60, True, None, "account_id"),
    "f.small_card_10m": ("count", {"CARD_TXN"}, "card", 10, False, _small, None),
    "f.tr_max_60m": ("max", {"TRANSFER"}, "account", 60, False, None, "amount"),
}
for n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{n}m"] = ("count", {"LOGIN"}, "customer", n, False, _failed, None)
for n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{n}m"] = ("count", OUT, "account", n, False, None, None)
for n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{n}m"] = ("sum", OUT, "account", n, False, None, "amount")

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def compute_feature(name, ev, t, history):
    spec = FEATURES.get(name)
    if spec is None:
        return None
    kind, types, key, win, inc, flt, field = spec
    k = key_of(ev, key)
    if k is None:
        return None
    kk = tkey(k)
    cands = []
    for (pe, pt) in history:
        if pe["type"] not in types:
            continue
        pk = key_of(pe, key)
        if pk is None or tkey(pk) != kk:
            continue
        if flt and not flt(pe):
            continue
        cands.append((pe, pt))
    if inc and ev["type"] in types and (flt is None or flt(ev)):
        cands.append((ev, t))
    if win is not None:
        lo = t - win * 60
        cands = [(e, et) for (e, et) in cands if lo <= et <= t]
    if kind == "count":
        return len(cands)
    if kind == "sum":
        s = 0
        for e, _ in cands:
            a = get_path(e, field)
            if isinstance(a, int) and not isinstance(a, bool):
                s += a
        return s
    if kind == "max":
        vals = [get_path(e, field) for e, _ in cands]
        vals = [v for v in vals if isinstance(v, int) and not isinstance(v, bool)]
        return max(vals) if vals else None
    if kind == "distinct":
        seen = set()
        for e, _ in cands:
            v = get_path(e, field)
            if v is not None:
                seen.add(tkey(v))
        return len(seen)
    if kind == "since":
        if not cands:
            return None
        return (t - cands[-1][1]) // 60
    if kind == "last":
        if not cands:
            return None
        return get_path(cands[-1][0], field)
    return None


def compute_builtin(name, ev, t, sess):
    typ = ev["type"]
    out = typ in OUT
    if name == "account.balance":
        return sess.avail.get(ev.get("account_id")) if out else None
    if name == "txn.hour":
        return datetime.fromtimestamp(t, DHAKA).hour if out else None
    if name == "txn.geo_is_home":
        if not out or ev.get("geo") is None:
            return None
        return ev["geo"] == ev["customer"].get("home_geo")
    if name == "txn.amount_pct_of_monthly_avg":
        if not out:
            return None
        avg = ev["customer"].get("avg_monthly_out") or 0
        return (ev["amount"] * 100) // max(1, avg)
    if typ != "TRANSFER":
        return None
    cp = ev["counterparty"]
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return None
        d0 = datetime.strptime(fs, "%Y-%m-%d").date()
        d1 = datetime.fromtimestamp(t, DHAKA).date()
        return (d1 - d0).days
    if name == "counterparty.confirmed_fraud":
        return tkey(cp.get("account_id")) in sess.fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        cust = ev["customer"]["id"]
        last = None
        for (pe, pt) in sess.history:
            if pe["type"] == "BENEFICIARY_ADD" and pe["customer"]["id"] == cust \
                    and pe["beneficiary"].get("account_id") == cp.get("account_id"):
                last = pt
        return None if last is None else (t - last) // 60
    return None


def fact_value(name, ev, t, sess):
    if name.startswith("event."):
        return get_path(ev, name[len("event."):])
    if name.startswith("f."):
        return compute_feature(name, ev, t, sess.history)
    if name in BUILTINS:
        return compute_builtin(name, ev, t, sess)
    return None


def graded_fact(name):
    """Facts echoed in the response: features and built-ins only."""
    return name in BUILTINS or name in FEATURES
