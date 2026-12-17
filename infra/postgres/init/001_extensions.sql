-- Runs once, when the postgres volume is first created.
-- Document and chunk tables are created by the indexer in Phase 3.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;
