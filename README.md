# siru-ai-service — SIRU Concierge

A personal AI between each SIRU customer and the SIRU platform. It owns conversation, memory,
routing and safety; it reaches products, prices, stock, orders, payments and prescriptions only
through the (mock) SIRU API. *You approve. SIRU never decides.*

> Work in progress — this README grows into the full runbook before submission.

## Quick start

```bash
cp .env.example .env        # then add ANTHROPIC_API_KEY and SARVAM_API_KEY
docker compose up -d --build
```

One command starts Postgres, runs migrations, loads the seed, and starts the mock SIRU API (`:8081`)
and siru-ai-service (`:8080`).

| Task | Command |
|---|---|
| Reset to a clean seed (re-run any scene) | `docker compose run --rm migrate python migrate.py reset` |
| Tool validation report → `docs/tool_validation_report.md` | `docker compose exec ai-service python -m siru_ai.validate_tools` |
| Mock API smoke test | `docker compose exec -T mock-siru-api python - < mock_siru_api/smoke.py` |

## Layout

| Path | What |
|---|---|
| `db/` | Forward-only migration runner, migrations per schema, seed data |
| `mock_siru_api/` | Separate package: mock SIRU platform API over the Part 2 tables |
| `ai_service/` | siru-ai-service: tools, memory, (next) router, agent, guardrails, SSE turn endpoint |
| `docs/` | Tool validation report, design note |

## Boundaries enforced in the database

- Two schemas, two roles. `siru_concierge` (the AI service) has **no access** to the `platform` schema,
  so the concierge can only read commerce data through the mock API.
- Money is integer paise; timestamps are UTC; "today" is simulated (`SIRU_TODAY`, or the
  `X-Siru-Today` header per request) so Day 1 (24 Nov 2026) and Day 10 (3 Dec 2026) can both be shown.

## Assumptions (pending confirmation from SIRU)

| # | Assumption | Switch |
|---|---|---|
| 1 | An approved prescription covers same-generic brands for that member (Amlodac 5 next to Amlong 5) | `RX_COVERS_SAME_GENERIC=true` |
| 2 | A spoken "yes" prepares; only a tap writes an order, payment or booking | — |
| 3 | Every order with a prescription item waits for a pharmacist, even with a valid prescription | — |
| 4 | Customer coordinates added so the brief's distances hold; Arjun ~1.5 km from Avadi Care | seed |
| 5 | `doctor_slots` table: 3 slots per doctor on Day 1 and Day 10 | seed |
| 6 | Arjun's preference memory is written in his Day 1 conversation | — |
| 7 | Refill timing = median gap between the customer's own past purchases (no dose guessing) | — |
| — | Pharmacy choice defaults to "user chooses" (F13) | `PHARMACY_CHOICE_MODE` |
