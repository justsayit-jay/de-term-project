-- Apply after restoring the conference program and ORCID tables.
CREATE TABLE IF NOT EXISTS informs.app_user (
    user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    return_code_digest bytea NOT NULL UNIQUE CHECK (octet_length(return_code_digest) = 32),
    nickname text,
    research_statement text,
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0)
);

CREATE TABLE IF NOT EXISTS informs.topic (
    topic_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    label text COLLATE "C" NOT NULL UNIQUE CHECK (length(label) BETWEEN 1 AND 200)
);

CREATE TABLE IF NOT EXISTS informs.user_interest (
    user_id uuid NOT NULL REFERENCES informs.app_user(user_id) ON DELETE CASCADE,
    topic_id bigint NOT NULL REFERENCES informs.topic(topic_id),
    priority text NOT NULL CHECK (priority IN ('main', 'supporting')),
    PRIMARY KEY (user_id, topic_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS user_interest_one_main
    ON informs.user_interest (user_id) WHERE priority = 'main';

CREATE TABLE IF NOT EXISTS informs.user_network (
    user_id uuid NOT NULL REFERENCES informs.app_user(user_id) ON DELETE CASCADE,
    researcher_id bigint NOT NULL REFERENCES informs.researcher(id),
    relation_type text NOT NULL CHECK (relation_type = 'known'),
    PRIMARY KEY (user_id, researcher_id, relation_type)
);

CREATE TABLE IF NOT EXISTS informs.user_conference_plan (
    user_id uuid NOT NULL REFERENCES informs.app_user(user_id) ON DELETE CASCADE,
    conference_id bigint NOT NULL REFERENCES informs.conference(id),
    goal text NOT NULL CHECK (goal IN ('agenda', 'collaborators')),
    attendance_days date[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (user_id, conference_id)
);

-- Preserve the source credit selected by a user even if its ORCID is verified later.
CREATE TABLE IF NOT EXISTS informs.user_known_program_credit (
    user_id uuid NOT NULL REFERENCES informs.app_user(user_id) ON DELETE CASCADE,
    credit_id bigint NOT NULL REFERENCES informs.presentation_author(id),
    PRIMARY KEY (user_id, credit_id)
);

CREATE OR REPLACE VIEW informs.program_author_credit AS
WITH teams AS (
    SELECT presentation_id, array_agg(raw_name ORDER BY raw_name COLLATE "C") AS members
    FROM informs.presentation_author GROUP BY presentation_id
)
SELECT a.id AS credit_id, a.presentation_id, p.session_id, s.snapshot_id,
       s.source_ordinal AS session_ordinal, s.session_code, p.presentation_order, a.author_order,
       a.raw_name, a.raw_affiliation, coalesce(r.display_name, a.raw_name) AS display_name,
       r.orcid_id, r.id AS researcher_id, p.title, coalesce(mp.detail_url, snap.url) AS url,
       CASE WHEN r.orcid_id IS NOT NULL THEN r.orcid_id
            WHEN nullif(btrim(a.raw_affiliation), '') IS NOT NULL AND cardinality(t.members) = 1
                 AND btrim(p.title, ' .') <> '' THEN
                'program:' || encode(sha256(convert_to(jsonb_build_array(
                    snap.sha256, a.raw_name, a.raw_affiliation,
                    btrim(lower(concat_ws(' · ', p.title, role.subject) COLLATE "C"), ' .'))::text, 'UTF8')), 'hex')
            WHEN nullif(btrim(a.raw_affiliation), '') IS NOT NULL AND cardinality(t.members) > 1
                 AND cardinality(array_positions(t.members, a.raw_name)) = 1 THEN
                'program:' || encode(sha256(convert_to(
                    jsonb_build_array(snap.sha256, a.raw_name, a.raw_affiliation, t.members)::text, 'UTF8')), 'hex')
            ELSE concat('credit:', snap.sha256, ':', s.source_ordinal, ':', p.presentation_order, ':', a.author_order)
       END AS author_key, role.subject AS role_session_title,
       CASE WHEN s.status IN ('cancelled', 'no_show') THEN s.status
            WHEN p.status IN ('cancelled', 'no_show') THEN p.status END AS exclusion_status
FROM informs.presentation_author a
JOIN teams t ON t.presentation_id = a.presentation_id
JOIN informs.presentation p ON p.id = a.presentation_id
JOIN informs.session s ON s.id = p.session_id
CROSS JOIN LATERAL (SELECT CASE WHEN p.kind IN ('panel_role', 'discussant') THEN s.title END AS subject) role
JOIN informs.source_snapshot snap ON snap.id = s.snapshot_id
LEFT JOIN informs.mirasmart_presentation mp ON mp.presentation_id = p.id
LEFT JOIN informs.author_orcid_match m ON m.presentation_author_id = a.id AND m.status = 'verified'
LEFT JOIN informs.researcher r ON r.id = m.researcher_id;
