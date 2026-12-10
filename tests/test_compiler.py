"""Stress test for the English rule compiler: python tests/test_compiler.py"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from compiler import CompileError, compile_text  # noqa: E402

OUT = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"
L = lambda f, op, v: {"fact": f, "op": op, "value": v}
LEAVES = [
    (f"the number of {OUT} from the same account in the 15 minutes before this one is 3 or more", L("f.out_count_15m", "gte", 3)),
    (f"the account made at least 2 {OUT} in the 30 minutes before this one", L("f.out_count_30m", "gte", 2)),
    (f"the number of {OUT} from this account in the 60 minutes before this one is more than 5", L("f.out_cnt_60m", "gt", 5)),
    (f"the total amount of {OUT} from the same account in the 60 minutes before this one is 100000 Taka or more", L("f.out_sum_60m", "gte", 100000)),
    (f"the sum of {OUT} from the same account in the 30 minutes before this one, including this one, is at least 80000", L("f.out_sum_30m_inc", "gte", 80000)),
    (f"the sum of {OUT} from the same account in the 30 minutes before this one, not counting this one, is at least 80000", L("f.out_sum_30m", "gte", 80000)),
    (f"the last of the account's {OUT} was 5 minutes ago or less", L("f.mins_since_out", "lte", 5)),
    (f"fewer than 3 minutes have passed since the account's latest {OUT}", L("f.mins_since_out", "lt", 3)),
    ("the number of different MFS agents among the MFS cash-outs of the same account in the 90 minutes before this one, including this one, is 3 or more", L("f.agents_90m", "gte", 3)),
    ("the account made 2 or more bill payments in the 20 minutes before this one", L("f.bills_20m", "gte", 2)),
    ("the same card was used for 4 or more card payments in the 30 minutes before this one", L("f.card_30m", "gte", 4)),
    ("the number of card payments with the same card in the 5 minutes before this one is at least 3", L("f.card_cnt_5m", "gte", 3)),
    ("the number of card payments with the same card in the 10 minutes before this one is at least 3", L("f.card_count_10m", "gte", 3)),
    ("the number of card payments with the same card in the 15 minutes before this one is at least 3", L("f.card_txn_15m", "gte", 3)),
    ("the largest card payment on the same card in the 120 minutes before this one, this one included, is 20000 Taka or more", L("f.card_max_120m", "gte", 20000)),
    ("the largest earlier card payment on the same card in the 30 minutes before this one is no more than 100", L("f.card_max_30m", "lte", 100)),
    ("the same card made 3 or more card payments of 100 Taka or less in the 10 minutes before this one", L("f.small_card_10m", "gte", 3)),
    ("the customer made 2 or more MFS cash-outs in the 60 minutes before this one", L("f.cash_count_60m", "gte", 2)),
    ("the biggest MFS cash-out from the same account in the 45 minutes before this one is at least 30000", L("f.cash_max_45m", "gte", 30000)),
    ("the account made at least 3 MFS cash-outs in the 10 minutes before this one", L("f.cashouts_10m", "gte", 3)),
    ("the number of different accounts that sent transfers to the same payee account in the 30 minutes before this one, counting this one, is 3 or more", L("f.cp_senders_30m", "gte", 3)),
    ("the number of different sender accounts of transfers to the same payee account in the 15 minutes before this one, including this one, is 3 or more", L("f.senders_15m", "gte", 3)),
    ("the number of different accounts that sent transfers to the same payee account in the 60 minutes before this one, including this one, is 4 or more", L("f.senders_to_cp_60m", "gte", 4)),
    ("the number of different accounts that sent transfers to the same payee account in the 60 minutes before this one is 4 or more", L("f.payers_60m", "gte", 4)),
    ("the sum of the amounts of the customer's transfers or logins in the 60 minutes before this one is at least 50000", L("f.cust_amt_60m", "gte", 50000)),
    ("the same device made 2 or more transfers or MFS cash-outs of 10000 Taka or more in the 60 minutes before this one", L("f.dev_big_60m", "gte", 2)),
    ("the device had 3 or more failed logins in the 30 minutes before this one", L("f.dev_fail_30m", "gte", 3)),
    ("the number of different customers seen in logins or transfers on the same device in the 60 minutes before this one is 2 or more", L("f.dev_people_60m", "gte", 2)),
    ("the customer logged in from 3 or more different devices in the 60 minutes before this one", L("f.devices_60m", "gte", 3)),
    ("the customer failed to log in 3 or more times in the 25 minutes before this one", L("f.failed_25m", "gte", 3)),
    ("the customer had at least 2 failed logins in the 20 minutes before this one", L("f.failed_logins_20m", "gte", 2)),
    ("the customer had at least 2 failed logins in the 60 minutes before this one", L("f.failed_logins_60m", "gte", 2)),
    ("the customer had at least 2 failed logins in the 15 minutes before this one", L("x.undefined", "gte", 2)),
    ('the memo of the account\'s latest earlier transfer contains any of these, ignoring case: "gift", "prize"', L("f.last_memo", "contains_any", ["gift", "prize"])),
    ('the memo of the latest earlier transfer or MFS cash-out of the account contains any of these, ignoring case: "loan"', L("f.last_out_memo", "contains_any", ["loan"])),
    ('the method of the customer\'s latest earlier password reset is "CALL_CENTER"', L("f.last_reset_method", "eq", "CALL_CENTER")),
    ("the customer's latest device change was 30 minutes ago or less", L("f.mins_since_device_change", "lte", 30)),
    ("the customer's last failed login was less than 10 minutes ago", L("f.mins_since_fail", "lt", 10)),
    ("the customer's last successful login was 120 minutes ago or more", L("f.mins_since_login", "gte", 120)),
    ("the customer's password was reset 60 minutes ago or less", L("f.mins_since_reset", "lte", 60)),
    ("the customer's latest SIM swap was no more than 1440 minutes ago", L("f.mins_since_sim_swap", "lte", 1440)),
    ('the new device of the customer\'s latest device change is "D-9"', L("f.new_device", "eq", "D-9")),
    ("the sum of transfers from the same account to payees it has never paid before in the 90 minutes before this one is 50000 or more", L("f.out_new_sum_90m", "gte", 50000)),
    ("the largest transfer from the same account in the 60 minutes before this one is more than 40000", L("f.tr_max_60m", "gt", 40000)),
    ("what the customer could still spend from the account just before this is less than 5000", L("account.balance", "lt", 5000)),
    ("the hour on the Dhaka clock is 1 or more", L("txn.hour", "gte", 1)),
    ("whether the place is the customer's home equals false", L("txn.geo_is_home", "eq", False)),
    ("the amount as a percentage of the customer's monthly average outgoing is 300 or more", L("txn.amount_pct_of_monthly_avg", "gte", 300)),
    ("the customer first paid this payee 2 days ago or less", L("counterparty.first_seen_days", "lte", 2)),
    ("the payee was added as a beneficiary 15 minutes ago or less", L("counterparty.mins_since_beneficiary_add", "lte", 15)),
    ("whether the payee is new equals the number 1", L("counterparty.is_new", "eq", 1)),
    ("the amount is the string \"7000\"", L("event.amount", "eq", "7000")),
    ("the customer is in the elderly segment", L("event.customer.segment", "eq", "ELDERLY")),
    ("the customer's segment is one of STUDENT and GENERAL", L("event.customer.segment", "in", ["STUDENT", "GENERAL"])),
    ("the customer's age band is 60+", L("event.customer.age_band", "eq", "60+")),
    ("the account was opened 30 days ago or less", L("event.customer.account_age_days", "lte", 30)),
    ("the customer was last active 180 days or more before tonight", L("event.customer.last_active_days", "gte", 180)),
    ("the customer's average monthly outgoing amount is 0", L("event.customer.avg_monthly_out", "eq", 0)),
    ('the place where it was made is none of these: "Dhaka", "Rajshahi"', L("event.geo", "not_in", ["Dhaka", "Rajshahi"])),
    ("the transfer rail is something other than INTERNAL", L("event.rail", "neq", "INTERNAL")),
    ("the memo is missing or null", L("event.memo", "is_missing", None)),
    ('the payee\'s bank is "Eastern Bank"', L("event.counterparty.bank", "eq", "Eastern Bank")),
    ('the payee\'s name contains any of these, ignoring case: "traders"', L("event.counterparty.name", "contains_any", ["traders"])),
    ('the MFS agent is "AG-1"', L("event.agent_id", "eq", "AG-1")),
    ('the merchant category is one of these: "GAMING", "CRYPTO"', L("event.merchant.category", "in", ["GAMING", "CRYPTO"])),
    ('the merchant\'s country is not equal to "BD"', L("event.merchant.country", "neq", "BD")),
    ("the card was used online", L("event.entry_mode", "eq", "ONLINE")),
    ('the bill category is "ELECTRICITY"', L("event.biller_category", "eq", "ELECTRICITY")),
    ("the customer has never paid this payee before", L("counterparty.is_new", "eq", True)),
    ("the payee has been confirmed as a fraudster by the analysts", L("counterparty.confirmed_fraud", "eq", True)),
    ("the customer's fraud score is 80 or more", L("x.undefined", "gte", 80)),
    ("the amount is -5 or more", L("event.amount", "gte", -5)),
    ("the amount is more than 9999999999", L("event.amount", "gt", 9999999999)),
    ("the customer's age band is one of 46-59 and 60+", L("event.customer.age_band", "in", ["46-59", "60+"])),
    ("the payee is new", L("counterparty.is_new", "eq", True)),
    ("the transfer goes over BEFTN", L("event.rail", "eq", "BEFTN")),
    ("the customer is aged 18-25", L("event.customer.age_band", "eq", "18-25")),
    ('the old device in the device change is "D-1"', L("event.old_device_id", "eq", "D-1")),
    ("the device used is \"D-1\"", L("event.device_id", "eq", "D-1")),
    ("the payment amount is one of an empty list of values, which is never true", L("event.amount", "in", [])),
]

OUTCOMES = [
    ("If {c}, hold it for the analysts as mule activity, and keep checking the rest.", "HOLD", "MULE_ACTIVITY", False, False),
    ("Decline it as card testing and freeze the account when {c}. Once that matches, don't check any further rules.", "DECLINE", "CARD_TESTING", True, True),
    ("Approve it with no fraud reason if {c}, and keep checking the rest.", "APPROVE", "NONE", False, False),
]

STRUCT = [
    ("If both {a} and {b}, decline it as an account takeover and keep checking the rest.", lambda a, b: {"all": [a, b]}),
    ("If either {a} or {b}, decline it as an account takeover and keep checking the rest.", lambda a, b: {"any": [a, b]}),
    ("If it is not the case that {a}, and {b}, decline it as an account takeover and keep checking the rest.", lambda a, b: {"all": [{"not": a}, b]}),
    ("If it is not the case that either {a} or {b}, decline it as an account takeover and keep checking the rest.", lambda a, b: {"not": {"any": [a, b]}}),
    ("Hold it as a dormant reactivation when any one of these is true: {a}; {b}; or {a}. Keep checking the rest.", lambda a, b: {"any": [a, b, a]}),
    ("Hold it as a dormant reactivation, and don't check any further rules, when all of these hold: {a}, {b}, and either {a} or {b}.", lambda a, b: {"all": [a, b, {"any": [a, b]}]}),
    ("If {a}, and on top of that either {b} or {a}, decline it as an account takeover and keep checking the rest.", lambda a, b: {"all": [a, {"any": [b, a]}]}),
]


def norm(c):
    if isinstance(c, dict):
        for k in ("all", "any"):
            if k in c:
                return {k: [norm(x) for x in c[k]]}
        if "not" in c:
            return {"not": norm(c["not"])}
    return c


def main():
    fails = 0
    total = 0
    for phrase, exp in LEAVES:
        for tmpl, d, r, fr, st in OUTCOMES:
            total += 1
            try:
                when, then, stop = compile_text(tmpl.format(c=phrase))
                ok = norm(when) == exp and then == {"decision": d, "reason": r, "freeze": fr} and stop == st
                got = (when, then, stop)
            except CompileError as e:
                ok, got = False, f"422 {e}"
            if not ok:
                fails += 1
                print("FAIL:", phrase, "\n   tmpl:", tmpl[:30], "\n   exp:", json.dumps(exp), "\n   got:", json.dumps(got, ensure_ascii=False))
                break
    pairs = [(LEAVES[i], LEAVES[i + 1]) for i in range(0, len(LEAVES) - 1, 2)]
    for tmpl, build in STRUCT:
        for (pa, ea), (pb, eb) in pairs:
            total += 1
            try:
                when, _, _ = compile_text(tmpl.format(a=pa, b=pb))
                ok = norm(when) == build(ea, eb)
                got = when
            except CompileError as e:
                ok, got = False, f"422 {e}"
            if not ok:
                fails += 1
                print("STRUCT FAIL:", tmpl[:50], "\n   a:", pa, "\n   b:", pb, "\n   got:", json.dumps(got, ensure_ascii=False)[:400])
    print(f"\n{total - fails}/{total} passed")


if __name__ == "__main__":
    main()
