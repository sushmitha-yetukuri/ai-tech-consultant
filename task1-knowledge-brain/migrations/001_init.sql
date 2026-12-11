-- Task 1 schema. {{EMBEDDING_DIM}} is filled in by app/db.py from EMBEDDING_DIM.
CREATE EXTENSION IF NOT EXISTS vector;

-- Ingestion manifest: one row per help-center URL.
CREATE TABLE pages (
    url           TEXT PRIMARY KEY,
    lastmod       TIMESTAMPTZ,
    content_hash  TEXT,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'in_progress', 'done', 'failed', 'removed')),
    attempts      INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error    TEXT,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX pages_status_idx ON pages (status);
CREATE INDEX pages_active_idx ON pages (active);

-- Searchable pieces: article text sections and screenshot descriptions.
CREATE TABLE chunks (
    id         BIGSERIAL PRIMARY KEY,
    page_url   TEXT NOT NULL REFERENCES pages (url) ON DELETE CASCADE,
    heading    TEXT,
    text       TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'text' CHECK (kind IN ('text', 'image')),
    image_url  TEXT,
    embedding  vector({{EMBEDDING_DIM}}),
    tsv        tsvector GENERATED ALWAYS AS (
                   to_tsvector('english', coalesce(heading, '') || ' ' || text)
               ) STORED,
    active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (kind <> 'image' OR image_url IS NOT NULL)
);
CREATE INDEX chunks_page_idx   ON chunks (page_url);
CREATE INDEX chunks_active_idx ON chunks (active);
CREATE INDEX chunks_tsv_idx    ON chunks USING gin (tsv);
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);

-- Questions the Brain could not answer; a human expert resolves them.
CREATE TABLE escalations (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    question      TEXT NOT NULL,
    evidence      JSONB NOT NULL DEFAULT '[]'::jsonb,
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'rejected')),
    expert_answer TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at   TIMESTAMPTZ
);
CREATE INDEX escalations_status_idx ON escalations (status);

-- Versioned expert answers; only approved, unexpired rows are retrievable.
CREATE TABLE expert_knowledge (
    id            BIGSERIAL PRIMARY KEY,
    escalation_id UUID NOT NULL REFERENCES escalations (id) ON DELETE CASCADE,
    answer        TEXT NOT NULL,
    version       INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    approved      BOOLEAN NOT NULL DEFAULT FALSE,
    expires_at    TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (escalation_id, version)
);

-- Cost and speed log for every LLM call.
CREATE TABLE llm_calls (
    id         BIGSERIAL PRIMARY KEY,
    task       TEXT NOT NULL,
    model      TEXT NOT NULL,
    tokens_in  INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost       NUMERIC(12, 6) NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX llm_calls_task_idx ON llm_calls (task, created_at);
