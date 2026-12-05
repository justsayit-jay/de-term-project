"""Store private profiles, visit settings and contacts selected from the INFORMS 2026 program."""

import argparse
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import re
import secrets
from uuid import UUID

import psycopg

from .__main__ import database_url
from .program_authors import CONFERENCE, LATEST, authors_by_keys, is_local_key
from .program_topics import MAX_SUPPORTING_TOPICS, canonical_program_topic, topic_key
from .recommendations import ProgramNotLoaded
from .snapshot import ROOT


GOALS = {"agenda": "Build my agenda", "collaborators": "Find new collaborators"}


class InvalidProfile(ValueError):
    """One or more form fields need correction."""


class UnknownProfile(ValueError):
    """No profile can be opened with this credential."""

    def __init__(self):
        super().__init__("Could not open a profile with that return code.")


class ProfileConflict(ValueError):
    """A different version was saved after the form was opened."""


@dataclass(frozen=True)
class ProfileData:
    main_interest: str
    nickname: str = ""
    research_statement: str = ""
    supporting_interests: tuple[str, ...] = ()
    known_orcids: tuple[str, ...] = ()
    goal: str = "agenda"
    attendance_days: tuple[date, ...] = ()
    known_program_keys: tuple[str, ...] = ()

    @property
    def known_author_keys(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.known_orcids + self.known_program_keys)))


@dataclass(frozen=True)
class SavedProfile:
    data: ProfileData
    revision: int


@dataclass(frozen=True)
class MeetingOptions:
    conference_id: int
    days: tuple[date, ...]


def meeting_options(conn: psycopg.Connection) -> MeetingOptions:
    """Read the local dates of the latest program without preloading the directory."""
    row = conn.execute(LATEST + """
        SELECT latest.conference_id, ARRAY(
            SELECT DISTINCT (s.starts_at AT TIME ZONE latest.timezone)::date AS day
            FROM informs.session s WHERE s.snapshot_id = latest.id ORDER BY day
        ) FROM latest
    """, dict(conference=CONFERENCE)).fetchone()
    if not row:
        raise ProgramNotLoaded()
    return MeetingOptions(row[0], tuple(row[1]))


def new_return_code() -> str:
    return secrets.token_urlsafe(32)


def _digest(code: str) -> bytes:
    code = code.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
        raise UnknownProfile()
    return sha256(code.encode("ascii")).digest()


def _locked_user_id(conn: psycopg.Connection, digest: bytes) -> UUID:
    owner = conn.execute("SELECT user_id FROM informs.app_user WHERE return_code_digest = %s FOR UPDATE",
                         (digest,)).fetchone()
    if owner is None:
        raise UnknownProfile()
    return owner[0]


def _validated(data: ProfileData, options: MeetingOptions) -> ProfileData:
    main = canonical_program_topic(data.main_interest)
    if main is None:
        raise InvalidProfile("Choose one main interest from the INFORMS program topics.")
    if len(data.supporting_interests) > MAX_SUPPORTING_TOPICS:
        raise InvalidProfile("Choose up to three additional program topics.")
    supporting = [canonical_program_topic(label) for label in data.supporting_interests]
    if None in supporting:
        raise InvalidProfile("Choose additional interests from the INFORMS program topics.")
    if main in supporting or len(set(supporting)) != len(supporting):
        raise InvalidProfile("Choose distinct additional topics that differ from the main interest.")
    if any("\x00" in text for text in (data.nickname, data.research_statement)):
        raise InvalidProfile("Remove the null character from the profile text.")
    if data.goal not in GOALS:
        raise InvalidProfile("Choose one of the meeting goals.")
    if set(data.attendance_days) - set(options.days):
        raise InvalidProfile("Choose attendance days from the current conference program.")
    keys = data.known_author_keys
    return ProfileData(main_interest=main, nickname=data.nickname.strip(),
                       research_statement=data.research_statement.strip(),
                       supporting_interests=tuple(sorted(supporting)), known_orcids=tuple(k for k in keys if not is_local_key(k)),
                       known_program_keys=tuple(k for k in keys if is_local_key(k)),
                       goal=data.goal, attendance_days=tuple(sorted(set(data.attendance_days))))


def load_profile(conn: psycopg.Connection, code: str) -> SavedProfile:
    """Read the complete owner-scoped profile from one PostgreSQL statement."""
    row = conn.execute("""
        SELECT u.nickname, u.research_statement, u.revision, plan.goal, plan.attendance_days,
               (SELECT t.label FROM informs.user_interest i JOIN informs.topic t USING (topic_id)
                WHERE i.user_id = u.user_id AND i.priority = 'main'),
               ARRAY(SELECT t.label FROM informs.user_interest i JOIN informs.topic t USING (topic_id)
                     WHERE i.user_id = u.user_id AND i.priority = 'supporting' ORDER BY t.label),
               ARRAY(SELECT key FROM (
                   SELECT r.orcid_id AS key FROM informs.user_network n JOIN informs.researcher r ON r.id = n.researcher_id
                   WHERE n.user_id = u.user_id AND n.relation_type = 'known'
                   UNION
                   SELECT d.author_key FROM informs.user_known_program_credit k
                   JOIN informs.program_author_credit d ON d.credit_id = k.credit_id WHERE k.user_id = u.user_id
               ) contacts ORDER BY key COLLATE "C")
        FROM informs.app_user u JOIN informs.user_conference_plan plan USING (user_id)
        JOIN informs.conference c ON c.id = plan.conference_id
        WHERE u.return_code_digest = %s AND c.slug = %s
    """, (_digest(code), CONFERENCE)).fetchone()
    if row is None:
        raise UnknownProfile()
    nickname, statement, revision, goal, days, main, supporting, known = row
    data = ProfileData(main_interest=canonical_program_topic(main) or main or "", nickname=nickname or "",
                       research_statement=statement or "",
                       supporting_interests=tuple(sorted(canonical_program_topic(t) or t for t in supporting)),
                       known_orcids=tuple(k for k in known if not is_local_key(k)),
                       known_program_keys=tuple(k for k in known if is_local_key(k)),
                       goal=goal, attendance_days=tuple(days))
    return SavedProfile(data, revision)


def _add_contacts(conn, user_id: UUID, keys) -> None:
    authors = authors_by_keys(conn, keys)
    if set(keys) != authors.keys():
        raise InvalidProfile("Choose a researcher credited in the current conference program.")
    for person in authors.values():
        if person.researcher_id is None:
            conn.execute("INSERT INTO informs.user_known_program_credit (user_id, credit_id) VALUES (%s, %s)",
                         (user_id, person.credit_id))
        else:
            conn.execute("INSERT INTO informs.user_network (user_id, researcher_id, relation_type) VALUES (%s, %s, 'known')",
                         (user_id, person.researcher_id))


def mark_researcher_known(conn: psycopg.Connection, code: str, author_key: str) -> SavedProfile:
    """Save the chosen program author once, including on a retried click."""
    with conn.transaction():
        user_id = _locked_user_id(conn, _digest(code))
        current = load_profile(conn, code)
        if author_key in current.data.known_author_keys:
            return current
        _add_contacts(conn, user_id, (author_key,))
        conn.execute("UPDATE informs.app_user SET revision = revision + 1 WHERE user_id = %s", (user_id,))
        return load_profile(conn, code)


def save_profile(conn: psycopg.Connection, code: str, data: ProfileData, *,
                 expected_revision: int | None = None) -> SavedProfile:
    """Persist a complete form atomically. Identical retries return the saved revision."""
    digest = _digest(code)
    with conn.transaction():
        options = meeting_options(conn)
        data = _validated(data, options)
        created = None
        if expected_revision is None:
            created = conn.execute("""
                INSERT INTO informs.app_user (return_code_digest, nickname, research_statement)
                VALUES (%s, %s, %s) ON CONFLICT (return_code_digest) DO NOTHING RETURNING user_id
            """, (digest, data.nickname or None, data.research_statement or None)).fetchone()
        previous = set()
        if created:
            user_id, revision = created[0], 1
        else:
            user_id = _locked_user_id(conn, digest)
            current = load_profile(conn, code)
            if data == current.data:
                return current
            if current.revision != expected_revision:
                raise ProfileConflict("This profile changed in another session. Reload the saved profile to edit it.")
            previous = set(current.data.known_author_keys)
            revision = current.revision + 1
            conn.execute("""
                UPDATE informs.app_user SET nickname = %s, research_statement = %s, revision = %s WHERE user_id = %s
            """, (data.nickname or None, data.research_statement or None, revision, user_id))
            conn.execute("DELETE FROM informs.user_interest WHERE user_id = %s", (user_id,))

        desired = set(data.known_author_keys)
        removed = sorted(previous - desired)
        if removed:
            conn.execute("""
                DELETE FROM informs.user_network n USING informs.researcher r
                WHERE n.user_id = %s AND n.relation_type = 'known' AND n.researcher_id = r.id AND r.orcid_id = ANY(%s)
            """, (user_id, removed))
            conn.execute("""
                DELETE FROM informs.user_known_program_credit k USING informs.program_author_credit d
                WHERE k.user_id = %s AND k.credit_id = d.credit_id AND d.author_key = ANY(%s)
            """, (user_id, removed))
        _add_contacts(conn, user_id, desired - previous)

        topics = [topic_key(t) for t in (data.main_interest, *data.supporting_interests)]
        # Acquire shared vocabulary keys in the same order for all writers.
        conn.execute("""
            INSERT INTO informs.topic (label) SELECT term FROM unnest(%s::text[]) term ORDER BY term COLLATE "C"
            ON CONFLICT (label) DO NOTHING
        """, (topics,))
        conn.execute("""
            INSERT INTO informs.user_interest (user_id, topic_id, priority)
            SELECT %s, topic_id, CASE WHEN label = %s THEN 'main' ELSE 'supporting' END
            FROM informs.topic WHERE label = ANY(%s)
        """, (user_id, topics[0], topics))
        conn.execute("""
            INSERT INTO informs.user_conference_plan (user_id, conference_id, goal, attendance_days)
            VALUES (%s, %s, %s, %s::date[]) ON CONFLICT (user_id, conference_id)
            DO UPDATE SET goal = EXCLUDED.goal, attendance_days = EXCLUDED.attendance_days
        """, (user_id, options.conference_id, data.goal, list(data.attendance_days)))
        return SavedProfile(data, revision)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Apply the attendee profile schema to the configured database.")
    parser.add_argument("--init-schema", action="store_true", required=True)
    parser.parse_args()
    with psycopg.connect(database_url(), connect_timeout=5) as db:
        db.execute((ROOT / "sql/user_profiles.sql").read_text("utf-8"))
    print("Attendee profile schema is ready.")
