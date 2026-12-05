-- Match the program once. A publication can corroborate a program match only for a verified author.
WITH snapshot AS (
    SELECT snap.id, snap.sha256, snap.url, c.timezone
    FROM informs.conference c JOIN informs.source_snapshot snap ON snap.conference_id = c.id
    WHERE c.slug = 'informs-annual-2026'
    ORDER BY snap.retrieved_at DESC, snap.sha256 COLLATE "C" DESC LIMIT 1
), topics AS (
    SELECT * FROM unnest(%(topics)s::text[], %(patterns)s::text[]) WITH ORDINALITY AS q(topic, pattern, ordinal)
), program AS MATERIALIZED (
    SELECT v.session_id, v.session_source_ordinal AS session_ordinal, v.presentation_id,
           v.presentation_order, v.title, v.abstract, coalesce(v.detail_url, snap.url) AS url, p.kind,
           CASE WHEN p.kind IN ('panel_role', 'discussant') THEN s.title END AS role_subject,
           coalesce(v.mirasmart_schedule_url, snap.url) AS session_url
    FROM snapshot snap JOIN informs.presentation_with_mirasmart v ON v.snapshot_id = snap.id
    JOIN informs.session s ON s.id = v.session_id JOIN informs.presentation p ON p.id = v.presentation_id
    WHERE coalesce(s.status, 'unmarked') NOT IN ('cancelled', 'no_show') AND p.status NOT IN ('cancelled', 'no_show')
), authors AS MATERIALIZED (
    SELECT d.author_key, d.presentation_id, d.author_order, d.display_name, d.raw_affiliation, d.orcid_id, d.researcher_id
    FROM informs.program_author_credit d JOIN program p USING (presentation_id)
    WHERE d.author_key <> ALL(%(excluded_author_keys)s::text[])
), positions AS MATERIALIZED (
    SELECT p.*, q.*, regexp_instr(p.title, q.pattern, 1, 1, 0, 'i') AS title_pos,
           regexp_instr(p.abstract, q.pattern, 1, 1, 0, 'i') AS abstract_pos,
           regexp_instr(p.role_subject, q.pattern, 1, 1, 0, 'i') AS role_pos
    FROM program p CROSS JOIN topics q
), hits AS (
    SELECT *, title_pos = 0 AND role_pos > 0 AS from_session,
           coalesce(nullif(title_pos, 0), role_pos, 0) AS witness_title_pos
    FROM positions WHERE title_pos > 0 OR abstract_pos > 0 OR role_pos > 0
), session_coverage AS (
    SELECT p.session_id, p.session_ordinal, count(*) AS eligible_talks, count(m.presentation_id) AS matching_talks
    FROM program p LEFT JOIN (SELECT DISTINCT presentation_id FROM hits) m USING (presentation_id)
    WHERE p.kind IN ('talk', 'poster', 'keynote') GROUP BY p.session_id, p.session_ordinal
), author_hits AS (
    SELECT a.*, h.session_id, h.session_ordinal, h.presentation_order, h.title, h.abstract, h.url,
           h.topic, h.pattern, h.ordinal, h.witness_title_pos AS title_pos, h.abstract_pos,
           h.from_session, h.role_subject, h.session_url
    FROM hits h JOIN authors a USING (presentation_id)
), people AS (
    -- Anchor the card to its strongest matching presentation; presenters and coauthors both receive credit.
    SELECT DISTINCT ON (author_key) author_key, researcher_id, orcid_id, display_name, raw_affiliation,
           session_id, title AS program_title, url AS program_url
    FROM author_hits ORDER BY author_key, (title_pos > 0) DESC, ordinal, session_ordinal, presentation_order, author_order
), work_positions AS MATERIALIZED (
    SELECT p.author_key, w.put_code, w.title,
           coalesce('https://doi.org/' || nullif(w.doi, ''), 'https://orcid.org/' || p.orcid_id) AS url,
           q.*, regexp_instr(w.title, q.pattern, 1, 1, 0, 'i') AS title_pos
    FROM people p JOIN informs.orcid_work w USING (researcher_id) CROSS JOIN topics q
), witnesses AS (
    SELECT 'session'::text AS category, h.session_id::text AS entity_key, 'presentation'::text AS kind,
           h.presentation_id AS source_id, h.session_ordinal, h.presentation_order, h.title, h.abstract, h.url,
           h.topic, h.pattern, h.ordinal, h.title_pos, h.abstract_pos, false AS from_session
    FROM hits h WHERE h.kind IN ('talk', 'poster', 'keynote')
    UNION ALL
    SELECT 'researcher', a.author_key, 'presentation', a.presentation_id, a.session_ordinal, a.presentation_order,
           CASE WHEN a.from_session THEN a.role_subject ELSE a.title END, a.abstract,
           CASE WHEN a.from_session THEN a.session_url ELSE a.url END,
           a.topic, a.pattern, a.ordinal, a.title_pos, a.abstract_pos, a.from_session FROM author_hits a
    UNION ALL
    SELECT 'researcher', w.author_key, 'orcid_work', w.put_code, NULL, NULL, w.title, NULL, w.url,
           w.topic, w.pattern, w.ordinal, w.title_pos, 0, false FROM work_positions w WHERE w.title_pos > 0
), evidence AS (
    SELECT DISTINCT ON (category, entity_key, kind, topic) * FROM witnesses
    ORDER BY category, entity_key, kind, topic, (title_pos > 0) DESC, session_ordinal, presentation_order, source_id
), scores AS (
    SELECT category, entity_key, count(*) FILTER (WHERE kind = 'presentation') AS topic_count,
           count(*) FILTER (WHERE kind = 'presentation' AND title_pos > 0) AS title_count,
           count(*) FILTER (WHERE kind = 'orcid_work') AS paper_topics
    FROM evidence GROUP BY category, entity_key
), ranked AS (
    SELECT sc.*, c.matching_talks, c.eligible_talks, coalesce(c.session_id, p.session_id) AS session_id,
           row_number() OVER (PARTITION BY category ORDER BY topic_count DESC, title_count DESC,
               c.matching_talks::numeric / c.eligible_talks DESC, c.matching_talks DESC, c.session_ordinal,
               ac.talks DESC, paper_topics DESC, p.display_name COLLATE "C", sc.entity_key COLLATE "C") AS rank,
           count(*) OVER (PARTITION BY category) AS candidates
    FROM scores sc LEFT JOIN session_coverage c ON sc.category = 'session' AND sc.entity_key = c.session_id::text
    LEFT JOIN people p ON sc.category = 'researcher' AND p.author_key = sc.entity_key
    LEFT JOIN (SELECT author_key, count(DISTINCT presentation_id) AS talks FROM author_hits GROUP BY author_key) ac
        ON ac.author_key = p.author_key
)
SELECT snap.sha256, snap.timezone, r.category, r.rank, r.candidates,
       (SELECT count(*) FROM session_coverage) AS eligible_sessions,
       (SELECT count(DISTINCT author_key) FROM authors) AS eligible_researchers,
       r.matching_talks, r.eligible_talks, s.source_ordinal AS session_ordinal, s.session_code, s.title AS session_title,
       s.room, s.starts_at AT TIME ZONE snap.timezone AS local_start, s.ends_at AT TIME ZONE snap.timezone AS local_end,
       coalesce(ms.source_url, snap.url) AS session_url,
       p.author_key, p.orcid_id, p.display_name, p.raw_affiliation, p.program_title, p.program_url,
       e.topic, e.kind, e.session_ordinal AS evidence_session_ordinal, e.presentation_order,
       CASE WHEN e.kind = 'orcid_work' THEN e.source_id END AS put_code, e.title, e.url,
       CASE WHEN e.from_session THEN 'session_title' WHEN e.title_pos > 0 THEN 'title' ELSE 'abstract' END AS field,
       CASE WHEN e.title_pos > 0 THEN e.title ELSE e.abstract END AS source_text,
       regexp_substr(CASE WHEN e.title_pos > 0 THEN e.title ELSE e.abstract END, e.pattern, 1, 1, 'i') AS matched_text,
       CASE WHEN e.title_pos > 0 THEN e.title_pos ELSE e.abstract_pos END AS match_position
FROM snapshot snap LEFT JOIN ranked r ON r.rank <= 5
LEFT JOIN evidence e ON e.category = r.category AND e.entity_key = r.entity_key
LEFT JOIN people p ON r.category = 'researcher' AND p.author_key = r.entity_key
LEFT JOIN informs.session s ON s.id = r.session_id LEFT JOIN informs.mirasmart_session ms ON ms.session_id = s.id
ORDER BY r.category, r.rank, (e.kind = 'presentation') DESC, e.ordinal;
