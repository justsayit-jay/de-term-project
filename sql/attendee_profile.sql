-- Attendee profiles of the dashboard's profile page, in a schema of the app's own. Safe to run again.
-- Nothing here is part of the program data or its dump, and nothing in the informs schema refers to it:
-- a recommendation is computed from a profile when it is shown, so no table points at informs rows.
CREATE SCHEMA IF NOT EXISTS attendee;

CREATE TABLE IF NOT EXISTS attendee.profile (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL CHECK (source IN ('interview', 'evaluation')),
    label text UNIQUE,
    summary text NOT NULL,
    keywords text[] NOT NULL CHECK (cardinality(keywords) > 0),
    answers jsonb NOT NULL,
    model text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((source = 'evaluation') = (label IS NOT NULL))
);

COMMENT ON TABLE attendee.profile IS
    'What an attendee is looking for at the meeting, as search keywords. No name or contact details are asked for.';
COMMENT ON COLUMN attendee.profile.source IS
    'interview: answered on the profile page. evaluation: loaded from data/evaluation/profiles.json.';
COMMENT ON COLUMN attendee.profile.label IS 'The name of an evaluation profile in its file; empty for an interview.';
COMMENT ON COLUMN attendee.profile.summary IS 'One or two English sentences on what the attendee is looking for.';
COMMENT ON COLUMN attendee.profile.keywords IS
    'English terms expected to appear in the titles and abstracts wanted; the full-text search uses them as written.';
COMMENT ON COLUMN attendee.profile.answers IS
    'The interview the summary and keywords were drawn from: [{"question": ..., "answer": ...}] in the order asked.';
COMMENT ON COLUMN attendee.profile.model IS 'The model that asked the questions and wrote the summary and keywords.';
