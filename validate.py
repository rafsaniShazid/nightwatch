"""Request validation for /decide (Problem Statement §7 and §8.4)."""
import re
from datetime import datetime

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE",
    "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE",
    "SALARY_CREDIT", "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}


class ApiError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


def bad(code):
    raise ApiError(400, code)


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def parse_ts(s):
    """Return epoch seconds for a valid timestamp string, else None."""
    if not isinstance(s, str) or not TS_RE.match(s):
        return None
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return None


def valid_date(s):
    if not isinstance(s, str) or not DATE_RE.match(s):
        return False
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


# field spec: name -> checker kind
STR, INT_NN, INT_POS, INT, BOOL, TS, OBJ, ARR = "str", "int_nn", "int_pos", "int", "bool", "ts", "obj", "arr"


def need(obj, key, kind, enum=None):
    if key not in obj or obj[key] is None:
        bad("MISSING_FIELD")
    v = obj[key]
    ok = True
    if kind == STR:
        ok = isinstance(v, str)
    elif kind == INT:
        ok = is_int(v)
    elif kind == INT_NN:
        ok = is_int(v) and v >= 0
    elif kind == INT_POS:
        ok = is_int(v) and v > 0
    elif kind == BOOL:
        ok = isinstance(v, bool)
    elif kind == TS:
        ok = parse_ts(v) is not None
    elif kind == OBJ:
        ok = isinstance(v, dict)
    elif kind == ARR:
        ok = isinstance(v, list)
    if ok and enum is not None:
        ok = v in enum
    if not ok:
        bad("INVALID_FIELD")
    return v


def check_customer(ev):
    c = need(ev, "customer", OBJ)
    need(c, "id", STR)
    need(c, "segment", STR, SEGMENTS)
    need(c, "age_band", STR, AGE_BANDS)
    need(c, "account_age_days", INT_NN)
    need(c, "last_active_days", INT_NN)
    need(c, "avg_monthly_out", INT_NN)
    need(c, "home_geo", STR)


def check_ruleset(rs):
    if not isinstance(rs, dict):
        bad("INVALID_FIELD")


def validate_shape(ev):
    """Checks that do not depend on session state. Raises ApiError."""
    if not isinstance(ev, dict):
        bad("MALFORMED_JSON")
    # type first: the other fields depend on it
    t = need(ev, "type", STR)
    if t not in EVENT_TYPES:
        bad("UNKNOWN_TYPE")
    need(ev, "session_id", STR)
    seq = need(ev, "seq", INT)
    if seq < 1:
        bad("INVALID_FIELD")
    ts = need(ev, "ts", TS)
    ra = need(ev, "received_at", TS)
    if parse_ts(ra) < parse_ts(ts):
        bad("INVALID_FIELD")

    if t == "SESSION_START":
        cfg = need(ev, "config", OBJ)
        need(cfg, "night_start", TS)
        need(cfg, "night_end", TS)
        need(cfg, "hold_capacity_per_hour", INT_NN)
        need(cfg, "gap_timeout_ms", INT_POS)
        accs = need(cfg, "accounts", ARR)
        for a in accs:
            if not isinstance(a, dict):
                bad("INVALID_FIELD")
            need(a, "account_id", STR)
            need(a, "customer_id", STR)
            need(a, "balance", INT)
        rs = need(cfg, "rules", OBJ)
        check_ruleset(rs)
    elif t == "RULES_UPDATE":
        need(ev, "rules", OBJ)
    elif t == "SESSION_END":
        pass
    elif t == "ANALYST_VERDICT":
        need(ev, "ref_seq", INT_POS)
        need(ev, "verdict", STR, VERDICTS)
    else:
        check_customer(ev)
        if t in MONEY:
            need(ev, "account_id", STR)
            need(ev, "amount", INT_POS)
        if t == "TRANSFER":
            need(ev, "rail", STR, RAILS)
            need(ev, "device_id", STR)
            need(ev, "geo", STR)
            cp = need(ev, "counterparty", OBJ)
            need(cp, "account_id", STR)
            need(cp, "bank", STR)
            need(cp, "name", STR)
            if "first_seen" not in cp:
                bad("MISSING_FIELD")
            if cp["first_seen"] is not None and not valid_date(cp["first_seen"]):
                bad("INVALID_FIELD")
            if ev.get("memo") is not None and not isinstance(ev["memo"], str):
                bad("INVALID_FIELD")
        elif t == "MFS_CASHOUT":
            need(ev, "agent_id", STR)
            need(ev, "geo", STR)
            if ev.get("memo") is not None and not isinstance(ev["memo"], str):
                bad("INVALID_FIELD")
        elif t == "CARD_TXN":
            need(ev, "card_id", STR)
            m = need(ev, "merchant", OBJ)
            need(m, "id", STR)
            need(m, "category", STR)
            need(m, "country", STR)
            need(ev, "entry_mode", STR, ENTRY_MODES)
        elif t == "BILL_PAY":
            need(ev, "biller_category", STR)
        elif t == "SALARY_CREDIT":
            need(ev, "source", STR)
        elif t == "REMITTANCE_IN":
            need(ev, "source_country", STR)
        elif t == "LOGIN":
            need(ev, "device_id", STR)
            need(ev, "geo", STR)
            need(ev, "success", BOOL)
        elif t == "DEVICE_CHANGE":
            need(ev, "old_device_id", STR)
            need(ev, "new_device_id", STR)
        elif t == "PASSWORD_RESET":
            need(ev, "device_id", STR)
            need(ev, "method", STR)
        elif t == "BENEFICIARY_ADD":
            b = need(ev, "beneficiary", OBJ)
            need(b, "account_id", STR)
            need(b, "bank", STR)
            need(b, "name", STR)
    return ev


def validate_accounts(ev, accounts):
    """UNKNOWN_ACCOUNT checks against the night's config.accounts."""
    t = ev["type"]
    if t in MONEY:
        if ev["account_id"] not in accounts:
            bad("UNKNOWN_ACCOUNT")
        if t == "TRANSFER" and ev["rail"] == "INTERNAL":
            if ev["counterparty"]["account_id"] not in accounts:
                bad("UNKNOWN_ACCOUNT")
