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
`GET /health` and `POST /decide`, built for the RUET CSE Fest 2K27 online preliminary (Mission 01).

## Submission
| Item | Value |
|---|---|
| Team name / Team ID | _fill in_ |
| Members | _fill in (2–4 members, leader first)_ |
| Hosted base URL (HTTPS) | _fill in_, for example `https://<user>-<space>.hf.space` |
| Deployed commit | _fill in the commit hash that is deployed_ |
| Endpoints | `GET /health` returns `{"status":"ok"}` with HTTP 200. `POST /decide` takes one event and returns one decision. |

## Tech stack
- **Language:** Python 3.10 or newer (the Docker image uses Python 3.12).
- **Web framework:** FastAPI on the Uvicorn ASGI server.
- **Concurrency:** one asyncio event loop with **one worker**, so state changes are serialised without locks.
- **Storage:** all state is in memory, per `session_id`. There is no database.
- **Rule compiler:** deterministic and hand-written in Python. It does not call an AI model at runtime.
- **Testing:** httpx, for replay and live checks against a running service.
- **Hosting:** Docker. Configs are included for Hugging Face Spaces, Railway and Render.

## Setup
Prerequisites: Python 3.10+ and pip. Docker is optional.

```bash
git clone https://github.com/rafsaniShazid/nightwatch.git
cd nightwatch
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Run
```bash
uvicorn app:app --host 0.0.0.0 --port 8000 --workers 1
curl http://localhost:8000/health   # {"status":"ok"}
```

With Docker:
```bash
docker build -t nightwatch .
docker run -p 7860:7860 nightwatch
```

## Test
```bash
python tests/test_compiler.py                                              # 520 rule texts, no server needed
python tests/replay.py http://localhost:8000 tests/Night_Watch_Night_0.json  # replays the practice night
python tests/live_check.py http://localhost:8000                            # ledger, errors, ordering, load
python tests/unseen_check.py http://localhost:8000                          # hand-derived mini-nights
```
The three last scripts need a running service. They can also be pointed at the deployed URL. Each run uses
fresh random session ids.

## Deploy
The service must run as **a single always-on instance**, because state lives in memory. A restart in the
middle of a night loses that night's state.
- **Hugging Face Spaces (Docker SDK):** the front-matter at the top of this README configures the Space
  (`sdk: docker`, `app_port: 7860`). Push this folder to the Space repo. The URL is `https://<user>-<space>.hf.space`.
- **Railway:** `railway.json` and `Procfile` are included. Deploy from GitHub; Railway sets `PORT`.
- **Render:** `render.yaml` is included. Use a paid instance, because the free plan sleeps.
- **Docker / any VPS:** see the Docker commands above.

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
| `tests/live_check.py` | End-to-end checks against a running service: ledger, validation, duplicates, gaps, bursts, hold capacity. |
| `tests/unseen_check.py` | Small nights whose expected answers were worked out by hand from the spec. |

### Rule compiler
1. Quoted values, value lists, the "four kinds of outgoing payment" phrase and "or more" / "or less" are protected as tokens.
2. The outcome is pulled out using the desk's fixed words: approve/hold/decline it, the reason phrase, "freeze the account", and "don't check any further rules" / "keep checking the rest".
3. The condition is parsed by a backtracking parser that follows the desk's grouping words: "both … and", "either … or", "three things: …", "any one of these: …" and "it is not the case that …".
4. Each leaf becomes (fact, op, value). The comparison words map to the operator, and the remaining words map to one keyword: event type, key, window, sum/max/distinct/"since", and whether the current event is included.
5. A rule that names something outside the keyword table reads a missing fact. A text that cannot be parsed gives `422 COMPILATION_FAILED`.

### Decision combination
When several rules match (non-stop rules), the decision is the most severe one (DECLINE > HOLD > APPROVE).
`reason_codes` holds the matched rules' reasons in evaluation order, de-duplicated. NONE is dropped when another reason is present.

## AI models and tools used
- **Claude Code** (Anthropic), running the **Claude Opus** model, was used as a coding assistant. It helped
  write and test the service, the rule compiler and the test scripts, and explain the code.
- The service itself uses **no AI model at runtime**. Every decision comes from the hand-written compiler and engine.
- Every team member can explain the submitted code.

## Credits
| Library / resource | Use | License |
|---|---|---|
| [FastAPI](https://github.com/fastapi/fastapi) | Web framework | MIT |
| [Starlette](https://github.com/encode/starlette) and [Pydantic](https://github.com/pydantic/pydantic) | Installed with FastAPI | BSD-3-Clause / MIT |
| [Uvicorn](https://github.com/encode/uvicorn) | ASGI server | BSD-3-Clause |
| [httpx](https://github.com/encode/httpx) | HTTP client for the test scripts | BSD-3-Clause |
| [Python](https://www.python.org/) standard library | asyncio, json, re, datetime, unicodedata | PSF |
| `tests/Night_Watch_Night_0.json` | Practice night P-03, provided by the organisers with the problem statement | Organisers' material |

Problem statement and rule language: Byte City AI Hackathon, RUET CSE Fest 2K27.
