-- Additive extensions the journeys need. Part 2 columns are kept unchanged.

-- Customer location, so pharmacy distance can be computed (brief gives distances, not coordinates).
ALTER TABLE customers ADD COLUMN lat numeric(9,6), ADD COLUMN lng numeric(9,6);
ALTER TABLE customers ADD CONSTRAINT customers_usual_pharmacy_fk
  FOREIGN KEY (usual_pharmacy_id) REFERENCES pharmacies(id);

-- Search aliases (English + Tamil), e.g. 'sugar tablet' -> Glycomet.
ALTER TABLE products ADD COLUMN aliases text[] NOT NULL DEFAULT '{}';

-- Money and status guards enforced by the platform, not the AI layer.
ALTER TABLE inventory ADD CONSTRAINT inventory_price_nonneg CHECK (price_paise >= 0),
                      ADD CONSTRAINT inventory_stock_nonneg CHECK (stock_qty >= 0);
ALTER TABLE orders ADD CONSTRAINT orders_status_chk
  CHECK (status IN ('cart','awaiting_pharmacist','placed','paid','delivered','rejected','cancelled'));
ALTER TABLE orders ADD CONSTRAINT orders_payment_chk CHECK (payment_method IN ('upi','cod'));
ALTER TABLE orders ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
CREATE UNIQUE INDEX orders_one_cart_per_member
  ON orders (customer_id, for_member_id) WHERE status = 'cart';
ALTER TABLE prescriptions ADD CONSTRAINT prescriptions_status_chk
  CHECK (status IN ('pending','approved','rejected'));
ALTER TABLE prescriptions ADD COLUMN upload_id int;

-- Prescription photo uploads: the AI reading is always a draft until a pharmacist decides.
CREATE TABLE prescription_uploads (
  id           serial PRIMARY KEY,
  customer_id  text NOT NULL REFERENCES customers(id),
  member_id    int  NOT NULL REFERENCES household_members(id),
  lines        jsonb NOT NULL,          -- [{text, product_id, confidence}]
  flags        jsonb NOT NULL DEFAULT '[]',
  status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
  created_at   timestamptz NOT NULL,
  decided_at   timestamptz
);
ALTER TABLE prescriptions ADD CONSTRAINT prescriptions_upload_fk
  FOREIGN KEY (upload_id) REFERENCES prescription_uploads(id);

-- Payments (UPI is mocked; COD is recorded at confirmation).
CREATE TABLE payments (
  id               serial PRIMARY KEY,
  order_id         int  NOT NULL REFERENCES orders(id),
  method           text NOT NULL CHECK (method IN ('upi','cod')),
  amount_paise     int  NOT NULL CHECK (amount_paise >= 0),
  status           text NOT NULL CHECK (status IN ('succeeded','pending_on_delivery','failed')),
  upi_ref          text,
  idempotency_key  text NOT NULL UNIQUE,
  created_at       timestamptz NOT NULL
);

-- Doctor slots and appointments (brief: "a few slots on both days").
CREATE TABLE doctor_slots (
  id         serial PRIMARY KEY,
  doctor_id  int NOT NULL REFERENCES doctors(id),
  starts_at  timestamptz NOT NULL,
  UNIQUE (doctor_id, starts_at)
);
CREATE TABLE appointments (
  id               serial PRIMARY KEY,
  slot_id          int  NOT NULL UNIQUE REFERENCES doctor_slots(id),
  customer_id      text NOT NULL REFERENCES customers(id),
  for_member_id    int  REFERENCES household_members(id),
  status           text NOT NULL DEFAULT 'booked',
  idempotency_key  text NOT NULL UNIQUE,
  created_at       timestamptz NOT NULL
);

-- Pharmacist work queue: chats, order reviews, prescription reviews.
CREATE TABLE pharmacist_requests (
  id           serial PRIMARY KEY,
  customer_id  text NOT NULL REFERENCES customers(id),
  member_id    int  REFERENCES household_members(id),
  kind         text NOT NULL CHECK (kind IN ('chat','order_review','rx_review')),
  ref_id       int,
  summary      text NOT NULL,
  status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
  created_at   timestamptz NOT NULL,
  resolved_at  timestamptz
);
CREATE TABLE pharmacist_messages (
  id          serial PRIMARY KEY,
  request_id  int  NOT NULL REFERENCES pharmacist_requests(id),
  author      text NOT NULL CHECK (author IN ('customer','pharmacist','concierge')),
  text        text NOT NULL,
  created_at  timestamptz NOT NULL
);
