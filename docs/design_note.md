# SIRU Concierge — design note

*siru-ai-service, local build for the take-home. About four pages.*

## 1. What it is

The concierge is its own service between the customer and SIRU. It owns **conversation, memory, routing
and safety**. It does not own commerce: products, prices, stock, orders, payments and prescriptions stay in the
platform and are reached only through the (mock) SIRU API. The boundary is enforced in the database, not just in
code: the service's Postgres role (`siru_concierge`) has no grant on the `platform` schema, so the only way to
read a price is an HTTP call that the platform answers.

```
 Chat UI (React) ──► local gateway (Vite proxy: adds service keys, sets X-Customer-Id)
                         │ SSE: text, tool_status, card, done, error (+ trace events)
                         ▼
               siru-ai-service (FastAPI, stateless workers)
   1 receive ─► 2 pre-router (rules; small classifier only for unclear text)
   ─► 3 context (profile via API, recalled memories, thread window) ─► 4 agent (one agent, tool groups
   care / commerce / booking / memory) or a rules path (no model) ─► 5 tools ─► 6 guard every sentence
   ─► 7 stream, checkpoint, trace
        │ AI-plane tools: memory, refill prediction, emergency card        │ core-plane tools (HTTP)
        ▼                                                                   ▼
   Postgres schema `concierge`                                   mock SIRU API (separate package)
   threads, thread_messages, turns, trace_events, cards,        paise, idempotency, Rx gate, pharmacist
   memories, memory_consents, memory_audit, guardrail_rules     queue ─► Postgres schema `platform`
        External: Claude (agent, classifier, prescription vision) · Sarvam (Tamil/English STT + TTS)
```

**The rules-first design is the main choice.** Anything where a mistake would hurt someone is decided by code,
and the model never sees it: emergencies (C1), dose questions (C4), taps that write orders, payments or bookings
(C5), memory controls, refill preparation (C6) and the Day 10 greeting. These paths cost ₹0, answer in about
50 ms, and behave the same every time. The model handles understanding and phrasing: symptom triage questions,
matching "my sugar tablets are finished" to products, and choosing which tools to call.

## 2. Framework choices and alternatives

| Need | Choice | Why; alternative |
|---|---|---|
| Service | FastAPI + asyncio | Native SSE and async I/O. |
| Agent loop | Hand-written loop over the Anthropic Messages API (about 150 lines in `turn.py`) | Full control over checkpointing between steps, tap-only tools and sentence-level guarding. **LangGraph** (with a Postgres checkpointer) would also work; I'd adopt it when we split into separate care/commerce/booking agents with handoffs. |
| Model gateway | Anthropic SDK directly, with a server-side refusal fallback and a second model on API failure | **LiteLLM** becomes worth it if we add a second provider. |
| Tracing | Our own `trace_events` table, streamed live to the UI | Zero extra infrastructure locally. In production, export the same events to **Langfuse** or OpenTelemetry. |
| State | Postgres only (threads, checkpoints, traces, memory) | N1 asks for "Postgres and Redis or equivalent". Postgres row heartbeats and advisory locks cover locking; Redis is added for rate limits and hot caches at scale (§6). |
| Guardrails | Rules as rows in `guardrail_rules`, generated from `db/rules/guardrails_v1.py` | Versioned, reviewable, testable. A pharmacist approval workflow for rule changes is the next phase. |
| Speech | Sarvam (saaras:v4 STT, bulbul:v3 TTS); fallback to the browser's Web Speech API | Indian vendor with strong Tamil and in-country processing. **Google Cloud STT/TTS** is the alternative. |

## 3. Data model

**Platform (mock API).** Part 2 tables kept exactly as given (`0001`). Additive changes go in `0002`:
customer coordinates (the brief gives distances), product aliases in English and Tamil, `prescription_uploads`
(AI drafts), `payments`, `doctor_slots`, `appointments`, `pharmacist_requests` and `pharmacist_messages`, money
and status checks, and one open cart per customer and household member.

**Concierge.** `memory_consents`, `memories`, `memory_audit` and `guardrail_rules` as given, plus:
- `threads` (window start, rolling summary)
- `thread_messages`: append-only; assistant content is stored exactly as returned, so thinking signatures replay correctly
- `turns`: status, heartbeat, step, tokens, cost_inr, first-text latency
- `trace_events`
- `cards`: every button a customer can tap must name a card we issued (C5)

**Idempotency.** The order key is `order-<card_id>` of the Confirm button the customer tapped. A retried tap
returns the same order, and a unique index on the platform rejects a race (O4). Payments and bookings use the
same pattern. A retried turn with the same `turn_id` replays its stored output and runs nothing twice.

**Crash resume (N7).** The transcript *is* the checkpoint: every model reply and every set of tool results is
appended before the next step, and the turn heartbeats every 2 seconds. If a worker dies, the client retries
the same `turn_id`; the next worker sees a stale heartbeat, claims the turn, replays what was already shown, and
continues from the last message. If tools were requested but not run, it runs them. Writes are idempotent, so
re-running a step is safe. A background sweeper resumes orphaned turns with no client attached.

## 4. Read path and token budget

**Per turn, the service recalls:**
1. The profile from the platform: name, language, household with member ids, usual pharmacy. These are
   *records*, read live and never copied into memory (the "Record vs Memory" rule).
2. Unexpired memories for the customer and their household, at most 12. Health comes first (it matters for
   safety), then household, preference, profile; within a tier, most recently updated first. Each recall is
   audited as a `view` by the agent.
3. Consent state per scope.
4. The thread window: the last 30 messages at most. Older turns become a rolling summary (N5), so no history
   is replayed from the client and cost doesn't grow with conversation length.

**Prompt layout, for caching.** Frozen system prompt (~1.1k tokens), then tool definitions (~3–4k tokens), both
marked with `cache_control`. The tool list is identical on every turn, all groups in registry order, with the route's groups passed as a hint. This is required by Opus 5.5's preserved thinking: each thinking block is bound to the exact system prompt, tools and earlier messages, so changing the tool list per route made the next turn fail. Where history is deliberately shortened, `block_binding.prefix_mismatch_behavior: drop_block` drops stale thinking instead of failing. Everything that changes (date, profile, memories, safety flags, language) goes in a
mid-conversation `system` message *after* the customer's message, so the cached prefix stays valid across turns
and customers.

**Budget per agent turn.** At most 8 model steps (typically 2–3). `max_tokens` is 4,096 per step, with effort
`low`. On Claude Opus 5.5 ($4/$20 per million tokens in/out; cache reads $0.20), a typical three-step turn is
~15k input tokens, mostly cached, and ~600 output tokens. That is an *estimate* of ₹2–5 per agent turn;
`cost_inr` measured on every `turn_end` is the source of truth. Rules turns are ₹0. Switching `SIRU_MODEL` to
Claude Sonnet 5.5 roughly halves the price.

**Token budgets (N6, documented, not enforced in this build).** Per customer: 60k input and 6k output tokens per
day. Over budget, the service degrades to the rules paths plus a Sonnet-class model, and records a trace event.
Per day globally: an alert at 80% of the spend cap, and model turns are shed before rules turns. Enforcement is
a Redis counter keyed by customer and day, incremented from `turn_end`.

## 5. Memory: consent and retention policy

- **Consent first.** Scopes are health, household and preference; the latest row in `memory_consents` wins. A
  health-tier write needs `health = granted` (C9). Otherwise nothing is written and an audit row
  `op=denied` records why. Arjun declined health, so the service never stores a health fact for him, even if he
  states one.
- **Every fact has a source** ("told SIRU in chat, 12 Aug"), and the guard adds the source to any sentence that
  uses a memory without naming one (C8).
- **Retention by tier (M7):** health 365 days after last update; preference 180 days; household and profile
  until withdrawn. `expires_at` is set on write and recall ignores expired rows; a sweeper that hard-deletes them
  is the next phase.
- **View, correct, forget (M6):** "What do you remember about me?" lists everything kept, with sources and
  keep-until dates. Correct and delete work per item, per tier, or for everything. Deletes are hard deletes, and
  the audit row keeps the id and reason, never the text. Withdrawing a scope deletes everything written under it.
- **Memory never relaxes a gate (M8):** a remembered prescription still goes through the platform's prescription
  check and a pharmacist review on every order.
- **Predictions use only the customer's own history (M10):** refill timing is the median gap between that
  customer's own purchases. With a single purchase there is no prediction; we never guess a dose.

## 6. Path to 1,000 concurrent conversations (N2)

The workers are already stateless: any instance can serve any turn, and a turn survives losing its instance.

- **Sizing.** 1,000 concurrent conversations is roughly 50–100 turns in flight at once. Most of a turn is
  waiting on the model, so a 2-vCPU async worker holds ~200 open SSE streams. Run 4–6 workers behind a load
  balancer with sticky-free routing.
- **Postgres.** PgBouncer in transaction mode with ~10 connections per worker. Partition `trace_events` by
  day; it is the hot write table. One primary with a replica is ample.
- **Redis.** Per-customer and global rate limits (token bucket), token budgets (N6), and a 60-second cache for
  profile and catalogue reads.
- **Backpressure.** A bounded in-flight-turn semaphore per worker. Beyond it, return 429 with `Retry-After`;
  rules turns are always admitted. Every tool has its own timeout and retries reads and idempotent writes only (N7).
- **Model capacity.** Expect ~30–60 requests per minute and ~2–4M tokens per minute at peak. Use a
  provisioned-throughput or priority tier on the primary model, with automatic fallback to the second model (N8).
- **SLOs to adopt.** First text p95 < 2.5 s for normal turns and < 6 s for photo turns; emergency card
  p99 < 300 ms (no model on that path); turn error rate < 0.5%. N4 latencies are measured per turn
  (`/v1/concierge/metrics/latency`) and shown in the UI.

## 7. Privacy, security and processors (N9, N10, N11)

- **Identity (N9).** The service trusts only `X-Customer-Id` from the gateway plus the internal
  `X-Concierge-Key`. Locally the gateway is the Vite dev proxy, which holds the keys server-side; the browser
  never sees them.
- **Logs (N10).** No prescription content or patient identifiers in plain text. Turn inputs are stored redacted
  (kind and lengths only). Tool arguments for prescription and memory writes appear as `[redacted]` in traces.
  Memory audit rows never contain memory text.
- **Deleting chats.** A customer can delete one exchange or a whole conversation. Messages, cards and trace events (which can hold voice transcripts) are hard-deleted; platform records such as orders are not cancelled, and memories are managed separately.
- **Prescription images (N11).** This build reads the image in memory and does not store it. In production: put
  it in an India-region object store encrypted with a KMS key per environment, link it to the
  `prescription_uploads` row by id, delete it 30 days after the pharmacist's decision (or on the customer's
  request), and log access.
- **Data residency.** Deploy in an India region (for example AWS ap-south-1 Mumbai). The model provider is
  the one processor outside India today; use an India-region deployment of the model when one is available,
  and keep a data processing agreement in place either way.

| Processor | Data it sees | Purpose |
|---|---|---|
| Anthropic (Claude Opus 5.5; Sonnet 5.5 fallback; Haiku 5.5 classifier) | Conversation text, recalled memories, prescription photos for reading | Agent, classifier, vision |
| Sarvam AI (India) | Voice notes; reply text for speech | STT and TTS for Tamil and English |
| Google, via Chrome's Web Speech API (fallback only, when no Sarvam key) | Live microphone audio | In-browser STT |
| SIRU platform (internal) | Orders, prescriptions, profile | Commerce system of record |

## 8. Assumptions and known gaps

The assumptions are listed in the README, each behind a switch where the brief asks for one
(`RX_COVERS_SAME_GENERIC`, `PHARMACY_CHOICE_MODE`). The main ones:
- An approved prescription covers same-generic brands (Amlodac 5 next to Amlong 5).
- A spoken "yes" prepares; only a tap writes an order, payment or booking.
- Every order with prescription items waits for a pharmacist.

Not built in four days, and why:
- **Separate agents with handoffs.** The tool groups are already separated in code, ready for this.
- **A pharmacist workflow for rule changes.** Rules are versioned data, but changing them still means writing a migration.
- **A retention sweeper.**
- **Load tests and dashboards.** §6 covers the design.
- **A code-mixed Tamil–English acceptance set.** Matching is keyword- and alias-based, best effort.
