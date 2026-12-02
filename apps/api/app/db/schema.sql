CREATE EXTENSION IF NOT EXISTS vector;

-- tiers is an array so one doc can serve several tiers ('all' = everyone).
CREATE TABLE IF NOT EXISTS chunks (
  id            BIGSERIAL PRIMARY KEY,
  doc_id        TEXT NOT NULL,
  title         TEXT NOT NULL,
  heading_path  TEXT NOT NULL,
  tiers         TEXT[] NOT NULL CHECK (tiers <@ ARRAY['all','free','pro','enterprise']),
  content       TEXT NOT NULL,
  token_count   INT  NOT NULL,
  embedding     vector(384) NOT NULL,
  content_hash  TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_tiers ON chunks USING gin (tiers);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (doc_id);

CREATE TABLE IF NOT EXISTS sessions (
  id          UUID PRIMARY KEY,
  created_at  TIMESTAMPTZ DEFAULT now(),
  last_seen   TIMESTAMPTZ DEFAULT now(),
  ip_hash     TEXT,
  state       JSONB NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS messages (
  id           BIGSERIAL PRIMARY KEY,
  session_id   UUID REFERENCES sessions(id) ON DELETE CASCADE,
  turn_id      UUID,
  role         TEXT CHECK (role IN ('user','assistant','tool','system')),
  content      TEXT,
  modality     TEXT CHECK (modality IN ('chat','voice')) DEFAULT 'chat',
  interrupted  BOOLEAN DEFAULT false,
  tool_calls   JSONB,
  created_at   TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_session ON messages (session_id, id);

CREATE TABLE IF NOT EXISTS turns (
  id            UUID PRIMARY KEY,
  session_id    UUID REFERENCES sessions(id) ON DELETE CASCADE,
  status        TEXT,
  outcome       TEXT,
  model_used    TEXT,
  ttft_ms       INT, total_ms INT,
  input_tokens  INT, output_tokens INT,
  est_cost_usd  NUMERIC(10,6),
  trace         JSONB,
  created_at    TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS actions (
  id               BIGSERIAL PRIMARY KEY,
  idempotency_key  TEXT UNIQUE NOT NULL,
  user_id          TEXT, action TEXT, result JSONB,
  created_at       TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tickets (
  id          TEXT PRIMARY KEY,
  session_id  UUID, reason TEXT, summary TEXT,
  created_at  TIMESTAMPTZ DEFAULT now()
);

CREATE SEQUENCE IF NOT EXISTS ticket_seq START 1042;
