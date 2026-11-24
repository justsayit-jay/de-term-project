CREATE TABLE IF NOT EXISTS informs.researcher (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    orcid_id text NOT NULL UNIQUE CHECK (orcid_id ~ '^[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]$'),
    display_name text NOT NULL
);

CREATE TABLE IF NOT EXISTS informs.author_orcid_match (
    presentation_author_id bigint PRIMARY KEY REFERENCES informs.presentation_author(id) ON DELETE CASCADE,
    status text NOT NULL CHECK (status IN ('verified', 'candidate', 'unresolved', 'lookup_failed')),
    researcher_id bigint REFERENCES informs.researcher(id),
    verification_method text,
    candidate_orcids text[] NOT NULL,
    evidence jsonb NOT NULL,
    checked_at timestamptz NOT NULL,
    CHECK ((status = 'verified') = (researcher_id IS NOT NULL)),
    CHECK ((status = 'verified') = (verification_method IS NOT NULL)),
    CHECK (status NOT IN ('verified', 'candidate') OR cardinality(candidate_orcids) > 0)
);

CREATE TABLE IF NOT EXISTS informs.orcid_snapshot (
    researcher_id bigint REFERENCES informs.researcher(id) ON DELETE CASCADE,
    payload_sha256 text CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    observed_at timestamptz NOT NULL,
    source_url text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (researcher_id, payload_sha256)
);

CREATE TABLE IF NOT EXISTS informs.orcid_affiliation (
    researcher_id bigint REFERENCES informs.researcher(id) ON DELETE CASCADE,
    kind text CHECK (kind IN ('education', 'employment')),
    put_code bigint CHECK (put_code > 0),
    organization text NOT NULL,
    department text,
    role_title text,
    start_date text,
    end_date text,
    ror_id text,
    PRIMARY KEY (researcher_id, kind, put_code)
);

CREATE TABLE IF NOT EXISTS informs.orcid_work (
    researcher_id bigint REFERENCES informs.researcher(id) ON DELETE CASCADE,
    put_code bigint CHECK (put_code > 0),
    title text NOT NULL,
    work_type text,
    publication_year integer,
    doi text,
    PRIMARY KEY (researcher_id, put_code)
);

CREATE TABLE IF NOT EXISTS informs.orcid_sync_run (
    researcher_id bigint REFERENCES informs.researcher(id) ON DELETE CASCADE,
    observed_at timestamptz,
    status text NOT NULL CHECK (status IN ('new', 'changed', 'unchanged', 'failed')),
    payload_sha256 text,
    error text,
    PRIMARY KEY (researcher_id, observed_at),
    FOREIGN KEY (researcher_id, payload_sha256) REFERENCES informs.orcid_snapshot(researcher_id, payload_sha256),
    CHECK ((status = 'failed') = (error IS NOT NULL)),
    CHECK ((status <> 'failed') = (payload_sha256 IS NOT NULL))
);

CREATE OR REPLACE VIEW informs.presentation_author_with_orcid AS
SELECT s.snapshot_id, s.session_code, p.presentation_order, p.title AS presentation_title,
       a.id AS presentation_author_id, a.author_order, a.raw_name, a.raw_affiliation,
       m.status AS match_status, r.id AS researcher_id, r.orcid_id, r.display_name,
       m.verification_method, m.verification_method = 'oauth' AS orcid_oauth_authenticated,
       m.candidate_orcids, m.evidence, m.checked_at
FROM informs.presentation_author a
JOIN informs.presentation p ON p.id = a.presentation_id
JOIN informs.session s ON s.id = p.session_id
LEFT JOIN informs.author_orcid_match m ON m.presentation_author_id = a.id
LEFT JOIN informs.researcher r ON r.id = m.researcher_id;
