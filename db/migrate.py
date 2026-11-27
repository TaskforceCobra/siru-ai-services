"""Tiny forward-only migration runner.

Usage:  python migrate.py up      apply pending migrations, then seed once
        python migrate.py reset   drop both schemas and rebuild from scratch (clean seed)

Two schemas, two roles:
  platform  (owner siru_platform)  - SIRU's commerce tables, only the mock SIRU API connects as this role
  concierge (owner siru_concierge) - siru-ai-service's own tables; this role has NO access to platform
"""
import os
import pathlib
import sys
import time

import psycopg
from psycopg import sql

ROOT = pathlib.Path(__file__).parent
SCHEMAS = {"platform": "siru_platform", "concierge": "siru_concierge"}


def connect():
    dsn = (
        f"host={os.environ.get('DB_HOST', 'localhost')} port={os.environ.get('DB_PORT', '5432')} "
        f"dbname={os.environ['POSTGRES_DB']} user={os.environ['POSTGRES_USER']} "
        f"password={os.environ['POSTGRES_PASSWORD']}"
    )
    for _ in range(30):
        try:
            return psycopg.connect(dsn, autocommit=True)
        except psycopg.OperationalError:
            time.sleep(1)
    raise SystemExit("database not reachable")


def ensure_roles(cur):
    pw = {
        "siru_platform": os.environ["PLATFORM_DB_PASSWORD"],
        "siru_concierge": os.environ["CONCIERGE_DB_PASSWORD"],
    }
    for role, password in pw.items():
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        if cur.fetchone():
            verb = "ALTER"
        else:
            verb = "CREATE"
        # utility statements cannot take bind parameters, so quote the literal client-side
        cur.execute(sql.SQL(verb + " ROLE {} WITH LOGIN PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(password)))
    for schema, owner in SCHEMAS.items():
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema} AUTHORIZATION {owner}")
        cur.execute(f"ALTER ROLE {owner} SET search_path = {schema}")
    cur.execute("REVOKE ALL ON SCHEMA platform FROM siru_concierge")
    cur.execute(
        "CREATE TABLE IF NOT EXISTS public.schema_migrations ("
        " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )


def apply_dir(cur, schema, folder, prefix):
    owner = SCHEMAS[schema]
    for path in sorted(folder.glob("*.sql")):
        name = f"{prefix}/{path.name}"
        cur.execute("SELECT 1 FROM public.schema_migrations WHERE name = %s", (name,))
        if cur.fetchone():
            continue
        print(f"  applying {name}")
        cur.execute("BEGIN")
        cur.execute(f"SET LOCAL ROLE {owner}")
        cur.execute(f"SET LOCAL search_path = {schema}")
        cur.execute(path.read_text(encoding="utf-8"))
        cur.execute("RESET ROLE")
        cur.execute("INSERT INTO public.schema_migrations(name) VALUES (%s)", (name,))
        cur.execute("COMMIT")


def up(cur):
    ensure_roles(cur)
    for schema in SCHEMAS:
        apply_dir(cur, schema, ROOT / "migrations" / schema, f"migrations/{schema}")
    for schema in SCHEMAS:
        seed = ROOT / "seed" / f"{schema}.sql"
        if seed.exists():
            apply_dir_file(cur, schema, seed, f"seed/{schema}")
    print("database is up to date")


def apply_dir_file(cur, schema, path, name):
    cur.execute("SELECT 1 FROM public.schema_migrations WHERE name = %s", (name,))
    if cur.fetchone():
        return
    print(f"  seeding {name}")
    cur.execute("BEGIN")
    cur.execute(f"SET LOCAL ROLE {SCHEMAS[schema]}")
    cur.execute(f"SET LOCAL search_path = {schema}")
    cur.execute(path.read_text(encoding="utf-8"))
    cur.execute("RESET ROLE")
    cur.execute("INSERT INTO public.schema_migrations(name) VALUES (%s)", (name,))
    cur.execute("COMMIT")


def reset(cur):
    print("resetting: dropping schemas platform, concierge")
    for schema in SCHEMAS:
        cur.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    cur.execute("DROP TABLE IF EXISTS public.schema_migrations")
    up(cur)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "up"
    with connect() as conn, conn.cursor() as cur:
        {"up": up, "reset": reset}[cmd](cur)
