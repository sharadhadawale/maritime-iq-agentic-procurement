-- The search index of one client. Everything here is a copy that can be rebuilt from
-- that client's accepted documents. Runs once per client database. Safe to run again.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS indexed_document (
    document_id    text PRIMARY KEY,
    client_id      text NOT NULL,
    supplier_id    text NOT NULL,
    source_version int  NOT NULL,
    -- Everything that can change the chunks: text, chunk settings and embedding model.
    index_key      text NOT NULL,
    chunk_count    int  NOT NULL,
    indexed_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chunk (
    document_id    text NOT NULL REFERENCES indexed_document ON DELETE CASCADE,
    ordinal        int  NOT NULL,
    client_id      text NOT NULL,
    supplier_id    text NOT NULL,
    source_version int  NOT NULL,
    kind           text NOT NULL,
    rfq_id         text,
    page           int  NOT NULL,
    section        text NOT NULL,
    context        text NOT NULL,  -- supplier, kind, product and section, so that search finds them
    content        text NOT NULL,
    tokens         int  NOT NULL,
    content_hash   text NOT NULL,  -- of the embedded text: the same text is embedded once
    embedding      vector(384) NOT NULL,
    search         tsvector GENERATED ALWAYS AS
        (to_tsvector('english', context || ' ' || content)) STORED,
    PRIMARY KEY (document_id, ordinal)
);
-- No approximate vector index: each search is first narrowed to the documents that the
-- caller may read, and an exact scan of those is both complete and fast at this size.
CREATE INDEX IF NOT EXISTS chunk_search ON chunk USING gin (search);
CREATE INDEX IF NOT EXISTS chunk_hash ON chunk (content_hash);

-- Model answers, stored under a hash of everything the model was given.
CREATE TABLE IF NOT EXISTS answer_cache (
    cache_key    text PRIMARY KEY,
    document_ids text[] NOT NULL,
    answer       jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS answer_documents ON answer_cache USING gin (document_ids);
