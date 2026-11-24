-- Change SA01 to view another session from this saved 2026 program book.
SELECT p.presentation_order,
       p.title,
       string_agg(a.raw_name || ' — ' || coalesce(nullif(a.raw_affiliation, ''), '수집 자료에 소속 없음'),
                  E'\n' ORDER BY a.author_order) AS authors_and_affiliations,
       p.abstract
FROM informs.source_snapshot AS snap
JOIN informs.session AS s ON s.snapshot_id = snap.id
JOIN informs.presentation AS p ON p.session_id = s.id
LEFT JOIN informs.presentation_author AS a ON a.presentation_id = p.id
WHERE snap.sha256 = 'd0835f444974b4f5b6d86f4bda173cd356956f84311b584e0c3523ae65792a25'
  AND s.session_code = 'SA01'
GROUP BY s.source_ordinal, p.id
ORDER BY s.source_ordinal, p.presentation_order;
