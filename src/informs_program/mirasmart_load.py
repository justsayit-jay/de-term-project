"""Load verified MiraSmart metadata into the existing INFORMS snapshot."""

import argparse
import csv
from datetime import datetime
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row, tuple_row

from .__main__ import database_url
from .load import SQL_DIR
from .mirasmart_detail import MIRASMART_ROOT
from .snapshot import DEFAULT_MANIFEST, ROOT, read_snapshot


COMPARISON = ROOT / "reports/mirasmart_detail"
ABSTRACT_SUPPLEMENT = ROOT / "data/raw/mirasmart/informs_2026_mirasmart_5813_abstract.json"

SESSION_UPSERT = """
    INSERT INTO informs.mirasmart_session AS saved (session_id, event_id, secondary_topics, source_url)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT (session_id) DO UPDATE SET
        (event_id, secondary_topics, source_url) = (excluded.event_id, excluded.secondary_topics, excluded.source_url)
    WHERE (saved.event_id, saved.secondary_topics, saved.source_url)
          IS DISTINCT FROM (excluded.event_id, excluded.secondary_topics, excluded.source_url)
"""

PRESENTATION_UPSERT = """
    INSERT INTO informs.mirasmart_presentation AS saved
        (presentation_id, detail_id, detail_url, starts_at, ends_at, submission_id,
         abstract_url, registration_marker, supplemental_abstract)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (presentation_id) DO UPDATE SET
        (detail_id, detail_url, starts_at, ends_at, submission_id, abstract_url, registration_marker,
         supplemental_abstract) =
        (excluded.detail_id, excluded.detail_url, excluded.starts_at, excluded.ends_at,
         excluded.submission_id, excluded.abstract_url, excluded.registration_marker, excluded.supplemental_abstract)
    WHERE (saved.detail_id, saved.detail_url, saved.starts_at, saved.ends_at, saved.submission_id,
           saved.abstract_url, saved.registration_marker, saved.supplemental_abstract)
          IS DISTINCT FROM
          (excluded.detail_id, excluded.detail_url, excluded.starts_at, excluded.ends_at,
           excluded.submission_id, excluded.abstract_url, excluded.registration_marker, excluded.supplemental_abstract)
"""


def scheduled_times(value, date, zone):
    if not value:
        return None, None
    start, end = re.split(r"\s*[-–]\s*", value)
    start_at = datetime.combine(date, datetime.strptime(start, "%I:%M %p").time(), zone)
    end_at = datetime.combine(date, datetime.strptime(end, "%I:%M %p").time(), zone)
    if end_at < start_at:
        raise ValueError(f"MiraSmart end precedes its start: {value!r}")
    return start_at, end_at


def abstract_url(submission_id):
    if submission_id is None:
        return None
    return f"{MIRASMART_ROOT}ViewSubmissionFile.aspx?sbmID={submission_id}&mode=html&validate=false"


def supplemental_abstract(original, detail):
    if not original or not detail.startswith(original) or len(detail) <= len(original):
        raise ValueError("The program abstract must be a strict prefix of the MiraSmart abstract")
    return detail


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def prepare_rows(conn, program_hash):
    summary = json.loads((COMPARISON / "summary.json").read_text("utf-8"))
    supplement = json.loads(ABSTRACT_SUPPLEMENT.read_text("utf-8"))
    if summary["program_sha256"] != program_hash or supplement["program_sha256"] != program_hash:
        raise ValueError("MiraSmart metadata does not match the program snapshot")
    schedule = read_rows(COMPARISON / "sessions.csv")
    details = read_rows(COMPARISON / "presentations.csv")
    if not (len(schedule) == summary["program_sessions"] == summary["matched_sessions"]
            and len(details) == summary["program_items"] == summary["detail_pages_read"]
            == summary["presentation_comparison"]["matched"]):
        raise ValueError("The MiraSmart comparison must cover the full saved program")

    snapshot = conn.execute("""
        SELECT snap.id, c.timezone FROM informs.source_snapshot snap
        JOIN informs.conference c ON c.id = snap.conference_id
        WHERE c.slug = 'informs-annual-2026' AND snap.sha256 = %s
        """, (program_hash,)).fetchone()
    if snapshot is None:
        raise ValueError("Load the saved INFORMS program into PostgreSQL first")
    scope = (snapshot["id"],)
    zone = ZoneInfo(snapshot["timezone"])
    sessions = {row["source_ordinal"]: row for row in conn.execute("""
        SELECT id, source_ordinal, title, starts_at FROM informs.session WHERE snapshot_id = %s
        """, scope)}
    presentations = {(row["source_ordinal"], row["presentation_order"]): row for row in conn.execute("""
        SELECT p.id, s.source_ordinal, p.presentation_order, p.title, p.abstract
        FROM informs.presentation p JOIN informs.session s ON s.id = p.session_id
        WHERE s.snapshot_id = %s
        """, scope)}

    session_rows = []
    event_ids = {}
    for entry in schedule:
        ordinal = int(entry["session_ordinal"])
        session = sessions[ordinal]
        if entry["title"] != session["title"] or ordinal in event_ids or entry["source_url"] != summary["source_schedule"]:
            raise ValueError(f"Invalid MiraSmart session mapping at source ordinal {ordinal}")
        event_id = int(entry["session_id"])
        event_ids[ordinal] = event_id
        topics = entry["additional_topics"].split(" | ") if entry["additional_topics"] else []
        session_rows.append((session["id"], event_id, topics, entry["source_url"]))
    if len(set(event_ids.values())) != len(sessions) or event_ids.keys() != sessions.keys():
        raise ValueError("MiraSmart session keys must match the PostgreSQL snapshot one to one")

    presentation_rows = []
    seen_keys = set()
    seen_details = set()
    for entry in details:
        ordinal, order = int(entry["session_ordinal"]), int(entry["presentation_order"])
        key = ordinal, order
        presentation = presentations[key]
        detail_id = int(entry["detail_id"])
        detail_url = f"{MIRASMART_ROOT}Itinerary/PresentationDetail.aspx?evdid={detail_id}"
        if (entry["comparison"] != "matched" or entry["title"] != presentation["title"]
                or int(entry["session_id"]) != event_ids[ordinal] or entry["source_url"] != detail_url
                or key in seen_keys or detail_id in seen_details):
            raise ValueError(f"Invalid MiraSmart presentation mapping at source key {key}")
        seen_keys.add(key)
        seen_details.add(detail_id)
        day = sessions[ordinal]["starts_at"].astimezone(zone).date()
        start, end = scheduled_times(entry["presentation_times"], day, zone)
        submission_id = int(entry["submission_ids"]) if entry["submission_ids"] else None
        enriched = None
        if detail_id == supplement["detail_id"]:
            original = presentation["abstract"]
            if supplement["source_url"] != detail_url or not original or sha256(original.encode()).hexdigest() != supplement["program_abstract_sha256"]:
                raise ValueError("The saved abstract supplement does not match its source presentation")
            enriched = supplemental_abstract(original, supplement["abstract"])
        presentation_rows.append((presentation["id"], detail_id, detail_url, start, end, submission_id,
                                  abstract_url(submission_id), entry["detail_registration_marker"] or None, enriched))
    if seen_keys != presentations.keys() or supplement["detail_id"] not in seen_details:
        raise ValueError("MiraSmart presentation keys must match the PostgreSQL snapshot one to one")
    return snapshot["id"], session_rows, presentation_rows


def upsert(conn, sessions, presentations):
    with conn.cursor() as cursor:
        cursor.executemany(SESSION_UPSERT, sessions)
        session_changes = cursor.rowcount
        cursor.executemany(PRESENTATION_UPSERT, presentations)
        return {"sessions": session_changes, "presentations": cursor.rowcount}


def verify(conn, snapshot_id, sessions, presentations):
    with conn.cursor(row_factory=tuple_row) as cursor:
        saved_sessions = cursor.execute("""
            SELECT m.session_id, m.event_id, m.secondary_topics, m.source_url
            FROM informs.mirasmart_session m JOIN informs.session s ON s.id = m.session_id
            WHERE s.snapshot_id = %s
            """, (snapshot_id,)).fetchall()
        saved_presentations = cursor.execute("""
            SELECT m.presentation_id, m.detail_id, m.detail_url, m.starts_at, m.ends_at, m.submission_id,
                   m.abstract_url, m.registration_marker, m.supplemental_abstract
            FROM informs.mirasmart_presentation m JOIN informs.presentation p ON p.id = m.presentation_id
            JOIN informs.session s ON s.id = p.session_id WHERE s.snapshot_id = %s
            """, (snapshot_id,)).fetchall()
    if sorted(saved_sessions) != sorted(sessions) or sorted(saved_presentations) != sorted(presentations):
        raise ValueError("Stored MiraSmart rows differ from the verified inputs")

    sessions_count = conn.execute("""
        SELECT count(*) AS session_ids, count(*) FILTER (WHERE cardinality(m.secondary_topics) > 0) AS sessions_with_secondary_topics,
               sum(cardinality(m.secondary_topics)) AS secondary_topic_assignments
        FROM informs.mirasmart_session m JOIN informs.session s ON s.id = m.session_id
        WHERE s.snapshot_id = %s
        """, (snapshot_id,)).fetchone()
    presentations_count = conn.execute("""
        SELECT count(v.mirasmart_detail_id) AS presentation_ids, count(v.presentation_starts_at) AS presentations_with_times,
               count(v.mirasmart_submission_id) AS submission_ids, count(v.abstract_url) AS abstract_links,
               count(v.registration_marker) AS not_registered, count(v.mirasmart_abstract) AS supplemental_abstracts,
               count(*) FILTER (WHERE v.presentation_starts_at = v.presentation_ends_at) AS zero_duration_times,
               count(*) FILTER (WHERE v.presentation_starts_at < s.starts_at OR v.presentation_ends_at > s.ends_at) AS times_outside_session
        FROM informs.presentation_with_mirasmart v JOIN informs.session s ON s.id = v.session_id
        WHERE v.snapshot_id = %s
        """, (snapshot_id,)).fetchone()
    plenary, = conn.execute("""
        SELECT v.title, v.mirasmart_detail_id, v.detail_url, v.abstract_url,
               length(v.program_abstract) AS original_characters, length(v.mirasmart_abstract) AS detail_characters,
               left(v.mirasmart_abstract, length(v.program_abstract)) = v.program_abstract AS original_is_prefix,
               v.abstract = v.mirasmart_abstract AS view_returns_detail_abstract
        FROM informs.presentation_with_mirasmart v WHERE v.snapshot_id = %s AND v.mirasmart_abstract IS NOT NULL
        """, (snapshot_id,)).fetchall()
    return {**sessions_count, **presentations_count, "plenary": plenary}


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    metadata, _ = read_snapshot(DEFAULT_MANIFEST)
    program_hash = metadata["sha256"]
    with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row) as conn:
        database = conn.execute("SELECT current_database() AS name").fetchone()["name"]
        conn.execute("SELECT pg_advisory_lock(hashtext('informs.program.sample'))")
        with conn.transaction():
            snapshot_id, sessions, presentations = prepare_rows(conn, program_hash)
            conn.execute((SQL_DIR / "mirasmart_metadata.sql").read_text("utf-8"))
            changes = upsert(conn, sessions, presentations)
            verify(conn, snapshot_id, sessions, presentations)
        with conn.transaction():
            replay = upsert(conn, sessions, presentations)
            if any(replay.values()):
                raise ValueError(f"Replaying MiraSmart metadata changed stored rows: {replay}")
        result = verify(conn, snapshot_id, sessions, presentations)
    print(json.dumps({"database": database, "program_sha256": program_hash, "changed_rows": changes,
                      "replay_changes": replay, **result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
