SELECT b.source_ordinal, b.session_code, b.title, b.id AS before_id,
       f.id AS first_load_id, r.id AS replay_id,
       coalesce(b.id = f.id AND b.id = r.id, false) AS preserved
FROM original_sample b
LEFT JOIN first_load_rows f ON f.entity = 'session' AND f.source_key = b.source_ordinal::text
LEFT JOIN full_snapshot_rows r ON r.entity = 'session' AND r.source_key = b.source_ordinal::text
ORDER BY b.source_ordinal;
