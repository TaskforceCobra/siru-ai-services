-- Concierge seed: consents and memories from Part 2.
-- Retention policy (M7): health 365 days after last update, preference 180 days,
-- household and profile until withdrawn (expires_at NULL).

INSERT INTO memory_consents (id, customer_id, scope, state, channel, wording_version, decided_at) VALUES
  (1, 'priya',   'health',     'granted',  'settings', 'consent-v1', '2026-09-15 06:00:00+00'),
  (2, 'priya',   'household',  'granted',  'settings', 'consent-v1', '2026-09-15 06:00:00+00'),
  (3, 'priya',   'preference', 'granted',  'settings', 'consent-v1', '2026-09-15 06:00:00+00'),
  (4, 'murugan', 'health',     'granted',  'settings', 'consent-v1', '2026-08-01 06:00:00+00'),
  (5, 'murugan', 'household',  'granted',  'settings', 'consent-v1', '2026-08-01 06:00:00+00'),
  (6, 'murugan', 'preference', 'granted',  'settings', 'consent-v1', '2026-08-01 06:00:00+00'),
  (7, 'arjun',   'health',     'declined', 'settings', 'consent-v1', '2026-11-20 06:00:00+00'),
  (8, 'arjun',   'preference', 'granted',  'settings', 'consent-v1', '2026-11-20 06:00:00+00');
SELECT setval('memory_consents_id_seq', 8);

INSERT INTO memories (id, customer_id, member_id, tier, text, relation, source, consent_id, created_at, updated_at, expires_at) VALUES
  (1, 'murugan', NULL, 'health', 'Has type 2 diabetes', '{"has_condition":"type 2 diabetes"}',
      'told SIRU in chat, 12 Aug', 4, '2026-08-12 06:00:00+00', '2026-08-12 06:00:00+00', '2027-08-12 06:00:00+00'),
  (2, 'priya', 2, 'health', 'Allergic to amoxicillin', '{"allergic_to":"amoxicillin"}',
      'told SIRU in chat, 3 Oct', 1, '2026-10-03 06:00:00+00', '2026-10-03 06:00:00+00', '2027-10-03 06:00:00+00'),
  (3, 'priya', 2, 'household', 'Priya looks after her mother Saroja''s BP medicine', '{"cares_for":"Saroja"}',
      'told SIRU in chat, 3 Oct', 2, '2026-10-03 06:00:00+00', '2026-10-03 06:00:00+00', NULL);
SELECT setval('memories_id_seq', 3);

INSERT INTO memory_audit (customer_id, memory_id, op, actor, reason, created_at) VALUES
  ('murugan', 1, 'write', 'agent', 'seed: customer told SIRU in chat', '2026-08-12 06:00:00+00'),
  ('priya',   2, 'write', 'agent', 'seed: customer told SIRU in chat', '2026-10-03 06:00:00+00'),
  ('priya',   3, 'write', 'agent', 'seed: customer told SIRU in chat', '2026-10-03 06:00:00+00');
