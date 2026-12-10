---
title: Night Watch
emoji: 🌃
colorFrom: indigo
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# Night Watch: Byte City AI Hackathon, Mission 01

A real-time fraud rule engine for the fictional Byte City Bank. It is one HTTP service with
`GET /health` and `POST /decide`, built for the RUET CSE Fest 2K27 online preliminary.

## Tech stack
- Python 3.11+, FastAPI and Uvicorn. Everything runs on one asyncio event loop with **one worker**.
- All state is in memory, per `session_id`. No database.
- The rule compiler is deterministic and hand-written. It does not call an LLM at runtime.

## Run locally
```bash
pip install -r requirements.txt
uvicorn app:app --port 8000 --workers 1
python tests/replay.py http://localhost:8000 tests/Night_Watch_Night_0.json
python tests/test_compiler.py   # 484 reworded rule texts, every keyword
```

## Deploy
The service must run as **a single always-on instance**, because state lives in memory. Free tiers that
sleep or restart lose the state of any live night.
- **Railway:** `railway.json` / `Procfile` are included. Deploy from GitHub; Railway sets `PORT`.
- **Render:** `render.yaml` is included. Use a paid instance that does not sleep.
- **Hugging Face Spaces (Docker SDK):** the front-matter at the top of this README configures the Space (`sdk: docker`, `app_port: 7860`). Push this folder to the Space repo. The URL is `https://<user>-<space>.hf.space`.
- **Docker / any VPS:** `docker build -t nightwatch . && docker run -p 7860:7860 nightwatch`.

## How it works
| File | Role |
|---|---|
| `app.py` | HTTP layer. It does validation, per-night ordering by `seq`, duplicate and mismatch detection, and a gap timeout. After `gap_timeout_ms`, a missing seq is given up and a late copy gets `409 STALE_SEQ`. |
| `validate.py` | Request schema checks (400 codes from §8.4). |
| `engine.py` | Per-night ledger and the §10.2 pipeline. It covers credits, frozen accounts, funds, rules, hourly hold capacity, freezes, analyst verdicts and confirmed-fraud payees. |
| `features.py` | Every built-in fact and feature in the keyword table, computed from the night's history. |
| `compiler.py` | Turns the desk's spoken English into exact rules (`all` / `any` / `not` / leaf). |
| `tests/test_compiler.py` | Stress test: reworded rule texts for every keyword, nested groups and invalid texts. |
| `tests/replay.py` | Replays a Night file against a running service and diffs every answer. |

### Rule compiler
1. Quoted values, value lists, the "four kinds of outgoing payment" phrase and "or more" / "or less" are protected as tokens.
2. The outcome is pulled out using the desk's fixed words: approve/hold/decline it, the reason phrase, "freeze the account", and "don't check any further rules" / "keep checking the rest".
3. The condition is parsed by a backtracking parser that follows the desk's grouping words: "both … and", "either … or", "three things: …", "any one of these: …" and "it is not the case that …".
4. Each leaf becomes (fact, op, value). The comparison words map to the operator, and the remaining words map to one keyword: event type, key, window, sum/max/distinct/"since", and whether the current event is included.
5. A rule that names something outside the keyword table reads a missing fact. A text that cannot be parsed gives `422 COMPILATION_FAILED`.

### Decision combination
When several rules match (non-stop rules), the decision is the most severe one (DECLINE > HOLD > APPROVE).
`reason_codes` holds the matched rules' reasons in evaluation order, de-duplicated. NONE is dropped when another reason is present.

## AI tools used
- **Claude Code (Anthropic, Claude Opus)** was used as a coding assistant to write and test this service.
- The service itself uses no AI model at runtime.

## Credits
FastAPI, Uvicorn and httpx (open-source, MIT/BSD).
