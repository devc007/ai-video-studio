"""Creates the application role and applies new SQL files. It runs as the database owner."""
from pathlib import Path

import psycopg
from psycopg import sql

from . import config, log

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def main() -> None:
    log.setup("migrate")
    password = config.required("APP_DB_PASSWORD")
    with psycopg.connect(config.required("OWNER_DATABASE_URL")) as conn:
        # The lock stops two migrations from running at the same time.
        conn.execute("SELECT pg_advisory_xact_lock(4242)")
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'studio_app'").fetchone():
            conn.execute("CREATE ROLE studio_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS")
        conn.execute(sql.SQL("ALTER ROLE studio_app PASSWORD {}").format(sql.Literal(password)))
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                 name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"""
        )
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
                log.event("migration_applied", name=path.name)
    log.event("migrations_complete")


if __name__ == "__main__":
    main()
