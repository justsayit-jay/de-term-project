"""Load a scoped sample in one transaction and read back the SQL evidence."""

from collections import defaultdict
from datetime import datetime
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from .parser import PARSER_VERSION


SQL_DIR = Path(__file__).resolve().parents[2] / "sql"


def save_row(conn, counts, table, key, values):
    """The caller holds the project advisory lock across both committed runs."""
    identifier = sql.Identifier(table)
    columns = sql.SQL(", ").join(map(sql.Identifier, values))
    where = sql.SQL(" AND ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in key)
    query = sql.SQL("SELECT id, {} FROM {} WHERE {}").format(columns, identifier, where)
    row = conn.execute(query, tuple(key.values())).fetchone()
    if row is None:
        data = key | values
        insert = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING id").format(
            identifier, sql.SQL(", ").join(map(sql.Identifier, data)),
            sql.SQL(", ").join(sql.Placeholder() for _ in data))
        row = conn.execute(insert, tuple(data.values())).fetchone()
        action = "inserted"
    elif any(row[k] != v for k, v in values.items()):
        assign = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in values)
        update = sql.SQL("UPDATE {} SET {} WHERE id = %s").format(identifier, assign)
        conn.execute(update, (*values.values(), row["id"]))
        action = "updated"
    else:
        action = "skipped"
    counts[table][action] += 1
    return row["id"]


def load_and_check(conn, meta, sessions, cases):
    """Run inside a transaction. Any failed fixture or count check aborts the batch."""
    for migration in ("schema_v1.sql", "schema_v2.sql"):
        conn.execute((SQL_DIR / migration).read_text("utf-8"))
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("CREATE TEMP TABLE sample_scope (session_id bigint PRIMARY KEY) ON COMMIT DROP")
    counts = defaultdict(lambda: dict(inserted=0, updated=0, skipped=0))
    cid = save_row(conn, counts, "conference", {"slug": "informs-annual-2026"},
                   {"name": "INFORMS Annual Meeting 2026", "timezone": "America/Los_Angeles"})
    snapshot_id = save_row(conn, counts, "source_snapshot", {"conference_id": cid, "sha256": meta["sha256"]},
                           {"filename": meta["filename"], "url": meta["url"], "byte_count": meta["bytes"],
                            "retrieved_at": datetime.fromisoformat(meta["retrieved_at_utc"])})
    for s in sessions:
        sid = save_row(conn, counts, "session", {"snapshot_id": snapshot_id, "source_ordinal": s.ordinal},
                       {"session_code": s.label, "title": s.title, "room": s.room, "session_type": s.kind,
                        "track": s.track, "slot_text": s.slot, "starts_at": s.starts_at, "ends_at": s.ends_at,
                        "moderators": s.moderators, "status": s.status, "status_marker": s.status_marker})
        conn.execute("INSERT INTO sample_scope VALUES (%s)", (sid,))
        for p in s.items:
            pid = save_row(conn, counts, "presentation", {"session_id": sid, "presentation_order": p.order},
                           {"title": p.title, "kind": p.kind, "status": p.status, "status_marker": p.status_marker,
                            "abstract": p.abstract, "raw_author_block": p.raw_authors})
            for order, a in enumerate(p.authors, 1):
                save_row(conn, counts, "presentation_author", {"presentation_id": pid, "author_order": order},
                         {"raw_name": a.name, "raw_affiliation": a.affiliation})

    conn.execute("""CREATE TEMP TABLE sample_expectation (
        case_number int PRIMARY KEY, session_label text, session_title text, item_order int,
        check_name text, expected_value text) ON COMMIT DROP""")
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO sample_expectation VALUES (%s,%s,%s,%s,%s,%s)", [
            (n, r["session_label"], r["session_title"], int(r["item_order"]) if r["item_order"] else None,
             r["check"], r["expected_value"]) for n, r in enumerate(cases, 1)])
    checks = conn.execute((SQL_DIR / "check_sample.sql").read_text("utf-8")).fetchall()
    if len(checks) != len(cases) or not all(row["passed"] for row in checks):
        raise ValueError(f"DB fixture mismatch: {[row for row in checks if not row['passed']]}")
    summary = conn.execute((SQL_DIR / "session_summary.sql").read_text("utf-8")).fetchall()
    identities = conn.execute((SQL_DIR / "row_identity.sql").read_text("utf-8")).fetchall()
    db_counts = defaultdict(int)
    for row in identities:
        db_counts[row["entity"]] += 1
    if db_counts != {table: sum(values.values()) for table, values in counts.items()}:
        raise ValueError("Stored row counts disagree with the parsed sample")
    run = conn.execute("""
        INSERT INTO ingestion_run (snapshot_id, parser_version, entity_counts) VALUES (%s,%s,%s)
        RETURNING id, executed_at""", (snapshot_id, PARSER_VERSION, Jsonb(dict(counts)))).fetchone()
    return run, counts, checks, summary, identities
