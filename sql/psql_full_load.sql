-- All file transfers use the active psql client and the current DB connection.
\if :{?ON_ERROR_STOP}
\set informs_prior_stop :ON_ERROR_STOP
\else
\set informs_prior_stop off
\endif
\set ON_ERROR_STOP on
SELECT current_database()='informs_sample' AND to_regclass('informs.source_snapshot') IS NOT NULL
       AND transaction_timestamp()=statement_timestamp() AS correct_connection \gset
\if :correct_connection
\if :AUTOCOMMIT
BEGIN;
SET LOCAL search_path TO informs, pg_temp;
SELECT pg_advisory_xact_lock(hashtext('informs.program.sample'));
CREATE TEMP TABLE stage_sessions(source_ordinal int PRIMARY KEY, session_code text, title text, room text,
    session_type text, track text, slot_text text, starts_at timestamptz, ends_at timestamptz,
    moderators jsonb, status text, status_marker text, baseline_id bigint);
CREATE TEMP TABLE stage_items(source_ordinal int, presentation_order int, title text, kind text, status text,
    status_marker text, abstract text, raw_author_block text, PRIMARY KEY(source_ordinal,presentation_order));
CREATE TEMP TABLE stage_authors(source_ordinal int, presentation_order int, author_order int, raw_name text,
    raw_affiliation text, PRIMARY KEY(source_ordinal,presentation_order,author_order));
CREATE TEMP TABLE sample_expectation(case_number int PRIMARY KEY,session_label text,session_title text,
    item_order int,check_name text,expected_value text);
\copy stage_sessions FROM @IN_sessions@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\copy stage_items FROM @IN_items@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\copy stage_authors FROM @IN_authors@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\copy sample_expectation FROM @IN_checks@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
CREATE TEMP TABLE target_snapshot AS SELECT snap.id FROM informs.source_snapshot snap
    JOIN informs.conference c ON c.id=snap.conference_id WHERE c.slug='informs-annual-2026' AND snap.sha256='@HASH@';
CREATE TEMP TABLE original_sample AS SELECT s.source_ordinal,s.session_code,s.title,s.id FROM stage_sessions x
    JOIN target_snapshot snap ON true JOIN informs.session s ON s.snapshot_id=snap.id AND s.source_ordinal=x.source_ordinal
    WHERE s.id=x.baseline_id AND s.session_code IS NOT DISTINCT FROM x.session_code AND s.title=x.title;
DO $$ BEGIN
    IF (SELECT count(*) FROM original_sample) <> 8 OR (SELECT count(*) FROM target_snapshot) <> 1
    THEN RAISE EXCEPTION 'The connected DB does not contain the original eight sessions and verified source hash'; END IF;
END $$;
\copy (SELECT current_database() AS db, current_user AS db_user, inet_server_port() AS port, pg_backend_pid() AS backend_pid, '@HASH@' AS source_sha256) TO @OUT_connection@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\copy (SELECT * FROM original_sample ORDER BY source_ordinal) TO @OUT_sample_before@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
@MIGRATION@
CREATE TEMP VIEW sample_scope AS SELECT s.id AS session_id FROM informs.session s JOIN target_snapshot snap ON snap.id=s.snapshot_id;
CREATE TEMP VIEW full_snapshot_rows AS
@IDENTITIES@;
CREATE TEMP TABLE first_load_rows AS TABLE full_snapshot_rows;
CREATE TEMP VIEW replay_results AS
@REPLAY@;
CREATE TEMP VIEW sample_results AS
@SAMPLE_IDS@;
CREATE TEMP VIEW fixture_results AS
@CHECKS@;
CREATE TEMP TABLE load_runs(attempt int PRIMARY KEY, run_id bigint);
@FIRST_PASS@
TRUNCATE pg_temp.first_load_rows;
INSERT INTO pg_temp.first_load_rows TABLE pg_temp.full_snapshot_rows;
COMMIT;
\echo First full load committed.
BEGIN;
SET LOCAL search_path TO informs, pg_temp;
@SECOND_PASS@
COMMIT;
\echo Replay committed.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_temp.replay_results WHERE inserted+removed+updated<>0)
       OR EXISTS (SELECT FROM pg_temp.sample_results WHERE NOT preserved)
    THEN RAISE EXCEPTION 'Post-commit readback failed'; END IF;
END $$;
\copy (SELECT * FROM pg_temp.sample_results) TO @OUT_sample_id_check@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\copy (SELECT * FROM pg_temp.replay_results) TO @OUT_replay_check@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\copy (SELECT * FROM pg_temp.fixture_results) TO @OUT_fixture_checks@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\copy (SELECT l.attempt,r.id AS run_id,r.executed_at,r.parser_version,e.key AS entity,e.value->>'inserted' AS inserted,e.value->>'updated' AS updated,e.value->>'skipped' AS skipped FROM pg_temp.load_runs l JOIN informs.ingestion_run r ON r.id=l.run_id CROSS JOIN LATERAL jsonb_each(r.entity_counts) e ORDER BY l.attempt,e.key) TO @OUT_ingestion_runs@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
COMMIT;
DROP VIEW pg_temp.fixture_results, pg_temp.sample_results, pg_temp.replay_results;
DROP VIEW pg_temp.full_snapshot_rows;
DROP VIEW pg_temp.sample_scope;
DROP TABLE pg_temp.first_load_rows, pg_temp.original_sample, pg_temp.target_snapshot,
           pg_temp.load_runs, pg_temp.sample_expectation, pg_temp.stage_authors, pg_temp.stage_items, pg_temp.stage_sessions;
\copy (SELECT current_database() AS db, pg_backend_pid() AS backend_pid, clock_timestamp() AS verified_at, 'verified' AS status) TO @OUT_complete@ WITH (FORMAT csv,HEADER,ENCODING 'UTF8')
\echo Full load verified. All reports saved.
\else
\echo Enable AUTOCOMMIT at an idle psql prompt before running the load.
\endif
\else
\echo This connection must be idle and point to the existing informs_sample database.
\endif
\set ON_ERROR_STOP :informs_prior_stop
\unset informs_prior_stop
\unset correct_connection
