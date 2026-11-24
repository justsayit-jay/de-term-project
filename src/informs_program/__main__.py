import argparse
import csv
from datetime import datetime, timezone
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .load import load_and_check
from .full_load import check_full_counts, prepare_verification, verify_replay
from .mirasmart_detail import DETAIL_AFFILIATIONS, apply_verified_affiliations
from .parser import parse_program
from .snapshot import DEFAULT_MANIFEST, ROOT, read_snapshot


DEFAULT_CASES = ROOT / "tests/fixtures/parser_validation_samples.csv"
LOCAL_DATABASE_URL_FILE = ROOT / ".local/database-url"


def database_url():
    url = os.environ.get("DATABASE_URL", "")
    target_variables = ("PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGUSER", "PGSERVICE")
    if url or any(os.environ.get(name) for name in target_variables):
        return url
    try:
        return LOCAL_DATABASE_URL_FILE.read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        return ""


def read_sample(manifest, fixture, *, full=False):
    meta, source = read_snapshot(manifest)
    with fixture.open(encoding="utf-8", newline="") as stream:
        cases = list(csv.DictReader(stream))
    if not cases:
        raise ValueError("Empty validation fixture")
    selected = {(r["session_label"], r["session_title"]) for r in cases}
    sessions = parse_program(source, None if full else selected)
    with DETAIL_AFFILIATIONS.open(encoding="utf-8-sig", newline="") as stream:
        apply_verified_affiliations(meta["sha256"], sessions, csv.DictReader(stream))
    return meta, cases, sessions


def write_csv(path, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description="Load the INFORMS sample twice and verify the stored rows")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--reports", type=Path, default=ROOT / "reports")
    parser.add_argument("--full", action="store_true", help="expand the existing sample to its entire snapshot")
    args = parser.parse_args()
    meta, cases, sessions = read_sample(args.manifest, args.fixture, full=args.full)
    run_counts = []
    identities = None
    with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row) as conn:
        version = conn.execute("SHOW server_version").fetchone()["server_version"]
        conn.execute("SELECT pg_advisory_lock(hashtext('informs.program.sample'))")
        if args.full:
            before = prepare_verification(conn, meta, sessions, cases)
        for attempt in (1, 2):
            with conn.transaction():
                run, counts, checks, summary, rows = load_and_check(conn, meta, sessions, cases)
                if args.full:
                    check_full_counts(conn, counts)
                if attempt == 2:
                    if any(v["inserted"] or v["updated"] for v in counts.values()) or rows != identities:
                        raise ValueError("Replay changed a source key, internal ID or database row version")
                    if args.full:
                        verify_replay(conn)
                identities = rows
                for entity, stats in counts.items():
                    run_counts.append(dict(attempt=attempt, run_id=run["id"], executed_at=run["executed_at"],
                                           server_version=version, source_sha256=meta["sha256"], entity=entity,
                                           extracted=sum(stats.values()), **stats, rejected=0))
            if args.full and attempt == 1:
                conn.execute("CREATE TEMP TABLE first_load_rows AS TABLE full_snapshot_rows")
        if args.full:
            replay, sample = verify_replay(conn)
    report_root = args.reports / "full_load" if args.full else args.reports
    out = report_root / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    out.mkdir(parents=True)
    write_csv(out / "ingestion_runs.csv", run_counts)
    write_csv(out / "fixture_checks.csv", checks)
    write_csv(out / "session_summary.csv", summary)
    write_csv(out / "verified_row_ids.csv", identities)
    if args.full:
        write_csv(out / "sample_before.csv", before)
        write_csv(out / "sample_id_check.csv", sample)
        write_csv(out / "replay_check.csv", replay)
    print(f"PostgreSQL {version}: {len(checks)} SQL checks passed on both loads; "
          f"{len(identities)} IDs and row versions stable. Reports: {out}")


if __name__ == "__main__":
    main()
