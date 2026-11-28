-- Server-held conversation state (F3), per-turn checkpoints (N7), traces and cost (N5, N12).

CREATE TABLE threads (
  id           text PRIMARY KEY,
  customer_id  text NOT NULL,
  language     text NOT NULL DEFAULT 'en',
  summary      text,                       -- rolling summary of turns trimmed from the window (N5)
  window_start int  NOT NULL DEFAULT 0,    -- first message seq still sent to the model
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX threads_customer ON threads (customer_id, updated_at DESC);

-- Append-only transcript in model format. Assistant content is stored exactly as returned.
CREATE TABLE thread_messages (
  id          bigserial PRIMARY KEY,
  thread_id   text NOT NULL REFERENCES threads(id),
  seq         int  NOT NULL,
  turn_id     text NOT NULL,
  role        text NOT NULL CHECK (role IN ('user','assistant','system')),
  content     jsonb NOT NULL,
  visible     jsonb,                       -- what the UI showed (text + cards) for replaying the chat
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (thread_id, seq)
);

-- One row per turn. status 'running' + stale heartbeat = crashed mid-turn, resumable from its messages.
CREATE TABLE turns (
  id              text PRIMARY KEY,
  thread_id       text NOT NULL REFERENCES threads(id),
  customer_id     text NOT NULL,
  kind            text NOT NULL,           -- text | voice | photo | tap | open
  input           jsonb NOT NULL,          -- redacted: no prescription content, no audio, no image bytes
  route           text,
  status          text NOT NULL DEFAULT 'running' CHECK (status IN ('running','done','failed')),
  step            int  NOT NULL DEFAULT 0,
  sim_date        date NOT NULL,
  heartbeat_at    timestamptz NOT NULL DEFAULT now(),
  started_at      timestamptz NOT NULL DEFAULT now(),
  first_text_ms   int,
  total_ms        int,
  input_tokens    int NOT NULL DEFAULT 0,
  output_tokens   int NOT NULL DEFAULT 0,
  cache_read_tokens  int NOT NULL DEFAULT 0,
  cache_write_tokens int NOT NULL DEFAULT 0,
  cost_inr        numeric(12,4) NOT NULL DEFAULT 0,
  model_calls     int NOT NULL DEFAULT 0,
  finished_at     timestamptz
);
CREATE INDEX turns_thread ON turns (thread_id, started_at);
CREATE INDEX turns_running ON turns (status) WHERE status = 'running';

CREATE TABLE trace_events (
  id        bigserial PRIMARY KEY,
  turn_id   text NOT NULL REFERENCES turns(id),
  seq       int  NOT NULL,
  type      text NOT NULL,
  data      jsonb NOT NULL,
  at_ms     int  NOT NULL,                 -- ms since turn start
  UNIQUE (turn_id, seq)
);

-- Cards shown to the customer; taps are checked against these (C5: a tap must name a card we issued).
CREATE TABLE cards (
  card_id     text PRIMARY KEY,
  thread_id   text NOT NULL REFERENCES threads(id),
  turn_id     text NOT NULL,
  type        text NOT NULL,
  data        jsonb NOT NULL,
  status      text NOT NULL DEFAULT 'shown',   -- shown | tapped | superseded
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX cards_thread ON cards (thread_id, created_at DESC);
