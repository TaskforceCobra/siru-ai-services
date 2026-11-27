-- Part 2 platform tables, exactly as given in the data pack.
CREATE TABLE customers (
  id                text PRIMARY KEY,
  name              text NOT NULL,
  language          text NOT NULL DEFAULT 'en',
  usual_pharmacy_id int
);

CREATE TABLE household_members (
  id           serial PRIMARY KEY,
  customer_id  text NOT NULL REFERENCES customers(id),
  name         text NOT NULL,
  relation     text NOT NULL
);

CREATE TABLE pharmacies (
  id                    serial PRIMARY KEY,
  name                  text NOT NULL,
  lat                   numeric(9,6) NOT NULL,
  lng                   numeric(9,6) NOT NULL,
  delivery_charge_paise int NOT NULL
);

CREATE TABLE products (
  id                    serial PRIMARY KEY,
  name                  text NOT NULL,
  generic_name          text NOT NULL,
  prescription_required boolean NOT NULL DEFAULT false,
  pack                  text
);

CREATE TABLE inventory (
  pharmacy_id  int NOT NULL REFERENCES pharmacies(id),
  product_id   int NOT NULL REFERENCES products(id),
  price_paise  int NOT NULL,
  stock_qty    int NOT NULL,
  PRIMARY KEY (pharmacy_id, product_id)
);

CREATE TABLE prescriptions (
  id           serial PRIMARY KEY,
  member_id    int  NOT NULL REFERENCES household_members(id),
  product_id   int  NOT NULL REFERENCES products(id),
  status       text NOT NULL,
  valid_until  date NOT NULL
);

CREATE TABLE orders (
  id               serial PRIMARY KEY,
  customer_id      text NOT NULL REFERENCES customers(id),
  for_member_id    int  REFERENCES household_members(id),
  pharmacy_id      int  NOT NULL REFERENCES pharmacies(id),
  items            jsonb NOT NULL,
  total_paise      int  NOT NULL,
  status           text NOT NULL,
  payment_method   text,
  idempotency_key  text UNIQUE,
  created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE doctors (
  id          serial PRIMARY KEY,
  name        text NOT NULL,
  speciality  text NOT NULL,
  fee_paise   int  NOT NULL
);
