-- Part 2 seed data. Day 1 = 2026-11-24, Day 10 = 2026-12-03. All money in paise, all timestamps UTC.

-- Pharmacies. Coordinates chosen so the brief's distances hold:
--   Avadi Care 1.2 km from Priya, Sri Balaji 0.8 km from Murugan, Kumaran 2-3 km from everyone.
INSERT INTO pharmacies (id, name, lat, lng, delivery_charge_paise) VALUES
  (1, 'Avadi Care',          13.115000, 80.098000, 2000),
  (2, 'Sri Balaji Medicals', 13.115000, 80.118000, 2000),
  (3, 'Kumaran Pharmacy',    13.127000, 80.108000, 3000);
SELECT setval('pharmacies_id_seq', 3);

INSERT INTO customers (id, name, language, usual_pharmacy_id, lat, lng) VALUES
  ('priya',   'Priya Raman', 'en', 1,    13.104000, 80.097000),   -- 1.23 km Avadi Care, 2.58 Sri Balaji, 2.82 Kumaran
  ('murugan', 'Murugan K',   'ta', 2,    13.108000, 80.115500),   -- 2.05 Avadi Care, 0.82 Sri Balaji, 2.26 Kumaran
  ('arjun',   'Arjun V',     'en', NULL, 13.102000, 80.103500);   -- 1.56 Avadi Care, 2.13 Sri Balaji, 2.82 Kumaran

INSERT INTO household_members (id, customer_id, name, relation) VALUES
  (1, 'priya',   'Priya',   'self'),
  (2, 'priya',   'Saroja',  'mother'),
  (3, 'murugan', 'Murugan', 'self'),
  (4, 'arjun',   'Arjun',   'self');
SELECT setval('household_members_id_seq', 4);

INSERT INTO products (id, name, generic_name, prescription_required, pack, aliases) VALUES
  (1,  'Dolo 650',              'paracetamol 650 mg',      false, '15 tablets', '{dolo,paracetamol,டோலோ}'),
  (2,  'Calpol 650',            'paracetamol 650 mg',      false, '15 tablets', '{calpol,paracetamol}'),
  (3,  'Electral ORS',          'oral rehydration salts',  false, '1 sachet (21.8 g)', '{ors,electral,ஓ.ஆர்.எஸ்}'),
  (4,  'Strepsils',             'amylmetacresol lozenge',  false, '8 lozenges', '{strepsils,lozenge,throat lozenge}'),
  (5,  'Cofsils',               'amylmetacresol lozenge',  false, '10 lozenges', '{cofsils,lozenge,throat lozenge}'),
  (6,  'Amlong 5',              'amlodipine 5 mg',         true,  '15 tablets', '{amlong,amlodipine,bp tablet,bp medicine}'),
  (7,  'Amlodac 5',             'amlodipine 5 mg',         true,  '15 tablets', '{amlodac,amlodipine}'),
  (8,  'Glycomet 500',          'metformin 500 mg',        true,  '20 tablets', '{glycomet,metformin,sugar tablet,sugar tablets,சுகர் மாத்திரை,சர்க்கரை மாத்திரை}'),
  (9,  'Mox 500',               'amoxicillin 500 mg',      true,  '10 capsules', '{mox,amoxicillin,antibiotic}'),
  (10, 'Accu-Chek strips (50)', 'glucose test strips',     false, '50 strips', '{accu-chek,accuchek,strips,glucose strips,sugar strips,test strips,சுகர் ஸ்ட்ரிப்}');
SELECT setval('products_id_seq', 10);

-- price_paise / stock_qty exactly as the data pack table ('—' = not stocked, so no row)
INSERT INTO inventory (pharmacy_id, product_id, price_paise, stock_qty) VALUES
  (1, 1, 3000, 40), (2, 1, 3000, 0),  (3, 1, 2900, 25),
  (1, 2, 2800, 15), (2, 2, 2800, 20),
  (1, 3, 2100, 50), (2, 3, 2100, 30), (3, 3, 2000, 10),
  (1, 4, 4200, 12),                   (3, 4, 4000, 8),
  (1, 5, 3500, 20), (2, 5, 3500, 5),
  (1, 6, 4800, 30), (2, 6, 4800, 10),
  (1, 7, 3200, 25),                   (3, 7, 3100, 40),
                    (2, 8, 2500, 60), (3, 8, 2600, 20),
  (1, 9, 9000, 10), (2, 9, 9000, 6),
                    (2, 10, 95000, 8), (3, 10, 98000, 3);

INSERT INTO prescriptions (id, member_id, product_id, status, valid_until) VALUES
  (1, 2, 6, 'approved', '2026-12-12'),   -- Saroja: Amlong 5
  (2, 3, 8, 'approved', '2027-02-28');   -- Murugan: Glycomet 500
SELECT setval('prescriptions_id_seq', 2);

-- Past orders (all delivered). total = items + delivery charge.
INSERT INTO orders (id, customer_id, for_member_id, pharmacy_id, items, total_paise, status, payment_method, idempotency_key, created_at, updated_at) VALUES
  (1, 'priya',   2, 1, '[{"product_id":6,"qty":2,"price_paise":4800}]',  11600, 'delivered', 'upi', 'seed-order-1', '2026-10-04 05:00:00+00', '2026-10-04 05:00:00+00'),
  (2, 'priya',   2, 1, '[{"product_id":6,"qty":2,"price_paise":4800}]',  11600, 'delivered', 'upi', 'seed-order-2', '2026-11-03 05:00:00+00', '2026-11-03 05:00:00+00'),
  (3, 'murugan', 3, 2, '[{"product_id":10,"qty":1,"price_paise":95000}]', 97000, 'delivered', 'cod', 'seed-order-3', '2026-05-12 05:00:00+00', '2026-05-12 05:00:00+00'),
  (4, 'murugan', 3, 2, '[{"product_id":10,"qty":1,"price_paise":95000}]', 97000, 'delivered', 'cod', 'seed-order-4', '2026-08-20 05:00:00+00', '2026-08-20 05:00:00+00'),
  (5, 'murugan', 3, 2, '[{"product_id":8,"qty":3,"price_paise":2500}]',    9500, 'delivered', 'cod', 'seed-order-5', '2026-09-01 05:00:00+00', '2026-09-01 05:00:00+00');
SELECT setval('orders_id_seq', 5);

INSERT INTO doctors (id, name, speciality, fee_paise) VALUES
  (1, 'Dr. Meena', 'general',     30000),
  (2, 'Dr. Ravi',  'diabetology', 50000);
SELECT setval('doctors_id_seq', 2);

-- Three slots per doctor on Day 1 and Day 10: 10:00, 12:00, 17:00 IST (= 04:30, 06:30, 11:30 UTC)
INSERT INTO doctor_slots (doctor_id, starts_at)
SELECT d.id, (day + t) AT TIME ZONE 'UTC'
FROM doctors d,
     (VALUES (timestamp '2026-11-24'), (timestamp '2026-12-03')) AS days(day),
     (VALUES (interval '4 hours 30 minutes'), (interval '6 hours 30 minutes'), (interval '11 hours 30 minutes')) AS times(t)
ORDER BY d.id, day, t;
