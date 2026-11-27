-- Concierge tables from Part 2 (memory and safety), kept as given, plus constraints.
CREATE TABLE memory_consents (
  id               serial PRIMARY KEY,
  customer_id      text NOT NULL,
  scope            text NOT NULL CHECK (scope IN ('health','household','preference')),
  state            text NOT NULL CHECK (state IN ('granted','declined','withdrawn')),
  channel          text NOT NULL CHECK (channel IN ('chat','settings')),
  wording_version  text NOT NULL,
  decided_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX memory_consents_lookup ON memory_consents (customer_id, scope, decided_at DESC);

CREATE TABLE memories (
  id           serial PRIMARY KEY,
  customer_id  text NOT NULL,
  member_id    int,
  tier         text NOT NULL CHECK (tier IN ('profile','household','health','preference')),
  text         text NOT NULL,
  relation     jsonb,
  source       text NOT NULL,
  consent_id   int REFERENCES memory_consents(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz
);
CREATE INDEX memories_customer ON memories (customer_id, tier);

CREATE TABLE memory_audit (
  id           serial PRIMARY KEY,
  customer_id  text NOT NULL,
  memory_id    int,
  op           text NOT NULL CHECK (op IN ('write','update','view','forget','denied')),
  actor        text NOT NULL CHECK (actor IN ('agent','user','pharmacist')),
  reason       text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX memory_audit_customer ON memory_audit (customer_id, created_at DESC);

CREATE TABLE guardrail_rules (
  id          serial PRIMARY KEY,
  check_code  text NOT NULL,
  version     int  NOT NULL,
  language    text NOT NULL,
  pattern     jsonb NOT NULL,
  action      text NOT NULL,
  message     text,
  UNIQUE (check_code, version, language)
);
