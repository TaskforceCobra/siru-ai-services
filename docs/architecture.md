# Architecture

GitHub renders the diagrams below. For the reasoning behind each choice, see [design_note.md](design_note.md).

## 1. Components and boundaries

```mermaid
flowchart LR
  subgraph Browser
    UI["Chat UI (React)<br/>phone chat · trace panel<br/>Day 1 / Day 10 · pharmacist view"]
  end
  subgraph Gateway["Local gateway (Vite dev proxy)"]
    GW["adds X-Concierge-Key / X-Internal-Key<br/>sets X-Customer-Id"]
  end
  subgraph AI["siru-ai-service (stateless workers)"]
    R["Pre-router<br/>rules first"]
    A["Agent<br/>care · commerce · booking · memory tools"]
    G["Guardrails C1-C10<br/>per sentence"]
    M["Memory<br/>consent · source · audit"]
    T["Threads · checkpoints · traces"]
  end
  subgraph Platform["mock SIRU API (separate package)"]
    P["catalogue · ranking · cart · bill<br/>orders · payments · Rx gate<br/>doctors · pharmacist queue"]
  end
  subgraph PG["PostgreSQL"]
    CS[("schema concierge<br/>role siru_concierge")]
    PS[("schema platform<br/>role siru_platform")]
  end
  LLM["Claude<br/>agent · classifier · vision"]
  SP["Sarvam<br/>Tamil/English STT + TTS"]

  UI -- "SSE turn stream" --> GW --> AI
  UI -- "pharmacist actions" --> GW --> P
  AI -- "HTTP + internal key" --> P
  AI --> CS
  P --> PS
  AI --> LLM
  AI --> SP
  CS -. "no grant: concierge cannot read platform tables" .- PS
```

**Ownership.**
- **The concierge** owns conversation, memory, routing and safety.
- **The platform** owns products, prices, stock, orders, payments, prescriptions and doctors.
- **The database enforces the split.** The concierge's role has no grant on `platform`, so every price the
  customer sees arrives over HTTP from the platform.

## 2. One turn

```mermaid
sequenceDiagram
  autonumber
  participant U as Customer (UI)
  participant S as siru-ai-service
  participant P as mock SIRU API
  participant L as Claude
  U->>S: POST /v1/concierge/turn (text · voice · tap · photo · open), turn_id
  S->>S: voice? speech-to-text first (Sarvam / browser fallback)
  S->>S: pre-router: guardrail_rules input rules (C1 emergency, C2 red flag, C4 dose),<br/>memory controls, taps, session open
  alt decided by rules (no model)
    S->>P: tool calls (e.g. place_order with tap key, predict + prepare refill)
    S-->>U: text + cards (guarded), trace, turn_end cost ₹0
  else needs understanding
    S->>P: profile (record, read live)
    S->>S: recall memories (consented, sourced), thread window, turn context
    loop up to 8 steps
      S->>L: stream (cached system + tools, history, turn context)
      L-->>S: text deltas / tool_use
      S->>S: guard each sentence (C3 C4 C7 C8), then stream it
      S->>P: run tools (no tap-only tools are offered to the model)
      S->>S: checkpoint (append message), heartbeat
    end
    S->>S: closing checks (C10 allergy flag shown)
    S-->>U: text, tool_status, card, done (+ trace events, turn_end with cost_inr)
  end
```

## 3. Ordering on taps (no order without a tap)

```mermaid
stateDiagram-v2
  [*] --> cart: add_to_cart (prepare; model or refill flow)
  cart --> cart: present_bill (bill card with Confirm, key = card id)
  cart --> awaiting_pharmacist: TAP Confirm, Rx items (pharmacist queue)
  cart --> placed: TAP Confirm, no Rx items
  awaiting_pharmacist --> placed: pharmacist approves
  awaiting_pharmacist --> rejected: pharmacist rejects (stock restored)
  placed --> paid: TAP Pay with UPI (mocked)
  placed --> placed: TAP Cash on delivery (payment pending on delivery)
  paid --> delivered
  placed --> delivered
```

Every arrow labelled TAP needs an explicit button press in that turn, on a card this thread issued (C5).
Repeating a tap reuses the same idempotency key, so it returns the same order (O4).

## 4. Data model (main tables)

| Schema | Table | Purpose |
|---|---|---|
| platform | customers, household_members, pharmacies, products, inventory, prescriptions, orders, doctors | Part 2 tables, unchanged |
| platform | prescription_uploads, payments, doctor_slots, appointments, pharmacist_requests, pharmacist_messages | Additive, for the journeys |
| concierge | memory_consents, memories, memory_audit, guardrail_rules | Part 2 tables (rules get a `kind` column for input/output rows) |
| concierge | threads, thread_messages | Server-held conversation; append-only transcript in model format |
| concierge | turns | One row per turn: status, heartbeat, step, tokens, `cost_inr`, latency |
| concierge | trace_events, cards | Per-turn trace; cards and buttons a tap must match |

## 5. Where each safety check is enforced

| Check | Rule | Enforced in |
|---|---|---|
| C1 | Emergency words → 108, no model | Pre-router (input rules, en + ta) → `emergency_info` |
| C2 | Red flag → no OTC, suggest a doctor | Pre-router flag → prompt + tool executor blocks OTC tools |
| C3 | Rx without a valid prescription → card, no price | Mock API hides offers and returns 403 on cart/order; guard blocks price text |
| C4 | No dosing from the model | Pre-router → pharmacist; output guard rewrites dosing sentences |
| C5 | No write without a tap | Tap-only tools never offered to the model; `run_tool` refuses without a matching tap; tap must name an issued card |
| C6 | Refills prepare, never place | Refill flow uses add_to_cart + present_bill only |
| C7 | Numbers only from the API | Output guard: every ₹ / stock figure must match the platform data seen this turn |
| C8 | Recalled facts name their source | Memories carry sources; guard appends the source if a sentence uses a memory without one |
| C9 | No health memory without consent | `memory.write` checks the latest consent; denied writes are audited |
| C10 | Remembered allergy flagged | `allergy_conflicts` on search, generics and prescription drafts; guard ensures the flag is shown |
