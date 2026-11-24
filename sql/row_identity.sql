-- Source keys, internal IDs and PostgreSQL row versions, read after each load.
WITH selected AS (
    SELECT s.* FROM sample_scope scope JOIN session s ON s.id = scope.session_id
), items AS (
    SELECT s.source_ordinal, p.id, p.presentation_order, p.xmin::text AS version
    FROM selected s JOIN presentation p ON p.session_id = s.id
), snapshots AS (
    SELECT DISTINCT snap.id, snap.sha256, snap.conference_id, snap.xmin::text AS version
    FROM selected s JOIN source_snapshot snap ON snap.id = s.snapshot_id
)
SELECT DISTINCT 'conference' AS entity, c.slug AS source_key, c.id, c.xmin::text AS version
FROM snapshots snap JOIN conference c ON c.id = snap.conference_id
UNION ALL
SELECT 'source_snapshot', sha256, id, version FROM snapshots
UNION ALL
SELECT 'session', s.source_ordinal::text, s.id, s.xmin::text
FROM sample_scope sc JOIN session s ON sc.session_id = s.id
UNION ALL
SELECT 'presentation', concat_ws('/', source_ordinal, presentation_order), id, version FROM items
UNION ALL
SELECT 'presentation_author', concat_ws('/', i.source_ordinal, i.presentation_order, a.author_order),
       a.id, a.xmin::text FROM items i JOIN presentation_author a ON a.presentation_id = i.id
ORDER BY entity, source_key;
