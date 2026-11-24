"""Load the reviewed INFORMS ORCID pilot into PostgreSQL and export its evidence."""

import argparse
from collections import Counter
import csv
from datetime import datetime
from hashlib import sha256
import json
import re
from urllib.parse import urlparse

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from lxml import html

from .__main__ import database_url
from .load import SQL_DIR
from .snapshot import DEFAULT_MANIFEST, ROOT, read_snapshot


SESSIONS = ("SA01", "SA15", "SA36")
BUNDLE = ROOT / "data/raw/orcid/informs_2026_orcid_pilot.json"
REPORTS = ROOT / "reports/orcid_pilot"
ORCID_API = "https://pub.orcid.org/v3.0"


def canonical_orcid(value):
    identifier = value.upper().removeprefix("HTTPS://ORCID.ORG/")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]", identifier):
        raise ValueError(f"Invalid ORCID iD: {value!r}")
    digits = identifier.replace("-", "")
    total = 0
    for digit in digits[:-1]:
        total = (total + int(digit)) * 2
    check = (12 - total % 11) % 11
    if digits[-1] != ("X" if check == 10 else str(check)):
        raise ValueError(f"Invalid ORCID checksum: {value!r}")
    return identifier


def publication_doi(external_ids):
    for entry in (external_ids or {}).get("external-id", []):
        if entry.get("external-id-type") != "doi" or entry.get("external-id-relationship") != "self":
            continue
        value = entry.get("external-id-value", "").strip().lower()
        doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value)
        if re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            return doi
    return None


def validate_decision(review):
    status = review["status"]
    identifier = review.get("orcid_id")
    candidates = [canonical_orcid(item) for item in review["candidate_orcids"]]
    if status not in {"verified", "candidate", "unresolved", "lookup_failed"} or (status == "verified") != bool(identifier):
        raise ValueError("Only a verified review may link to an ORCID iD")
    if status == "candidate" and not candidates:
        raise ValueError("A candidate review requires a candidate iD")
    if identifier:
        identifier = canonical_orcid(identifier)
        official = any(item["kind"] == "orcid_record" and item["url"] == f"https://orcid.org/{identifier}"
                       for item in review["evidence"])
        independent = any(item["kind"] in {"institution_profile", "publisher_record", "researcher_profile"}
                          and urlparse(item["url"]).scheme == "https"
                          and urlparse(item["url"]).hostname not in {None, "orcid.org", "pub.orcid.org"}
                          and item["note"].strip() for item in review["evidence"])
        if identifier not in candidates or not official or not independent:
            raise ValueError("A verified review requires ORCID and independent attribution evidence")
    return identifier


def date_parts(date):
    parts = [(date or {}).get(part) or {} for part in ("year", "month", "day")]
    return "-".join(part["value"] for part in parts if part.get("value")) or None


def work_title(value):
    node = html.fragment_fromstring(value, create_parent=True)
    for element in node.iter():
        if element.tag in {"p", "div", "br"}:
            element.tail = " " + (element.tail or "")
    return " ".join(node.text_content().split())


def extract_profile(data):
    name = data.get("name") or {}
    display_name = (name.get("credit-name") or {}).get("value") or " ".join(
        (name.get(field) or {}).get("value", "") for field in ("given-names", "family-name")).strip()
    affiliations = []
    for kind in ("education", "employment"):
        groups = (data.get(f"{kind}s") or {}).get("affiliation-group", [])
        for group in groups:
            for wrapper in group["summaries"]:
                item = wrapper[f"{kind}-summary"]
                org = item["organization"]
                identifier = org.get("disambiguated-organization") or {}
                ror = identifier.get("disambiguated-organization-identifier") if identifier.get("disambiguation-source") == "ROR" else None
                affiliations.append((kind, item["put-code"], org["name"], item.get("department-name"),
                                     item.get("role-title"), date_parts(item.get("start-date")),
                                     date_parts(item.get("end-date")), ror))
    works = []
    for group in (data.get("works") or {}).get("group", []):
        for item in group["work-summary"]:
            year = ((item.get("publication-date") or {}).get("year") or {}).get("value")
            works.append((item["put-code"], work_title(item["title"]["title"]["value"]), item.get("type"),
                          int(year) if year else None, publication_doi(item.get("external-ids"))))
    return display_name, affiliations, works


def pilot_authors(conn, source_hash, sessions=SESSIONS):
    return conn.execute("""
        SELECT a.id, s.source_ordinal, s.session_code, p.presentation_order, p.title, a.author_order,
               a.raw_name, a.raw_affiliation
        FROM informs.session s JOIN informs.source_snapshot sn ON sn.id = s.snapshot_id
        JOIN informs.conference c ON c.id = sn.conference_id
        JOIN informs.presentation p ON p.session_id = s.id
        JOIN informs.presentation_author a ON a.presentation_id = p.id
        WHERE c.slug = 'informs-annual-2026' AND sn.sha256 = %s AND s.session_code = ANY(%s)
        ORDER BY s.session_code, p.presentation_order, a.author_order
        """, (source_hash, list(sessions))).fetchall()


def author_key(row):
    return row["source_ordinal"], row["presentation_order"], row["author_order"]


def upsert(conn, table, keys, columns, rows):
    identifiers = lambda names: sql.SQL(", ").join(map(sql.Identifier, names))
    qualified = lambda alias: sql.SQL(", ").join(sql.Identifier(alias, column) for column in columns)
    statement = sql.SQL("INSERT INTO {} AS saved ({}) VALUES ({}) ON CONFLICT ({}) ").format(
        sql.Identifier("informs", table), identifiers(keys + columns),
        sql.SQL(", ").join(sql.Placeholder() for _ in keys + columns), identifiers(keys))
    if len(columns) == 1:
        statement += sql.SQL("DO UPDATE SET {} = {} WHERE {} IS DISTINCT FROM {}").format(
            identifiers(columns), qualified("excluded"), qualified("saved"), qualified("excluded"))
    else:
        statement += sql.SQL("DO UPDATE SET ({}) = ({}) WHERE ({}) IS DISTINCT FROM ({})").format(
            identifiers(columns), qualified("excluded"), qualified("saved"), qualified("excluded"))
    with conn.cursor() as cursor:
        cursor.executemany(statement, rows)
        return cursor.rowcount


def load_profile(conn, profile, display_name, changes):
    identifier = canonical_orcid(profile["orcid_id"])
    if profile["returned_orcid_id"] != identifier or profile["url"] != f"{ORCID_API}/{identifier}/record":
        raise ValueError(f"The ORCID record source does not match {identifier}")
    data = profile["data"]
    name, affiliations, works = extract_profile(data)
    changes["researcher"] += upsert(conn, "researcher", ("orcid_id",), ("display_name",), [(identifier, name or display_name)])
    rid = conn.execute("SELECT id FROM informs.researcher WHERE orcid_id = %s", (identifier,)).fetchone()["id"]
    observed = datetime.fromisoformat(profile["observed_at"])
    payload_hash = sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    latest = conn.execute("""
        SELECT observed_at, payload_sha256 FROM informs.orcid_sync_run
        WHERE researcher_id = %s AND status <> 'failed' ORDER BY observed_at DESC LIMIT 1
        """, (rid,)).fetchone()
    if latest and (latest["observed_at"] > observed or
                   (latest["observed_at"] == observed and latest["payload_sha256"] != payload_hash)):
        raise ValueError(f"The ORCID record input is stale or conflicting for {identifier}")
    changes["orcid_snapshot"] += conn.execute("""
        INSERT INTO informs.orcid_snapshot (researcher_id, payload_sha256, observed_at, source_url, payload)
        VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
        """, (rid, payload_hash, observed, profile["url"], Jsonb(data))).rowcount
    status = "new" if latest is None else "unchanged" if latest["payload_sha256"] == payload_hash else "changed"
    changes["orcid_sync_run"] += conn.execute("""
        INSERT INTO informs.orcid_sync_run (researcher_id, observed_at, status, payload_sha256)
        VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING
        """, (rid, observed, status, payload_hash)).rowcount
    changes["orcid_affiliation"] += upsert(conn, "orcid_affiliation", ("researcher_id", "kind", "put_code"),
        ("organization", "department", "role_title", "start_date", "end_date", "ror_id"),
        [(rid, *item) for item in affiliations])
    changes["orcid_work"] += upsert(conn, "orcid_work", ("researcher_id", "put_code"),
        ("title", "work_type", "publication_year", "doi"), [(rid, *item) for item in works])
    for kind in ("education", "employment"):
        changes["orcid_affiliation"] += conn.execute("""
            DELETE FROM informs.orcid_affiliation WHERE researcher_id = %s AND kind = %s AND NOT (put_code = ANY(%s))
            """, (rid, kind, [item[1] for item in affiliations if item[0] == kind])).rowcount
    changes["orcid_work"] += conn.execute("""
        DELETE FROM informs.orcid_work WHERE researcher_id = %s AND NOT (put_code = ANY(%s))
        """, (rid, [item[0] for item in works])).rowcount
    return rid


def apply_pilot(conn, source_hash, bundle):
    authors = {author_key(row): row for row in pilot_authors(conn, source_hash)}
    decisions = {author_key(row): row for row in bundle["reviews"]}
    if len(authors) != 39 or len(bundle["reviews"]) != len(decisions) or authors.keys() != decisions.keys():
        raise ValueError("Pilot review keys must cover exactly the 39 saved author rows")
    if any((row["raw_name"], row["raw_affiliation"], row["title"]) !=
           (decisions[key]["raw_name"], decisions[key]["raw_affiliation"], decisions[key]["title"])
           for key, row in authors.items()):
        raise ValueError("Pilot review evidence does not match the saved presentation or author")
    identifiers = {key: validate_decision(review) for key, review in decisions.items()}
    accepted = {value for value in identifiers.values() if value}
    if bundle["profiles"].keys() != accepted:
        raise ValueError("Only verified ORCID profiles belong in the pilot bundle")
    changes = Counter()
    researchers = {}
    for identifier, profile in bundle["profiles"].items():
        if profile["orcid_id"] != identifier:
            raise ValueError(f"ORCID profile key mismatch for {identifier}")
        name = next(decisions[key]["raw_name"] for key, value in identifiers.items() if value == identifier)
        researchers[identifier] = load_profile(conn, profile, name, changes)
    match_rows = []
    for key, entry in decisions.items():
        identifier = identifiers[key]
        evidence = Jsonb({"reason": entry["reason"], "sources": entry["evidence"], "searches": entry["searches"]})
        match_rows.append((authors[key]["id"], entry["status"], researchers.get(identifier),
                           "public_evidence" if identifier else None, entry["candidate_orcids"], evidence,
                           datetime.fromisoformat(entry["checked_at"])))
    changes["author_orcid_match"] = upsert(conn, "author_orcid_match", ("presentation_author_id",),
        ("status", "researcher_id", "verification_method", "candidate_orcids", "evidence", "checked_at"), match_rows)
    return changes


def readback(conn, source_hash):
    return conn.execute("""
        SELECT v.session_code, v.presentation_order, v.author_order, v.raw_name, v.raw_affiliation,
               v.match_status, v.orcid_id, v.verification_method, v.orcid_oauth_authenticated,
               v.candidate_orcids, v.evidence, v.checked_at
        FROM informs.presentation_author_with_orcid v
        JOIN informs.source_snapshot sn ON sn.id = v.snapshot_id
        JOIN informs.conference c ON c.id = sn.conference_id
        WHERE c.slug = 'informs-annual-2026' AND sn.sha256 = %s AND v.session_code = ANY(%s)
        ORDER BY v.session_code, v.presentation_order, v.author_order
        """, (source_hash, list(SESSIONS))).fetchall()


def write_report(rows, summary):
    REPORTS.mkdir(parents=True, exist_ok=True)
    with (REPORTS / "match_results.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*rows[0], "decision_reason", "source_urls", "search_urls"])
        writer.writeheader()
        for row in rows:
            evidence = row["evidence"]
            writer.writerow(row | {"candidate_orcids": " | ".join(row["candidate_orcids"]),
                                   "evidence": json.dumps(evidence, ensure_ascii=False),
                                   "decision_reason": evidence["reason"],
                                   "source_urls": " | ".join(item["url"] for item in evidence["sources"]),
                                   "search_urls": " | ".join(item["url"] for item in evidence["searches"])})
    (REPORTS / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    metadata, _ = read_snapshot(DEFAULT_MANIFEST)
    source_hash = metadata["sha256"]
    bundle = json.loads(BUNDLE.read_text("utf-8"))
    if bundle["program_sha256"] != source_hash:
        raise ValueError("ORCID pilot bundle belongs to a different program snapshot")
    with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('informs.program.sample'))")
        with conn.transaction():
            conn.execute((SQL_DIR / "orcid_pilot.sql").read_text("utf-8"))
            changed = apply_pilot(conn, source_hash, bundle)
        with conn.transaction():
            replay = apply_pilot(conn, source_hash, bundle)
            if any(replay.values()):
                raise ValueError(f"Repeating the same reviewed bundle changed rows: {replay}")
        rows = readback(conn, source_hash)
        expected = {(row["session_code"], row["presentation_order"], row["author_order"]):
                    (row["status"], row.get("orcid_id")) for row in bundle["reviews"]}
        actual = {(row["session_code"], row["presentation_order"], row["author_order"]):
                  (row["match_status"], row["orcid_id"]) for row in rows}
        if actual != expected:
            raise ValueError("PostgreSQL author links do not match the reviewed decisions")
        db = conn.execute("SELECT current_database() AS name").fetchone()["name"]
        counts = conn.execute("""
            SELECT (SELECT count(*) FROM informs.orcid_affiliation a JOIN informs.researcher r ON r.id = a.researcher_id
                    WHERE r.orcid_id = ANY(%s)) AS affiliations,
                   (SELECT count(*) FROM informs.orcid_work w JOIN informs.researcher r ON r.id = w.researcher_id
                    WHERE r.orcid_id = ANY(%s)) AS works
            """, (list(bundle["profiles"]), list(bundle["profiles"]))).fetchone()
    summary = {"database": db, "program_sha256": source_hash, "author_rows": len(rows),
               "statuses": dict(Counter(row["match_status"] for row in rows)),
               "sessions": {code: dict(Counter(row["match_status"] for row in rows if row["session_code"] == code))
                            for code in SESSIONS},
               "verified_researchers": len(bundle["profiles"]), **counts,
               "changed_rows": dict(changed), "replay_changes": dict(replay)}
    write_report(rows, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
