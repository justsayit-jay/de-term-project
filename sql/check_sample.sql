-- pg_temp.sample_expectation is populated from the same CSV as the parser tests.
-- pg_temp.sample_scope contains only the sessions selected for this run.
WITH session_counts AS (
    SELECT s.id, count(p.id) AS item_count,
           count(p.id) FILTER (WHERE p.kind = 'panel_role') AS panel_role_count,
           count(p.id) FILTER (WHERE p.kind = 'talk') AS talk_count
    FROM sample_scope scope
    JOIN session s ON s.id = scope.session_id
    LEFT JOIN presentation p ON p.session_id = s.id
    GROUP BY s.id
), actuals AS (
    SELECT e.*, CASE e.check_name
        WHEN 'item_count' THEN c.item_count::text
        WHEN 'panel_role_count' THEN c.panel_role_count::text
        WHEN 'talk_count' THEN c.talk_count::text
        WHEN 'room' THEN s.room
        WHEN 'role_label' THEN p.title
        WHEN 'html_status_marker' THEN p.status_marker
        WHEN 'abstract_starts_with' THEN left(p.abstract, length(e.expected_value))
        WHEN 'author_names_in_order' THEN (
            SELECT string_agg(a.raw_name, '|' ORDER BY a.author_order)
            FROM presentation_author a WHERE a.presentation_id = p.id
        )
    END AS actual_value
    FROM sample_expectation e
    LEFT JOIN (session s INNER JOIN session_counts c ON c.id = s.id)
      ON coalesce(s.session_code, '') = e.session_label AND s.title = e.session_title
    LEFT JOIN presentation p ON p.session_id = s.id AND p.presentation_order = e.item_order
)
SELECT case_number, session_label, session_title, item_order, check_name, expected_value,
       actual_value, coalesce(actual_value = expected_value, false) AS passed
FROM actuals
ORDER BY case_number;
