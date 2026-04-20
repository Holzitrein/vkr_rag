-- Runs once at postgres container init (via /docker-entrypoint-initdb.d/).
-- Schemas + roles + extensions only. Full DDL lives in Alembic migrations.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Schema for the inventory demo-service (stage 3). Kept here so the migrator
-- doesn't need CREATEDB privileges later.
CREATE SCHEMA IF NOT EXISTS demo_inventory;

-- Roles are created by Alembic migration 0002 after tables exist (so we can
-- GRANT on them in the same transaction).
