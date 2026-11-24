"""Prepare a client-side full load for an already authenticated psql session."""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from src.informs_program.__main__ import DEFAULT_CASES, read_sample
from src.informs_program.parser import PARSER_VERSION
from src.informs_program.snapshot import DEFAULT_MANIFEST, ROOT


SQL = ROOT / "sql"
BASELINE = ROOT / "reports/20261121T180912367731Z/verified_row_ids.csv"


def write_rows(path, columns, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, quoting=csv.QUOTE_NOTNULL)
        writer.writerow(columns.split())
        writer.writerows(rows)


def quoted_path(path):
    return "'" + path.resolve().as_posix().replace("'", "''") + "'"


def merge(table, keys, fields, source):
    keys, fields = keys.split(), fields.split()
    columns = keys + fields
    names = ", ".join(columns)
    join = " AND ".join(f"t.{k} = s.{k}" for k in keys)
    old = ", ".join("t." + k for k in fields)
    new = ", ".join("s." + k for k in fields)
    updates = ", ".join(f"{k} = s.{k}" for k in fields)
    values = ", ".join("s." + k for k in columns)
    return f"""MERGE INTO informs.{table} AS t USING ({source}) AS s ON ({join})
WHEN MATCHED AND ROW({old}) IS DISTINCT FROM ROW({new}) THEN UPDATE SET {updates}
WHEN NOT MATCHED THEN INSERT ({names}) VALUES ({values});"""


def prepare(bundle, reports):
    meta, cases, sessions = read_sample(DEFAULT_MANIFEST, DEFAULT_CASES, full=True)
    bundle.mkdir(parents=True, exist_ok=False)
    reports.mkdir(parents=True, exist_ok=False)
    with BASELINE.open(encoding="utf-8-sig", newline="") as f:
        baseline = {int(r["source_key"]): int(r["id"]) for r in csv.DictReader(f) if r["entity"] == "session"}
    keys = {(r["session_label"], r["session_title"]) for r in cases}
    if set(baseline) != {s.ordinal for s in sessions if (s.label or "", s.title) in keys}:
        raise ValueError("The saved sample ID evidence does not match the parser fixture")

    write_rows(bundle / "sessions.csv", "source_ordinal session_code title room session_type track slot_text starts_at ends_at moderators status status_marker baseline_id",
               ((s.ordinal, s.label, s.title, s.room, s.kind, s.track, s.slot, s.starts_at.isoformat(),
                 s.ends_at.isoformat(), json.dumps(s.moderators, ensure_ascii=False), s.status, s.status_marker,
                 baseline.get(s.ordinal)) for s in sessions))
    write_rows(bundle / "items.csv", "source_ordinal presentation_order title kind status status_marker abstract raw_author_block",
               ((s.ordinal, i.order, i.title, i.kind, i.status, i.status_marker, i.abstract, i.raw_authors)
                for s in sessions for i in s.items))
    write_rows(bundle / "authors.csv", "source_ordinal presentation_order author_order raw_name raw_affiliation",
               ((s.ordinal, i.order, n, a.name, a.affiliation) for s in sessions for i in s.items
                for n, a in enumerate(i.authors, 1)))
    write_rows(bundle / "checks.csv", "case_number session_label session_title item_order check_name expected_value",
               ((n, r["session_label"], r["session_title"], r["item_order"] or None, r["check"], r["expected_value"])
                for n, r in enumerate(cases, 1)))

    session_join = """JOIN target_snapshot snap ON true
        JOIN informs.session s ON s.snapshot_id = snap.id AND s.source_ordinal = x.source_ordinal"""
    changes = [
        merge("session", "snapshot_id source_ordinal", "session_code title room session_type track slot_text starts_at ends_at moderators status status_marker",
              """SELECT snap.id AS snapshot_id, x.source_ordinal, x.session_code, x.title, x.room, x.session_type,
              x.track, x.slot_text, x.starts_at, x.ends_at, ARRAY(SELECT jsonb_array_elements_text(x.moderators)) AS moderators,
              x.status, x.status_marker FROM stage_sessions x CROSS JOIN target_snapshot snap"""),
        merge("presentation", "session_id presentation_order", "title kind status status_marker abstract raw_author_block",
              f"SELECT s.id AS session_id, x.* FROM stage_items x {session_join}"),
        merge("presentation_author", "presentation_id author_order", "raw_name raw_affiliation",
              f"""SELECT p.id AS presentation_id, x.* FROM stage_authors x {session_join}
              JOIN informs.presentation p ON p.session_id=s.id AND p.presentation_order=x.presentation_order"""),
    ]
    def query(name):
        return (SQL / (name + ".sql")).read_text("utf-8").strip().removesuffix(";")

    values = {"HASH": meta["sha256"], "VERSION": PARSER_VERSION, "MERGES": "\n".join(changes),
              "MIGRATION": query("schema_v2") + ";", "IDENTITIES": query("row_identity"),
              "REPLAY": query("verify_replay"), "SAMPLE_IDS": query("verify_sample_ids"),
              "CHECKS": query("check_sample"),
              "SESSIONS": len(sessions), "ITEMS": sum(len(s.items) for s in sessions),
              "AUTHORS": sum(len(i.authors) for s in sessions for i in s.items), "FIXTURES": len(cases)}
    for name in ("sessions", "items", "authors", "checks"):
        values["IN_" + name] = quoted_path(bundle / (name + ".csv"))
    for name in ("connection", "sample_before", "sample_id_check", "replay_check", "fixture_checks", "ingestion_runs", "complete"):
        values["OUT_" + name] = quoted_path(reports / (name + ".csv"))
    passes = []
    for attempt in (1, 2):
        sql = (SQL / "psql_full_pass.sql").read_text("utf8")
        passes.append(sql.replace("@ATTEMPT@", str(attempt)))
    source = (SQL / "psql_full_load.sql").read_text("utf8").replace("@FIRST_PASS@", passes[0]).replace("@SECOND_PASS@", passes[1])
    for name, value in values.items():
        source = source.replace("@" + name + "@", str(value))
    entry = bundle / "load.sql"
    entry.write_text(source, encoding="utf8")
    return entry


if __name__ == "__main__":
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    entry = prepare(ROOT / ".local" / ("psql_" + stamp), ROOT / "reports/full_load" / stamp)
    print("\\i " + quoted_path(entry))
