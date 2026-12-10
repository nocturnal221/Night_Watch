# Night Watch — BYTECITY AI Hackathon, RUET CSE Fest 2K27

Real-time fraud rule engine for Byte City Bank. One HTTP service:

- `GET /health` → `{"status":"ok"}`
- `POST /decide` → one decision per bank event, in seq order

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8000 --workers 1
```

**Single worker is required.** State (balances, holds, freezes, history,
per-session ordering) lives in memory in one process. Multiple workers
would split balances and break the ledger.

## Deploy (Render, free tier)

Render settings: Python, build `pip install -r requirements.txt`,
start `uvicorn app:app --host 0.0.0.0 --port $PORT --workers 1`.
See `render.yaml`. Keep the service up until 12 Dec 2026, 10:00 PM.

## Tests (all passing locally, 2026-12-10)

```bash
.venv/bin/python test_night0.py http://127.0.0.1:8000 /tmp/bytecity/problem_set/Night_Watch_Night_0.json
# 7/7

.venv/bin/python test_parser.py
# 20/20 synthetic rule phrasings

.venv/bin/python test_extra.py http://127.0.0.1:8000
# 24/24: card-count HOLD, duplicates, validation, freeze, hold capacity,
# analyst verdict release, out-of-order gap / stale, concurrency
```

## How it works

- **Ordering:** events are processed in `seq` order per `session_id`.
  Out-of-order events are buffered and waited on up to
  `gap_timeout_ms` (1500 ms). If the missing seq never arrives, its slot
  is given up, later buffered events are processed, and a late copy gets
  `409 STALE_SEQ`. Duplicates return the exact first response;
  a different payload for the same seq gets `409 PAYLOAD_MISMATCH`.
  Invalid events (`400`) change no state and do not take their seq turn.
- **Ledger:** available balance = opening + credits − approved debits −
  reserved holds. HOLD reserves, analyst `FRAUD` releases,
  `LEGIT` captures (and credits an INTERNAL receiver). `DECLINE`
  changes nothing. Money in is always credited, even to a frozen account.
  Per-account locking is via the per-session asyncio condition, so
  concurrent requests for the same account cannot double-spend.
- **Pipeline (in order):** money-in → frozen → insufficient funds →
  rule engine → hold capacity (per Dhaka hour) → freeze → apply.
- **Rules:** English rule texts are compiled by a deterministic
  hand-written parser (`rule_parser.py`, no LLM API, no key, fast
  enough for the 8 s limit). It covers Rule Language §1.7:
  `all` / `any` / `not`, `both` / `either`, `all of these` /
  `any one of these`, empty lists/groups, `is missing or null`,
  `contains_any`, `in` / `not_in`, `eq` / `neq` with strict types
  (`the number 1` vs `the string "7000"`), boundaries
  (`or more`, `at least`, `more than`, `or less`, `no more than`,
  `less than`), quoted values, and every keyword in the keyword table.
- **Facts in responses:** only `f.*` features and built-in facts
  (`account.balance`, `txn.*`, `counterparty.*`) that an enabled rule
  reads. `event.*` fields are never echoed (Problem Statement §8.2).
- **Rule evaluation (documented assumption):** rules are sorted by
  `(priority, id)`, enabled only. Every matching rule is collected
  until a `stop` rule matches. The final decision/reason is the
  **last** matching rule (a later rule overrides an earlier one when
  `stop=False`); with no match, the ruleset default is used.
  Freeze applies when the final decision is DECLINE and **any**
  matched DECLINE rule has `freeze=True`.
- **Analyst verdicts:** a `FRAUD` verdict on a TRANSFER marks its
  payee in `counterparty.confirmed_fraud` for the rest of that night,
  whatever the transfer's decision was.

## Files

- `app.py` — FastAPI service, validation, ordering, ledger, pipeline
- `rule_parser.py` — English → compiled rule parser
- `test_night0.py`, `test_extra.py`, `test_parser.py` — tests above
