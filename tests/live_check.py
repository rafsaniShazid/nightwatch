"""Live checks against a deployed Night Watch URL.

Usage (from the nightwatch folder):  python tests/live_check.py https://your-service.example.com
Uses fresh random session ids, so it never touches a real night.
"""
import asyncio
import copy
import json
import sys
import time
import uuid

import httpx

B = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
RESULTS = []


def chk(name, got, exp):
    ok = got == exp
    RESULTS.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"\n     expected {exp!r}\n     got      {got!r}"))


def ts(m):
    h, mm = divmod(m, 60)
    return f"2026-12-10T{22 + h:02d}:{mm:02d}:00+06:00" if h < 2 else f"2026-12-11T{h - 2:02d}:{mm:02d}:00+06:00"


def cust(i):
    return {"id": f"C-{i}", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 500,
            "last_active_days": 1, "avg_monthly_out": 10000, "home_geo": "Dhaka"}


def mk(sid, seq, typ, m, **kw):
    e = {"session_id": sid, "seq": seq, "type": typ, "ts": ts(m), "received_at": ts(m)}
    e.update(kw)
    return e


def tr(sid, seq, m, amt, acc="A-1", cp="X-9", rail="NPSB"):
    return mk(sid, seq, "TRANSFER", m, customer=cust(acc[2:]), account_id=acc, amount=amt, rail=rail,
              device_id="D-1", geo="Dhaka", counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": None})


RULES = {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
    {"id": "R1", "priority": 1, "enabled": True, "text": "If the amount is at least 40000, decline it as mule activity, freeze the account, and don't check any further rules."},
    {"id": "R2", "priority": 2, "enabled": True, "text": "If the amount is at least 20000, hold it for the analysts as mule activity and keep checking the rest."},
    {"id": "R3", "priority": 3, "enabled": True, "text": "If the payee has been confirmed as a fraudster, decline it as mule activity and keep checking the rest."}]}
NO_RULES = {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}


def start(sid, rules, bal1=100000, cap=2):
    return mk(sid, 1, "SESSION_START", 0, config={
        "night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": bal1},
                     {"account_id": "A-2", "customer_id": "C-2", "balance": 1000}], "rules": rules})


async def main():
    async with httpx.AsyncClient(timeout=30) as c:
        t0 = time.time()
        r = await c.get(B + "/health")
        chk("health 200 ok", (r.status_code, r.json()), (200, {"status": "ok"}))
        print(f"     (health took {time.time() - t0:.2f}s)")

        async def post(e):
            r = await c.post(B + "/decide", json=e)
            try:
                return r.status_code, r.json()
            except Exception:
                return r.status_code, {"error": "NON_JSON: " + r.text[:120]}

        async def dec(e):
            st, b = await post(e)
            return b.get("decision") or f"HTTP {st} {b}"

        async def S(e):
            st, b = await post(e)
            return st, b.get("error", b.get("decision"))

        # ---------- ledger ----------
        sid = "LC-" + uuid.uuid4().hex[:8]
        await post(start(sid, RULES))
        evs = [
            ("hold 25000", tr(sid, 2, 1, 25000), ("HOLD", 75000)),
            ("hold 25000 again", tr(sid, 3, 2, 25000), ("HOLD", 50000)),
            ("3rd hold this hour -> capacity exceeded -> APPROVE", tr(sid, 4, 3, 25000), ("APPROVE", 25000)),
            ("FRAUD verdict releases hold", mk(sid, 5, "ANALYST_VERDICT", 4, ref_seq=2, verdict="FRAUD"), ("ACK", None)),
            ("payee confirmed fraud -> DECLINE", tr(sid, 6, 5, 100), ("DECLINE", 50000)),
            ("LEGIT verdict captures hold", mk(sid, 7, "ANALYST_VERDICT", 6, ref_seq=3, verdict="LEGIT"), ("ACK", None)),
            ("INTERNAL transfer to A-2", tr(sid, 8, 7, 500, cp="A-2", rail="INTERNAL"), ("APPROVE", 49500)),
            ("salary credit into A-2", mk(sid, 9, "SALARY_CREDIT", 8, customer=cust(2), account_id="A-2", amount=1000, source="ACME"), ("APPROVE", 2500)),
            ("A-2 spends 2000", tr(sid, 10, 9, 2000, acc="A-2", cp="X-1"), ("APPROVE", 500)),
            ("insufficient funds", tr(sid, 11, 10, 999999, acc="A-2", cp="X-1"), ("DECLINE", 500)),
            ("decline + freeze 45000", tr(sid, 12, 11, 45000, cp="X-5"), ("DECLINE", 49500)),
            ("frozen account declines", tr(sid, 13, 12, 10, cp="X-5"), ("DECLINE", 49500)),
            ("money in to frozen account still credited", mk(sid, 14, "REMITTANCE_IN", 13, customer=cust(1), account_id="A-1", amount=500, source_country="AE"), ("APPROVE", 50000)),
        ]
        bodies = {}
        for name, e, (d, bal) in evs:
            st, b = await post(e)
            bodies[e["seq"]] = b
            chk("ledger: " + name, (b.get("decision"), b.get("balance_after")), (d, bal))
        chk("ledger: capacity reason code", bodies[4]["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
        chk("ledger: freeze action", bodies[12]["actions"], [{"type": "FREEZE", "account_id": "A-1"}])
        chk("ledger: frozen reason", bodies[13]["reason_codes"], ["ACCOUNT_FROZEN"])
        chk("ledger: insufficient reason", bodies[11]["reason_codes"], ["INSUFFICIENT_FUNDS"])

        # ---------- duplicates ----------
        st, b = await post(evs[0][1])
        chk("duplicate returns first answer", b, bodies[2])
        chk("duplicate with different received_at", (await post(evs[0][1] | {"received_at": ts(30)}))[1], bodies[2])
        chk("same seq, different payload -> 409", await S(evs[0][1] | {"amount": 1}), (409, "PAYLOAD_MISMATCH"))

        # ---------- validation ----------
        good = tr(sid, 15, 14, 100)

        def bad(f):
            e = copy.deepcopy(good)
            f(e)
            return e
        r = await c.post(B + "/decide", content=b"{not json")
        chk("malformed json", (r.status_code, r.json()), (400, {"error": "MALFORMED_JSON"}))
        chk("unknown type", await S(bad(lambda e: e.update(type="FOO"))), (400, "UNKNOWN_TYPE"))
        chk("unknown session", await S(bad(lambda e: e.update(session_id="NOPE-" + uuid.uuid4().hex))), (400, "UNKNOWN_SESSION"))
        chk("missing field", await S(bad(lambda e: e.pop("rail"))), (400, "MISSING_FIELD"))
        chk("null field", await S(bad(lambda e: e.update(geo=None))), (400, "MISSING_FIELD"))
        chk("negative amount", await S(bad(lambda e: e.update(amount=-5))), (400, "INVALID_FIELD"))
        chk("float amount", await S(bad(lambda e: e.update(amount=1.5))), (400, "INVALID_FIELD"))
        chk("unknown rail", await S(bad(lambda e: e.update(rail="SWIFT"))), (400, "INVALID_FIELD"))
        chk("bad timestamp", await S(bad(lambda e: e.update(ts="2026-12-10 22:00"))), (400, "INVALID_FIELD"))
        chk("unknown account", await S(bad(lambda e: e.update(account_id="A-404"))), (400, "UNKNOWN_ACCOUNT"))
        chk("valid event after invalid ones on same seq", await S(good), (200, "DECLINE"))  # A-1 is frozen

        # ---------- rules update 422 ----------
        badrules = {"version": "B", "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [{"id": "Z", "priority": 1, "enabled": True, "text": "blah blah"}]}
        chk("uncompilable RULES_UPDATE -> 422", await S(mk(sid, 16, "RULES_UPDATE", 15, rules=badrules)), (422, "COMPILATION_FAILED"))
        chk("duplicate of 422 -> same 422", await S(mk(sid, 16, "RULES_UPDATE", 15, rules=badrules)), (422, "COMPILATION_FAILED"))
        st, b = await post(tr(sid, 17, 16, 60000, acc="A-2", cp="X-1"))
        chk("night continues after 422", b.get("reason_codes"), ["INSUFFICIENT_FUNDS"])

        # ---------- gap -> STALE_SEQ ----------
        t0 = time.time()
        st, b = await post(tr(sid, 19, 18, 10, acc="A-2", cp="X-1"))  # seq 18 never sent
        waited = time.time() - t0
        chk("missing seq given up, later seq answered", (st, b.get("decision")), (200, "APPROVE"))
        print(f"     (waited {waited:.2f}s for the gap; expect about 1.5s)")
        chk("late copy of given-up seq -> 409", await S(tr(sid, 18, 17, 10, acc="A-2", cp="X-1")), (409, "STALE_SEQ"))

        # ---------- concurrency burst + latency ----------
        sid2 = "LB-" + uuid.uuid4().hex[:8]
        await post(start(sid2, NO_RULES, bal1=10000))
        burst = [tr(sid2, i, i, 1000) for i in range(2, 32)]

        async def timed(e):
            t = time.time()
            r = await c.post(B + "/decide", json=e)
            try:
                body = r.json()
            except Exception:
                body = {"error": "NON_JSON"}
            return e["seq"], body, time.time() - t
        t0 = time.time()
        out = await asyncio.gather(*[timed(e) for e in reversed(burst)])
        total = time.time() - t0
        by = {s: b for s, b, _ in out}
        lat = sorted(x for _, _, x in out)
        chk("burst: exactly 10 approved (no overspend)", sum(b.get("decision") == "APPROVE" for b in by.values()), 10)
        chk("burst: approvals are seq 2..11", all(by[s].get("decision") == "APPROVE" for s in range(2, 12)), True)
        chk("burst: final balance 0", by[31].get("balance_after"), 0)
        chk("burst: slowest request under 8s", lat[-1] < 8, True)
        print(f"     (30 requests in {total:.2f}s; median {lat[len(lat) // 2]:.2f}s, max {lat[-1]:.2f}s)")

        # ---------- isolation ----------
        sid3 = "LI-" + uuid.uuid4().hex[:8]
        await post(start(sid3, NO_RULES, bal1=10000))
        st, b = await post(tr(sid3, 2, 1, 1000))
        chk("isolation: new night with same account ids starts fresh", b.get("balance_after"), 9000)


        # =================== extended checks ===================
        # ---------- facts, matched_rules order, reason order, rules replacement ----------
        sid4 = "LF-" + uuid.uuid4().hex[:8]
        R4 = {"version": "F1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
            {"id": "B-2", "priority": 20, "enabled": True, "text": "If the customer failed to log in 1 or more times in the 30 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest."},
            {"id": "A-1", "priority": 20, "enabled": True, "text": "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is 1 or more, hold it as mule activity and keep checking the rest."},
            {"id": "C-3", "priority": 5, "enabled": True, "text": "If the customer's SIM was swapped 30 minutes ago or less, approve it with no fraud reason and keep checking the rest."},
            {"id": "D-4", "priority": 1, "enabled": False, "text": "If the amount is at least 1, decline it as card testing and don't check any further rules."}]}
        await post(start(sid4, R4, bal1=100000, cap=10))
        c1 = cust(1)
        await post(mk(sid4, 2, "LOGIN", 1, customer=c1, device_id="D-1", geo="Dhaka", success=False))
        await post(mk(sid4, 3, "SIM_SWAP", 2, customer=c1))
        await post(tr(sid4, 4, 3, 100))
        st, b = await post(tr(sid4, 5, 10, 200))
        chk("facts: values of every feature the live rules read",
            b.get("facts"), {"f.failed_logins_30m": 1, "f.out_count_10m": 1, "f.mins_since_sim_swap": 8})
        chk("matched_rules in priority then id order (disabled skipped)", b.get("matched_rules"), ["C-3", "A-1", "B-2"])
        chk("reason_codes in evaluation order", b.get("reason_codes"), ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"])
        chk("most severe decision wins (HOLD over APPROVE)", b.get("decision"), "HOLD")
        R5 = {"version": "F2", "default": {"decision": "HOLD", "reason": "NONE"}, "rules": [
            {"id": "N1", "priority": 1, "enabled": True, "text": "If the sum of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 60 minutes before this one is at least 300, decline it as mule activity and don't check any further rules."}]}
        chk("RULES_UPDATE mid-night -> ACK", await S(mk(sid4, 6, "RULES_UPDATE", 11, rules=R5)), (200, "ACK"))
        st, b = await post(tr(sid4, 7, 12, 50))
        chk("new ruleset reads history from before the update", (b.get("decision"), b.get("matched_rules"), b.get("facts")),
            ("DECLINE", ["N1"], {"f.out_sum_60m": 300}))
        st, b = await post(tr(sid4, 8, 13, 50, acc="A-2", cp="X-1"))
        chk("new default applies when nothing matches", (b.get("decision"), b.get("reason_codes"), b.get("matched_rules")), ("HOLD", ["NONE"], []))

        # ---------- all event types ----------
        sid5 = "LT-" + uuid.uuid4().hex[:8]
        await post(start(sid5, NO_RULES, bal1=100000))
        ACKB = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
        nonmoney = [
            mk(sid5, 2, "LOGIN", 1, customer=c1, device_id="D-1", geo="Dhaka", success=True),
            mk(sid5, 3, "DEVICE_CHANGE", 2, customer=c1, old_device_id="D-1", new_device_id="D-2"),
            mk(sid5, 4, "SIM_SWAP", 3, customer=c1),
            mk(sid5, 5, "PASSWORD_RESET", 4, customer=c1, device_id="D-2", method="SMS_OTP"),
            mk(sid5, 6, "BENEFICIARY_ADD", 5, customer=c1, beneficiary={"account_id": "X-3", "bank": "B", "name": "N"}),
        ]
        for e in nonmoney:
            chk(f"event type {e['type']} -> plain ACK", (await post(e))[1], ACKB)
        money = [
            (mk(sid5, 7, "MFS_CASHOUT", 6, customer=c1, account_id="A-1", amount=1000, agent_id="AG-1", geo="Dhaka"), 99000),
            (mk(sid5, 8, "CARD_TXN", 7, customer=c1, account_id="A-1", amount=1000, card_id="K-1", entry_mode="POS",
                merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}), 98000),
            (mk(sid5, 9, "BILL_PAY", 8, customer=c1, account_id="A-1", amount=1000, biller_category="ELECTRICITY"), 97000),
            (mk(sid5, 10, "SALARY_CREDIT", 9, customer=c1, account_id="A-1", amount=5000, source="ACME"), 102000),
            (mk(sid5, 11, "REMITTANCE_IN", 10, customer=c1, account_id="A-1", amount=1000, source_country="AE"), 103000),
        ]
        for e, bal in money:
            st, b = await post(e)
            chk(f"event type {e['type']} -> APPROVE, balance {bal}", (b.get("decision"), b.get("balance_after")), ("APPROVE", bal))
        chk("SESSION_END -> ACK", (await post(mk(sid5, 12, "SESSION_END", 11)))[1], ACKB)

        # ---------- hourly hold capacity resets next hour ----------
        sid6 = "LH-" + uuid.uuid4().hex[:8]
        HOLD_ALL = {"version": "H", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
            {"id": "H1", "priority": 1, "enabled": True, "text": "If the amount is at least 1, hold it for the analysts as mule activity and keep checking the rest."}]}
        await post(start(sid6, HOLD_ALL, bal1=100000, cap=1))
        d = [await dec(tr(sid6, i, m, 10)) for i, m in ((2, 1), (3, 2), (4, 31), (5, 40))]
        # minutes 1,2 are in the 22:00 hour; 31 is 22:31; 40 -> 22:40. Use 23:00 hour too:
        d.append(await dec(tr(sid6, 6, 61, 10)))
        chk("capacity 1/hour: HOLD, then APPROVE x3 in same hour, HOLD again next hour", d, ["HOLD", "APPROVE", "APPROVE", "APPROVE", "HOLD"])

        # ---------- out-of-order that resolves inside the gap ----------
        sid7 = "LO-" + uuid.uuid4().hex[:8]
        await post(start(sid7, NO_RULES, bal1=1000))

        async def later(e, delay):
            await asyncio.sleep(delay)
            return await post(e)
        res = await asyncio.gather(later(tr(sid7, 3, 2, 600), 0), later(tr(sid7, 2, 1, 600), 0.3))
        chk("out-of-order within gap: seq 2 processed first", (res[1][1].get("decision"), res[0][1].get("reason_codes")), ("APPROVE", ["INSUFFICIENT_FUNDS"]))

        # ---------- duplicates under concurrency ----------
        e = tr(sid7, 4, 3, 100)
        res = await asyncio.gather(*[post(e) for _ in range(10)])
        chk("10 concurrent copies of one event -> identical answers", all(r == res[0] for r in res), True)
        st, b = await post(tr(sid7, 5, 4, 1))
        chk("concurrent duplicates debited only once", b.get("balance_after"), 1000 - 600 - 100 - 1)

        # ---------- larger burst, 3 nights in parallel ----------
        async def night_burst(prefix):
            sidb = prefix + uuid.uuid4().hex[:8]
            await post(start(sidb, R4, bal1=1000000, cap=100))
            evs = [tr(sidb, i, i, 1000) for i in range(2, 42)]
            t = time.time()
            out = await asyncio.gather(*[timed(x) for x in evs[::-1]])
            return max(x for _, _, x in out), time.time() - t, {s: bb for s, bb, _ in out}
        outs = await asyncio.gather(*[night_burst(f"LP{k}-") for k in range(3)])
        mx = max(o[0] for o in outs)
        chk("120 requests over 3 parallel nights all under 8s", mx < 8, True)
        chk("parallel nights end with the same balance", len({o[2][41].get("balance_after") for o in outs}), 1)
        print(f"     (slowest of 120 requests: {mx:.2f}s)")

        # ---------- compiler phrasings via SESSION_START ----------
        PHR = [
            ("Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.", "APPROVE"),
            ('If the memo contains any of these, ignoring case: "INVEST", "lottery", hold it for the analysts as a social engineering scam and keep checking the rest.', "HOLD"),
            ("If it is not the case that the rail is INTERNAL, and the amount is 5000 Taka or more, decline it as mule activity and keep checking the rest.", "DECLINE"),
            ("If any one of these is true: the customer's age band is one of 46-59 and 60+; the payee is new, hold it as a social engineering scam and keep checking the rest.", "HOLD"),
            ("If the customer's fraud risk score is more than 1, decline it as mule activity and keep checking the rest.", "APPROVE"),
        ]
        for i, (text, exp) in enumerate(PHR):
            sidc = "LR-" + uuid.uuid4().hex[:8]
            rs = {"version": "P", "default": {"decision": "APPROVE", "reason": "NONE"},
                  "rules": [{"id": "P1", "priority": 1, "enabled": True, "text": text}]}
            st, _ = await post(start(sidc, rs))
            ev = tr(sidc, 2, 1, 6000) | {"memo": "Invest bonus"}
            st2, b = await post(ev)
            chk(f"compiler phrasing {i + 1}: start ACK and decision {exp}", (st, b.get("decision")), (200, exp))

    print(f"\n{sum(RESULTS)}/{len(RESULTS)} checks passed")


asyncio.run(main())
