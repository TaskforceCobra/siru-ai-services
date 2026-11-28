# siru-ai-service: SIRU Concierge

A personal AI between each SIRU customer and the SIRU platform. It understands what they need, remembers them
with consent, and prepares orders, refills and bookings. **The customer approves every order, payment and
booking with a tap: "You approve. SIRU never decides."**

Everything runs locally: Postgres, a mock SIRU API over the Part 2 tables, the AI service and a chat UI.
Read [docs/design_note.md](docs/design_note.md) for the architecture and the decisions behind it.

## Quick start

Requirements: Docker Desktop (with Compose v2). Nothing else is needed on the host.

```bash
cp .env.example .env          # then set ANTHROPIC_API_KEY (and optionally SARVAM_API_KEY)
docker compose up -d --build  # one command: Postgres, migrations + seed, mock API, AI service, UI
```

Then open:
- **Customer chat:** http://localhost:5173
- **Pharmacist view:** http://localhost:5173/#pharmacist

| Task | Command |
|---|---|
| Reset to a clean seed (re-run any scene) | `bash scripts/reset.sh` |
| All tests and evals (one command) | `bash scripts/check.sh` |
| Tool validation report only | `docker compose exec ai-service python -m siru_ai.validate_tools` |
| Eval suite only | `docker compose exec ai-service python -m siru_ai.evals` |
| Stop everything | `docker compose down` (add `-v` to delete the database volume) |

Reports are written to [docs/tool_validation_report.md](docs/tool_validation_report.md) and
[docs/eval_report.md](docs/eval_report.md).

### Keys

| Variable | Needed for | Without it |
|---|---|---|
| `ANTHROPIC_API_KEY` | The agent (free-text turns), the classifier, reading prescription photos | Rules paths still work: emergency, dose questions, memory view and forget, taps, the Day 10 greeting and refills. Free-text turns return an error. |
| `SARVAM_API_KEY` | Tamil and English speech-to-text and spoken replies | Voice notes recorded in **Chrome** are transcribed by the browser's Web Speech API, and replies are spoken by the browser. Uploading an audio file needs the key. |

Optional switches in `.env`:

| Variable | Default | Effect |
|---|---|---|
| `SIRU_MODEL` | `claude-opus-5-5` | Main agent model. `claude-sonnet-5-5` roughly halves the cost per turn. |
| `PHARMACY_CHOICE_MODE` | `user_chooses` | `siru_picks` lets SIRU choose the pharmacy (F13). |
| `RX_COVERS_SAME_GENERIC` | `true` | Whether an approved prescription covers same-generic brands. |
| `SIRU_TODAY` | `2026-11-24` | Default simulated date. The UI's Day 1 / Day 10 switch overrides it per request. |
| `DEMO_TOOL_DELAY_MS` | `0` | Slows every tool call, so you can stop the service mid-turn for the crash-resume demo. |

## Using the demo

1. Pick a customer (Priya, Murugan, Arjun) and a day (Day 1 = 24 Nov 2026, Day 10 = 3 Dec 2026). Opening a
   session sends the session-open turn, so Day 10 starts with the refill greeting.
2. Type a message, record a voice note (microphone button; Chrome), or upload a prescription photo (camera
   button). For Priya, choose who the photo is for. A sample is in `docs/samples/rx_saroja_mox500.png`.
3. Cards carry the buttons: choose a pharmacy, choose a brand, Confirm order, Pay with UPI, Cash on delivery,
   book a doctor slot, delete a memory.
4. Prescription orders wait for a pharmacist. Open the pharmacist view in a second tab and approve them; the
   order card in the chat updates in place and the payment buttons appear.
5. The right-hand panel shows each turn's trace: route, agent, tool calls with endpoints and tables, memory
   operations, guard results, model tokens, latency and `cost_inr`. "Memory and audit" shows consents, memories
   and every audit row.

## Layout

| Path | What |
|---|---|
| `db/` | Forward-only migration runner (`migrate.py`), migrations per schema, Part 2 seed, guardrail rule source (`rules/guardrails_v1.py`) |
| `mock_siru_api/` | **Separate package:** mock SIRU platform API. Owns prices, stock, orders, payments, prescriptions, doctors and the pharmacist queue |
| `ai_service/siru_ai/` | The concierge: `app.py` (HTTP + SSE), `turn.py` (pipeline), `router.py`, `guardrails.py`, `llm.py`, `memory.py`, `threads.py`, `tools/` (care, commerce, booking, memory), `speech.py`, `vision.py`, `evals.py` |
| `ai_service/tests/` | Rule tests (one per guardrail row) and router/guard tests |
| `ui/` | React chat UI, trace panel, pharmacist view; the dev server acts as the local gateway and adds service keys |
| `docs/` | Design note, tool validation report, eval report, sample prescription |
| `scripts/` | `check.sh` (all tests and evals), `reset.sh`, `make_sample_rx.py` |

## Assumptions (pending confirmation from SIRU)

| # | Assumption | Where |
|---|---|---|
| 1 | An approved prescription covers same-generic brands for that member, so Amlodac 5 is priced next to Amlong 5. Brands are never swapped automatically. | `RX_COVERS_SAME_GENERIC` |
| 2 | A spoken "yes" shows the bill again; only a tap writes an order, payment or booking (C5). | tap gate |
| 3 | Every order with a prescription item waits for a pharmacist, even with a valid prescription (M8, O5). Payment opens after approval. | mock API |
| 4 | Customer coordinates were added so the brief's distances hold. Arjun is about 1.5 km from Avadi Care. | seed |
| 5 | `doctor_slots`: three slots per doctor on Day 1 and Day 10 (10:00, 12:00, 17:00 IST). | seed |
| 6 | Arjun's preference memory comes from his Day 1 chat (the seed has none). | agent |
| 7 | Refill timing is the median gap between the customer's own purchases. One purchase is not a pattern, and we never guess a dose. | `predict_refills` |

## Runbook

**Health:** `curl localhost:8080/health` (AI service: tools, guardrail policy version) and
`curl localhost:8081/health` (mock API).

| Symptom | Likely cause | Fix |
|---|---|---|
| `docker compose up` fails at `migrate` | Database not ready, or a migration error | `docker compose logs migrate`. Fix the SQL, then run `bash scripts/reset.sh`. Migrations are forward-only. |
| Free-text turn returns an `AuthenticationError` | `ANTHROPIC_API_KEY` missing or wrong | Set it in `.env`, then `docker compose up -d ai-service` to reload the environment |
| Voice note fails with "speech-to-text is not configured" | No `SARVAM_API_KEY`, and the browser did not transcribe | Use Chrome and the microphone button, or set `SARVAM_API_KEY` |
| A Day 10 greeting says nothing is due | An earlier run already bought the refill on the simulated day | `bash scripts/reset.sh`, then New chat |
| Pay button says "unknown card" | The order card was not refreshed after the pharmacist decided | Wait for the card to refresh (every 3 s) or reload the page; the thread is server-held |
| A turn seems stuck after a crash | Its heartbeat is still fresh | Wait about 6 s (`TURN_STALE_SECONDS`); the client retries and the next worker resumes from the checkpoint. The sweeper resumes orphaned turns after about 18 s. |
| Costs look wrong | Prices for the model | See `PRICES` in `ai_service/siru_ai/llm.py`; `USD_INR` sets the exchange rate |

**Crash-resume drill (Scene 10):**
1. Set `DEMO_TOOL_DELAY_MS=4000` in `.env`, then run `docker compose up -d ai-service`.
2. Send a message that triggers tools.
3. While the trace shows a tool running, run `docker compose restart ai-service`.
4. The UI shows "reconnecting" and retries the same turn. The trace shows `Resumed from step N`, and the reply completes without repeating writes.

**Data and privacy:**
- Turn inputs are stored redacted.
- Prescription images are not stored.
- Memory deletes are hard deletes; their audit rows keep only ids and reasons.
- Secrets come only from `.env`, which is git-ignored.
