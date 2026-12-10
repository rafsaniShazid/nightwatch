"""Unseen mini-nights with hand-derived expected answers (from the spec, not from our service).

Usage (from the nightwatch folder):  python tests/unseen_check.py https://your-service.example.com
"""
import asyncio
import json
import sys
import uuid

import httpx

B = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
RES = []


def ts(m):
    h, mm = divmod(m, 60)
    return f"2026-12-10T{22 + h:02d}:{mm:02d}:00+06:00" if h < 2 else f"2026-12-11T{h - 2:02d}:{mm:02d}:00+06:00"


def cust(i, **kw):
    c = {"id": f"C-{i}", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 500,
         "last_active_days": 1, "avg_monthly_out": 10000, "home_geo": "Dhaka"}
    c.update(kw)
    return c


def mk(sid, seq, typ, m, **kw):
    e = {"session_id": sid, "seq": seq, "type": typ, "ts": ts(m), "received_at": ts(m)}
    e.update(kw)
    return e


def tr(sid, seq, m, amt, acc="A-1", cp="X-9", rail="NPSB", c=None):
    return mk(sid, seq, "TRANSFER", m, customer=c or cust(acc[2:]), account_id=acc, amount=amt, rail=rail,
              device_id="D-1", geo="Dhaka", counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": None})


def card(sid, seq, m, amt, acc="A-1"):
    return mk(sid, seq, "CARD_TXN", m, customer=cust(acc[2:]), account_id=acc, amount=amt, card_id="K-1",
              entry_mode="ONLINE", merchant={"id": "M-1", "category": "DIGITAL", "country": "US"})


def rs(rules, default=("APPROVE", "NONE")):
    return {"version": "U", "default": {"decision": default[0], "reason": default[1]},
            "rules": [{"id": i, "priority": p, "enabled": True, "text": t} for i, p, t in rules]}


def start(sid, rules, accounts, cap=10):
    return mk(sid, 1, "SESSION_START", 0, config={
        "night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
        "accounts": [{"account_id": a, "customer_id": "C-" + a[2:], "balance": b} for a, b in accounts], "rules": rules})


def check(name, status, body, exp):
    want_status = exp.pop("_status", 200)
    probs = [] if status == want_status else [f"status {status} != {want_status}"]
    for k, v in exp.items():
        if body.get(k) != v:
            probs.append(f"{k}: expected {v!r} got {body.get(k)!r}")
    RES.append(not probs)
    print(("PASS " if not probs else "FAIL ") + name)
    if probs:
        for p in probs:
            print("     " + p)
        print("     body: " + json.dumps(body, ensure_ascii=False)[:300])


async def run_night(c, name, start_ev, steps):
    async def post(e):
        r = await c.post(B + "/decide", json=e)
        try:
            return r.status_code, r.json()
        except Exception:
            return r.status_code, {"error": "NON_JSON " + r.text[:100]}
    st, b = await post(start_ev)
    check(f"[{name}] SESSION_START compiles", st, b, {"decision": "ACK"})
    for step in steps:
        if step[0] == "ooo":  # list of (event, expected, label) sent concurrently in the given order
            async def later(e, d):
                await asyncio.sleep(d)
                return await post(e)
            outs = await asyncio.gather(*[later(e, 0.05 * i) for i, (e, _, _) in enumerate(step[1])])
            for (e, exp, label), (st, b) in zip(step[1], outs):
                check(f"[{name}] {label}", st, b, exp)
        else:
            e, exp, label = step
            st, b = await post(e)
            check(f"[{name}] {label}", st, b, exp)


async def main():
    async with httpx.AsyncClient(timeout=30) as c:
        # ---- Night A: card testing, freeze, frozen ----
        s = "UA-" + uuid.uuid4().hex[:8]
        R = rs([("CT-1", 10, "Should the same card have been used for 2 or more card payments of 100 Taka or less in the 10 minutes before this one, and should this payment be more than 1000 Taka, decline it as card testing, freeze the account and don't check any further rules.")])
        await run_night(c, "A card testing", start(s, R, [("A-1", 20000)]), [
            (card(s, 2, 1, 50), {"decision": "APPROVE", "balance_after": 19950, "facts": {"f.small_card_10m": 0}}, "small charge 1"),
            (card(s, 3, 3, 60), {"decision": "APPROVE", "balance_after": 19890, "facts": {"f.small_card_10m": 1}}, "small charge 2"),
            (card(s, 4, 5, 5000), {"decision": "DECLINE", "reason_codes": ["CARD_TESTING"], "matched_rules": ["CT-1"],
                                   "actions": [{"type": "FREEZE", "account_id": "A-1"}], "balance_after": 19890, "facts": {"f.small_card_10m": 2}}, "big charge declined + freeze"),
            (card(s, 5, 6, 10), {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [], "actions": [], "balance_after": 19890}, "frozen"),
        ])
        # ---- Night B: mule fan-in, verdict, confirmed fraud ----
        s = "UB-" + uuid.uuid4().hex[:8]
        R = rs([("MU-2", 20, "Hold it for the analysts as mule activity, and keep checking the rest, in case at least 3 different accounts, counting this one, sent transfers to the same payee account in the 15 minutes before this one."),
                ("MU-1", 10, "Decline it as mule activity if the payee has been confirmed as a fraudster, and don't check any further rules.")])
        await run_night(c, "B mule fan-in", start(s, R, [("A-1", 10000), ("A-2", 10000), ("A-3", 10000)]), [
            (tr(s, 2, 1, 1000, acc="A-1", cp="X-7"), {"decision": "APPROVE", "balance_after": 9000, "facts": {"counterparty.confirmed_fraud": False, "f.senders_15m": 1}}, "sender 1"),
            (tr(s, 3, 2, 1000, acc="A-2", cp="X-7"), {"decision": "APPROVE", "balance_after": 9000, "facts": {"counterparty.confirmed_fraud": False, "f.senders_15m": 2}}, "sender 2"),
            (tr(s, 4, 3, 1000, acc="A-3", cp="X-7"), {"decision": "HOLD", "reason_codes": ["MULE_ACTIVITY"], "matched_rules": ["MU-2"], "balance_after": 9000, "facts": {"counterparty.confirmed_fraud": False, "f.senders_15m": 3}}, "sender 3 held"),
            (mk(s, 5, "ANALYST_VERDICT", 4, ref_seq=4, verdict="FRAUD"), {"decision": "ACK", "reason_codes": ["NONE"]}, "FRAUD verdict"),
            (tr(s, 6, 10, 500, acc="A-1", cp="X-7"), {"decision": "DECLINE", "reason_codes": ["MULE_ACTIVITY"], "matched_rules": ["MU-1"], "actions": [], "balance_after": 9000}, "payee now confirmed fraud"),
            (mk(s, 7, "REMITTANCE_IN", 11, customer=cust(3), account_id="A-3", amount=1, source_country="QA"), {"decision": "APPROVE", "balance_after": 10001}, "released hold restored A-3"),
        ])
        # ---- Night C: dormant reactivation, percent, hour ----
        s = "UC-" + uuid.uuid4().hex[:8]
        dc = cust(1, last_active_days=500, avg_monthly_out=1000)
        R = rs([("DR-1", 1, "Decline it as a dormant reactivation when all of these are met: the customer was last active 400 days or more ago before tonight, the amount is 300 percent or more of the customer's average monthly outgoing amount, and the hour on the Dhaka clock is no more than 3. Keep checking the rest.")])
        await run_night(c, "C dormant", start(s, R, [("A-1", 50000)]), [
            (tr(s, 2, 30, 3000, c=dc), {"decision": "APPROVE", "balance_after": 47000, "facts": {"txn.amount_pct_of_monthly_avg": 300, "txn.hour": 22}}, "22:30 approved (hour)"),
            (tr(s, 3, 180, 2999, c=dc), {"decision": "APPROVE", "balance_after": 44001, "facts": {"txn.amount_pct_of_monthly_avg": 299, "txn.hour": 1}}, "01:00 approved (299%)"),
            (tr(s, 4, 181, 3000, c=dc), {"decision": "DECLINE", "reason_codes": ["DORMANT_REACTIVATION"], "matched_rules": ["DR-1"], "balance_after": 44001, "facts": {"txn.amount_pct_of_monthly_avg": 300, "txn.hour": 1}}, "01:01 declined"),
        ])
        # ---- Night D: reset + beneficiary ----
        s = "UD-" + uuid.uuid4().hex[:8]
        R = rs([("AT-9", 1, 'If fewer than 20 minutes have passed since the customer added this payee as a beneficiary and the method of the customer\'s latest earlier password reset is "CALL_CENTER", hold it as an account takeover and keep checking the rest.')])
        c1 = cust(1)
        await run_night(c, "D reset+beneficiary", start(s, R, [("A-1", 30000)]), [
            (mk(s, 2, "PASSWORD_RESET", 1, customer=c1, device_id="D-1", method="CALL_CENTER"), {"decision": "ACK"}, "reset"),
            (mk(s, 3, "BENEFICIARY_ADD", 2, customer=c1, beneficiary={"account_id": "X-4", "bank": "B", "name": "N"}), {"decision": "ACK"}, "beneficiary add"),
            (tr(s, 4, 10, 7000, cp="X-4"), {"decision": "HOLD", "reason_codes": ["ACCOUNT_TAKEOVER"], "matched_rules": ["AT-9"], "balance_after": 23000,
                                           "facts": {"counterparty.mins_since_beneficiary_add": 8, "f.last_reset_method": "CALL_CENTER"}}, "pay new beneficiary held"),
            (tr(s, 5, 11, 1000, cp="X-5"), {"decision": "APPROVE", "balance_after": 22000,
                                           "facts": {"counterparty.mins_since_beneficiary_add": None, "f.last_reset_method": "CALL_CENTER"}}, "other payee approved"),
        ])
        # ---- Night E: capacity 1, rules replaced, not/either, out of order ----
        s = "UE-" + uuid.uuid4().hex[:8]
        R = rs([("H-1", 1, "If the amount is 5000 Taka or more, hold it for the analysts as a social engineering scam and keep checking the rest.")])
        R2 = rs([("N-1", 1, "If it is not the case that either the rail is RTGS or the amount is less than 100, decline it as mule activity and keep checking the rest.")])
        await run_night(c, "E update+ooo", start(s, R, [("A-1", 50000)], cap=1), [
            (tr(s, 2, 1, 6000), {"decision": "HOLD", "balance_after": 44000}, "first hold"),
            (tr(s, 3, 2, 6000), {"decision": "APPROVE", "reason_codes": ["HOLD_CAPACITY_EXCEEDED"], "matched_rules": ["H-1"], "balance_after": 38000}, "capacity used"),
            (mk(s, 4, "RULES_UPDATE", 3, rules=R2), {"decision": "ACK"}, "rules replaced"),
            ("ooo", [
                (tr(s, 6, 5, 200), {"decision": "DECLINE", "reason_codes": ["MULE_ACTIVITY"], "matched_rules": ["N-1"], "balance_after": 37950}, "seq 6 (sent first)"),
                (tr(s, 5, 4, 50), {"decision": "APPROVE", "matched_rules": [], "balance_after": 37950}, "seq 5 (sent second)"),
            ]),
            (tr(s, 7, 6, 300, rail="RTGS"), {"decision": "APPROVE", "balance_after": 37650}, "RTGS approved"),
        ])
        # ---- Night F: unknown fact under not ----
        s = "UF-" + uuid.uuid4().hex[:8]
        R = rs([("U-1", 1, "If it is not the case that the customer's credit rating is at least 700, hold it with no fraud reason and keep checking the rest.")])
        await run_night(c, "F unknown fact", start(s, R, [("A-1", 5000)]), [
            (tr(s, 2, 1, 100), {"decision": "HOLD", "reason_codes": ["NONE"], "matched_rules": ["U-1"], "balance_after": 4900}, "missing fact under not -> true"),
        ])
    print(f"\n{sum(RES)}/{len(RES)} checks passed")


asyncio.run(main())
