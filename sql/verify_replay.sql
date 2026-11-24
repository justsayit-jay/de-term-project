-- Compare the committed first load with the current snapshot, by logical source key.
SELECT coalesce(f.entity, r.entity) AS entity,
       count(r.id) AS stored,
       count(*) FILTER (WHERE f.id IS NULL) AS inserted,
       count(*) FILTER (WHERE r.id IS NULL) AS removed,
       count(*) FILTER (WHERE f.id IS NOT NULL AND r.id IS NOT NULL
                        AND (f.id, f.version) IS DISTINCT FROM (r.id, r.version)) AS updated,
       count(*) FILTER (WHERE f.id = r.id AND f.version = r.version) AS unchanged
FROM first_load_rows f
FULL JOIN full_snapshot_rows r USING (entity, source_key)
GROUP BY coalesce(f.entity, r.entity)
ORDER BY entity;
