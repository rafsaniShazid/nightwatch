"""Replay a Night file (e.g. Night_Watch_Night_0.json) against a running service and diff the answers.

Usage: python tests/replay.py http://localhost:8000 tests/Night_Watch_Night_0.json
Deliveries of the same out-of-order wave block are sent concurrently with a small stagger.
"""
import asyncio
import json
import sys
import uuid

import httpx


def diff(exp, got):
    probs = []
    for k, v in exp.items():
        if k == "explanation":
            continue
        if k == "facts":
            gf = got.get("facts") or {}
            for fk, fv in v.items():
                if gf.get(fk, "<absent>") != fv:
                    probs.append(f"facts.{fk}: expected {fv!r} got {gf.get(fk, '<absent>')!r}")
            continue
        if got.get(k) != v:
            probs.append(f"{k}: expected {v!r} got {got.get(k)!r}")
    return probs


async def send(client, base, ev, delay=0.0):
    await asyncio.sleep(delay)
    r = await client.post(base + "/decide", json=ev)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"_raw": r.text}


async def main(base, path):
    night = json.load(open(path, encoding="utf-8"))
    sid = "T-" + uuid.uuid4().hex[:8]  # fresh session each run
    dels = night["deliveries"]
    for d in dels:
        d["event"]["session_id"] = sid
    ok = bad = 0
    async with httpx.AsyncClient(timeout=10) as client:
        i = 0
        while i < len(dels):
            d = dels[i]
            if d["wave"] == "seq":
                group = [d]
                i += 1
            else:
                key = (d["wave"], d.get("block"))
                group = []
                while i < len(dels) and (dels[i]["wave"], dels[i].get("block")) == key:
                    group.append(dels[i])
                    i += 1
            res = await asyncio.gather(*[send(client, base, g["event"], 0.05 * j) for j, g in enumerate(group)])
            for g, (st, body) in zip(group, res):
                probs = [] if st == g["status"] else [f"status: expected {g['status']} got {st}"]
                probs += diff(g["body"], body)
                tag = f"seq {g['event'].get('seq')} {g['event'].get('type')}"
                if probs:
                    bad += 1
                    print("FAIL", tag, *probs, sep="\n   ")
                else:
                    ok += 1
                    print("ok  ", tag)
    print(f"\n{ok} ok, {bad} failed")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
