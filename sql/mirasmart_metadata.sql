CREATE TABLE IF NOT EXISTS informs.mirasmart_session (
    session_id bigint PRIMARY KEY REFERENCES informs.session ON DELETE CASCADE,
    event_id integer NOT NULL CHECK (event_id > 0),
    secondary_topics text[] NOT NULL,
    source_url text NOT NULL
);

CREATE TABLE IF NOT EXISTS informs.mirasmart_presentation (
    presentation_id bigint PRIMARY KEY REFERENCES informs.presentation ON DELETE CASCADE,
    detail_id integer NOT NULL CHECK (detail_id > 0),
    detail_url text NOT NULL,
    starts_at timestamptz,
    ends_at timestamptz,
    submission_id integer CHECK (submission_id > 0),
    abstract_url text,
    registration_marker text CHECK (registration_marker = 'NOT REGISTERED'),
    supplemental_abstract text,
    CHECK ((starts_at IS NULL) = (ends_at IS NULL)),
    CHECK (ends_at >= starts_at),
    CHECK ((submission_id IS NULL) = (abstract_url IS NULL))
);

CREATE OR REPLACE VIEW informs.presentation_with_mirasmart AS
SELECT s.snapshot_id,
       s.source_ordinal AS session_source_ordinal,
       s.id AS session_id,
       s.session_code,
       s.title AS session_title,
       s.track AS primary_track,
       ms.secondary_topics,
       ms.event_id AS mirasmart_event_id,
       ms.source_url AS mirasmart_schedule_url,
       p.id AS presentation_id,
       p.presentation_order,
       p.title,
       p.status AS program_status,
       mp.registration_marker,
       mp.starts_at AS presentation_starts_at,
       mp.ends_at AS presentation_ends_at,
       mp.detail_id AS mirasmart_detail_id,
       mp.detail_url,
       mp.submission_id AS mirasmart_submission_id,
       mp.abstract_url,
       p.abstract AS program_abstract,
       mp.supplemental_abstract AS mirasmart_abstract,
       coalesce(mp.supplemental_abstract, p.abstract) AS abstract
FROM informs.presentation p
JOIN informs.session s ON s.id = p.session_id
LEFT JOIN informs.mirasmart_session ms ON ms.session_id = s.id
LEFT JOIN informs.mirasmart_presentation mp ON mp.presentation_id = p.id;
