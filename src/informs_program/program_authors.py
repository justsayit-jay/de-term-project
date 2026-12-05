"""Search and resolve credited authors in the conference program."""

from collections.abc import Collection
from dataclasses import dataclass

import psycopg


CONFERENCE = "informs-annual-2026"
LATEST = """
    WITH latest AS (
        SELECT snap.id, c.id AS conference_id, c.timezone
        FROM informs.conference c JOIN informs.source_snapshot snap ON snap.conference_id = c.id
        WHERE c.slug = %(conference)s
        ORDER BY snap.retrieved_at DESC, snap.sha256 COLLATE "C" DESC LIMIT 1
    )
"""


@dataclass(frozen=True)
class ProgramAuthor:
    author_key: str
    name: str
    affiliation: str | None
    orcid_id: str | None
    credit_id: int
    researcher_id: int | None
    session_ordinal: int
    session_code: str | None
    presentation_order: int
    author_order: int
    title: str
    url: str
    role_session_title: str | None
    exclusion_status: str | None

    @property
    def label(self) -> str:
        return f"{self.name} · {self.affiliation or 'Affiliation not listed'}"

    @property
    def presentation_context(self) -> str:
        session = self.session_code or f"Session {self.session_ordinal}"
        title = f"{self.title} · {self.role_session_title}" if self.role_session_title else self.title
        status = {"cancelled": " · Cancelled", "no_show": " · No-show"}.get(self.exclusion_status, "")
        return f"{session}, item {self.presentation_order}, author {self.author_order} · {title}{status}"


COLUMNS = """author_key, display_name, raw_affiliation, orcid_id, credit_id, researcher_id,
             session_ordinal, session_code, presentation_order, author_order, title, url, role_session_title, exclusion_status"""


def search_program_authors(conn: psycopg.Connection, query: str, *, limit: int = 5,
                           offset: int = 0) -> list[ProgramAuthor]:
    """Return matching credit evidence using the same Unicode rules on every supported database."""
    query = query.strip()
    if not query:
        return []
    if not 1 <= limit <= 50 or offset < 0:
        raise ValueError("Use a page size between 1 and 50 and a nonnegative offset.")
    rows = conn.execute(LATEST + f"""
        , needle AS (SELECT casefold(normalize(%(query)s::text) COLLATE pg_catalog.pg_unicode_fast) AS term),
        matches AS (
            SELECT d.*, CASE WHEN names.printed = term OR names.displayed = term THEN 0
                             WHEN starts_with(names.printed, term) OR starts_with(names.displayed, term) THEN 1
                             ELSE 2 END AS priority
            FROM latest JOIN informs.program_author_credit d ON d.snapshot_id = latest.id
            CROSS JOIN needle CROSS JOIN LATERAL (
                SELECT casefold(normalize(d.raw_name) COLLATE pg_catalog.pg_unicode_fast) AS printed,
                       casefold(normalize(d.display_name) COLLATE pg_catalog.pg_unicode_fast) AS displayed,
                       casefold(normalize(d.raw_affiliation) COLLATE pg_catalog.pg_unicode_fast) AS affiliation
            ) names
            WHERE strpos(names.printed, term) > 0 OR strpos(names.displayed, term) > 0
                OR strpos(names.affiliation, term) > 0 OR d.orcid_id = %(query)s
        ), choices AS (
            SELECT DISTINCT ON (author_key) * FROM matches
            ORDER BY author_key, priority, (exclusion_status IS NOT NULL), session_ordinal, presentation_order, author_order
        )
        SELECT {COLUMNS} FROM choices ORDER BY priority, display_name COLLATE "C", raw_affiliation COLLATE "C",
            session_ordinal, presentation_order, author_order, author_key COLLATE "C"
        LIMIT %(limit)s OFFSET %(offset)s
    """, dict(conference=CONFERENCE, query=query, limit=limit, offset=offset)).fetchall()
    return [ProgramAuthor(*row) for row in rows]


def authors_by_keys(conn: psycopg.Connection, keys: Collection[str], *, current_only: bool = True) -> dict[str, ProgramAuthor]:
    if not keys:
        return {}
    # Existing contacts can still be displayed after a new snapshot is loaded.
    scope = "d.snapshot_id = latest.id" if current_only else (
        "d.snapshot_id IN (SELECT id FROM informs.source_snapshot WHERE conference_id = latest.conference_id)")
    rows = conn.execute(LATEST + f"""
        SELECT DISTINCT ON (author_key) {COLUMNS} FROM latest JOIN informs.program_author_credit d ON {scope}
        WHERE author_key = ANY(%(keys)s::text[])
        ORDER BY author_key, (snapshot_id = latest.id) DESC, snapshot_id DESC, (exclusion_status IS NOT NULL),
            session_ordinal, presentation_order, author_order
    """, dict(conference=CONFERENCE, keys=list(keys))).fetchall()
    return {row[0]: ProgramAuthor(*row) for row in rows}


def is_local_key(key: str) -> bool:
    return key.startswith(("program:", "credit:"))
