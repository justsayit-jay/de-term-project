SELECT s.source_ordinal, s.session_code, s.title, s.session_type, s.room,
       s.slot_text, s.status AS session_status, count(p.id) AS items,
       count(p.id) FILTER (WHERE p.kind = 'talk') AS talks,
       count(p.id) FILTER (WHERE p.kind = 'panel_role') AS panel_roles,
       count(p.id) FILTER (WHERE p.kind = 'discussant') AS discussants,
       count(p.id) FILTER (WHERE p.kind = 'poster') AS posters,
       count(p.id) FILTER (WHERE p.kind = 'keynote') AS keynotes,
       count(p.id) FILTER (WHERE p.status = 'no_show') AS no_shows,
       count(p.id) FILTER (WHERE p.status = 'cancelled') AS cancelled,
       count(p.id) FILTER (WHERE p.abstract IS NULL) AS missing_abstracts,
       count(p.id) FILTER (WHERE NOT EXISTS (
           SELECT 1 FROM presentation_author a WHERE a.presentation_id = p.id
       )) AS items_without_parsed_authors
FROM sample_scope scope
JOIN session s ON s.id = scope.session_id
LEFT JOIN presentation p ON p.session_id = s.id
GROUP BY s.id ORDER BY s.source_ordinal;
