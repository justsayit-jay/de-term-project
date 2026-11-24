SELECT pg_advisory_xact_lock(hashtext('informs.program.sample'));
@MERGES@
DO $$
BEGIN
    IF (SELECT count(*) FROM fixture_results WHERE passed) <> @FIXTURES@
       OR (SELECT count(*) FROM fixture_results) <> @FIXTURES@
       OR (SELECT stored FROM replay_results WHERE entity='session') IS DISTINCT FROM @SESSIONS@
       OR (SELECT stored FROM replay_results WHERE entity='presentation') IS DISTINCT FROM @ITEMS@
       OR (SELECT stored FROM replay_results WHERE entity='presentation_author') IS DISTINCT FROM @AUTHORS@
       OR EXISTS (SELECT FROM original_sample b LEFT JOIN full_snapshot_rows r
                  ON r.entity='session' AND r.source_key=b.source_ordinal::text WHERE r.id IS DISTINCT FROM b.id)
    THEN RAISE EXCEPTION 'Snapshot counts, sample IDs or SQL fixtures disagree'; END IF;
    IF @ATTEMPT@ = 2 AND EXISTS (SELECT FROM replay_results WHERE inserted+updated+removed <> 0)
    THEN RAISE EXCEPTION 'Replay modified data'; END IF;
END $$;
WITH batch AS (
    INSERT INTO informs.ingestion_run(snapshot_id, parser_version, entity_counts)
    SELECT (SELECT id FROM target_snapshot), '@VERSION@',
           jsonb_object_agg(entity, jsonb_build_object('inserted',inserted,'updated',updated,'skipped',unchanged))
    FROM replay_results RETURNING id
) INSERT INTO load_runs SELECT @ATTEMPT@, id FROM batch;
