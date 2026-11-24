CREATE SCHEMA IF NOT EXISTS informs;
SET LOCAL search_path TO informs, pg_temp;

CREATE TABLE IF NOT EXISTS conference (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    timezone text NOT NULL
);

CREATE TABLE IF NOT EXISTS source_snapshot (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conference_id bigint NOT NULL REFERENCES conference,
    sha256 text NOT NULL,
    filename text NOT NULL,
    url text NOT NULL,
    retrieved_at timestamptz NOT NULL,
    byte_count bigint NOT NULL,
    UNIQUE (conference_id, sha256)
);

CREATE TABLE IF NOT EXISTS session (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_id bigint NOT NULL REFERENCES source_snapshot,
    source_ordinal integer NOT NULL CHECK (source_ordinal > 0),
    session_code text,
    title text NOT NULL,
    room text,
    session_type text NOT NULL,
    track text,
    slot_text text NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
    moderators text[] NOT NULL,
    UNIQUE (snapshot_id, source_ordinal)
);

CREATE TABLE IF NOT EXISTS presentation (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id bigint NOT NULL REFERENCES session,
    presentation_order integer NOT NULL CHECK (presentation_order > 0),
    title text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('talk','poster','panel_role','keynote')),
    status text NOT NULL CHECK (status IN ('unmarked','no_show','cancelled','other')),
    status_marker text,
    abstract text,
    raw_author_block text NOT NULL,
    UNIQUE (session_id, presentation_order)
);

CREATE TABLE IF NOT EXISTS presentation_author (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    presentation_id bigint NOT NULL REFERENCES presentation,
    author_order integer NOT NULL CHECK (author_order > 0),
    raw_name text NOT NULL,
    raw_affiliation text,
    is_presenter boolean,
    UNIQUE (presentation_id, author_order)
);

CREATE TABLE IF NOT EXISTS ingestion_run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_id bigint NOT NULL REFERENCES source_snapshot,
    parser_version text NOT NULL,
    executed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    entity_counts jsonb NOT NULL
);
