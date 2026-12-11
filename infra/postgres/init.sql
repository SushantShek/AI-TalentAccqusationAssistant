-- Runs once on first container start (docker-entrypoint-initdb.d).
-- The pgvector/pgvector image ships the extension; this makes it available in the `interview` DB.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
