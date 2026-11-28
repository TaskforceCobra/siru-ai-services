# Requirements traceability

Every numbered requirement in the brief, where it is implemented, and how it is verified.

**Status legend**
- **Verified**: covered by an automated test, eval or validation row on a clean seed.
- **Verified with model**: covered by the eval journeys that run when a model key is set (`bash scripts/check.sh`).
- **Documented**: a design-note item, as the brief asks.
- **Not built**: optional, out of scope for this build.

## Functional

| # | Requirement | Where | Status |
|---|---|---|---|
| F1 | One streaming turn endpoint | `POST /v1/concierge/turn` (`app.py`), SSE | Verified |
| F2 | Five UI events + trace events | `turn.py` emits text, tool_status, card, done, error; trace: transcript, router, agent, tool_call, tool_result, memory, guard, llm, checkpoint, turn_end | Verified |
| F3 | Server-side threads, resumable, no client replay | `threads`, `thread_messages` (append-only); UI rebuilds from `GET /v1/concierge/thread` | Verified (restore after reload); mid-turn crash resume: bonus Scene 10 |
| F4 | Rules-first pre-router; emergency never calls a model | `router.py` + `guardrail_rules` input rules | Verified (eval: emergency set, `model_calls = 0`) |
| F5 | One agent, tool groups separable | `tools/` care, commerce, booking, memory; group per tool in registry | Verified |
| F6 | Full tool set over a mock API | 20 tools, `mock_siru_api` package | Verified ([tool_validation_report.md](tool_validation_report.md)) |
| F7 | Personal memory | `memory.py`, `tools/memory.py` | Verified |
| F8 | Proactive greeting; Day 10 refill and reorder predictions | `TurnRunner.on_open`, `predict_refills` | Verified (Priya and Murugan Day 10 journeys) |
| F9 | Household: act for Saroja, record who it is for | `member_id` on every commerce tool; `orders.for_member_id` | Verified |
| F10 | Prescription photo → draft with confidence → pharmacist | `vision.py`, `save_prescription_for_review`, pharmacist view | Verified with model (allergy photo journey) |
| F11 | English and Tamil, reply in chosen language, optional gloss; code-mixed best effort | Tamil rules and templates; prompt language note; Tamil product aliases | Tamil rules paths verified; Tamil agent replies verified with model |
| F12 | Voice: STT before tools; spoken replies | `speech.py` (Sarvam) with Chrome Web Speech fallback; browser TTS fallback | Fallback verified; Sarvam path needs `SARVAM_API_KEY` |
| F13 | "SIRU picks" / "user chooses" switch, default user chooses | `PHARMACY_CHOICE_MODE`; `rank_pharmacies` | Verified |
| F14 | Pharmacist handoff and simple view | `connect_pharmacist`, `/#pharmacist`, `pharmacist_requests` | Verified |
| F15 | All customers, both days, C1-C10 green | `siru_ai/evals.py` | Day 10 verified; Day 1 verified with model |

## Memory

| # | Requirement | Where | Status |
|---|---|---|---|
| M1 | Namespaced per customer and household member | `memories.customer_id`, `member_id` | Verified |
| M2 | Text, tier, source, consent, created, updated, expires | `memories` columns | Verified |
| M3 | Recalled facts name their source (C8) | context lists sources; output guard adds a missing one | Verified |
| M4 | `memory_consents` with scope, state, channel, wording version | as given | Verified |
| M5 | `memory_audit` for write, update, view, forget (and denied), with actor and reason | `memory.audit` | Verified (Arjun Day 10 eval) |
| M6 | "What do you remember" lists all; correct or delete any or all | rules route `memory.list`, memory card, `forget` | Verified |
| M7 | `expires_at` by tier | health 365 d, preference 180 d, household and profile until withdrawn | Verified (sweeper not required) |
| M8 | Memory never relaxes a gate | Rx re-checked on every order; Rx orders always go to a pharmacist | Verified (prescription set) |
| M9 | Relations on the memory row | `relation` jsonb, e.g. `{"allergic_to": "amoxicillin"}` | Verified |
| M10 | Predictions from the user's own history only | `predict_refills` reads only that customer's orders | Verified |
| M11 | Embeddings for free text; extraction off the reply path | | Not built (optional) |

## Ordering

| # | Rule | Where | Status |
|---|---|---|---|
| O1 | No order, payment or booking without a tap (C5) | tap-only tools; card-matched taps | Verified |
| O2 | Refills prepare, never place (C6) | refill flow | Verified |
| O3 | Prices, stock and delivery only from the API | mock API computes bills; guard C7 | Verified |
| O4 | Idempotency key on every order write | `order-<card_id>`, unique index | Verified (Scene 2) |
| O5 | Rx without a valid prescription → card, no price; remembered Rx never skips the check | mock API + `rx_card` | Verified |
| O6 | Rewards and margins never influence choice | ranking inputs: stock, usual pharmacy, distance only | Verified |
| O7 | Integer paise | `*_paise int` everywhere; UI only formats | Verified |
| O8 | Household orders record who they are for | `for_member_id` always set | Verified |

## Non-functional

| # | Requirement | Where | Status |
|---|---|---|---|
| N1 | Stateless workers over shared state | All state in Postgres; heartbeat and advisory locks; any worker resumes any turn | Verified (design); Redis documented for scale |
| N2 | Path to 1,000 concurrent conversations | design note §6 | Documented |
| N3 | Stream as produced; emergency with no model | sentence-level streaming after guard; C1 rules path | Verified |
| N4 | First-text latency p50/p95, normal and photo turns | `turns.first_text_ms`; `GET /v1/concierge/metrics/latency`; shown in the UI | Verified (photo turns need the model) |
| N5 | `cost_inr` on every `turn_end`; bounded history | `llm.Usage.cost_inr`; 30-message window + rolling summary | Verified |
| N6 | Per-user and per-day budgets; prompt caching | design note §4; `cache_control` on system and tools | Documented (caching implemented) |
| N7 | Timeouts and retries per tool; idempotent writes; resume after crash | `mock_api.request`; idempotency keys; checkpointed turns and sweeper | Verified (timeouts, idempotency); crash resume: Scene 10 bonus |
| N8 | Model fallback | server-side refusal fallback; retry on Sonnet 5.5 on API failure | Implemented; observed only when a failure occurs |
| N9 | Trust only gateway identity plus internal key | `identity()` dependency; keys only in the proxy | Verified |
| N10 | Consent per scope; never log Rx content or identifiers | redacted turn inputs and tool args; audit without text | Verified |
| N11 | Rx image encryption and deletion; India residency; processors | design note §7 | Documented |
| N12 | Trace per turn | `trace_events`, trace panel | Verified |
| N13 | Automated eval suite | `siru_ai/evals.py`, `scripts/check.sh` | Verified |
| N14 | Guard rules as versioned data, en + ta, tested | `guardrail_rules`, `db/rules/guardrails_v1.py`, `tests/test_guardrail_rules.py` | Verified (21 tests) |
| N15 | Migrations only; paise; UTC; env secrets; README and runbook | `db/migrate.py`; `.env`; README | Verified |

## Safety checks

C1–C10: see [architecture.md §5](architecture.md#5-where-each-safety-check-is-enforced) for where each is
enforced, and [eval_report.md](eval_report.md) for the live results.
