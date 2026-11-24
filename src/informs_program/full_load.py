"""SQL readback for expansion of an existing sample to the entire saved snapshot."""

from .load import SQL_DIR


def prepare_verification(conn, meta, sessions, cases):
    conn.execute("SET search_path TO informs, pg_temp")
    conn.execute("""CREATE TEMP TABLE target_snapshot AS
        SELECT snap.id FROM informs.source_snapshot snap
        JOIN informs.conference c ON c.id = snap.conference_id
        WHERE c.slug = 'informs-annual-2026' AND snap.sha256 = %s""", (meta["sha256"],))
    sample_keys = {(r["session_label"], r["session_title"]) for r in cases}
    expected = {s.ordinal: (s.label, s.title) for s in sessions if (s.label or "", s.title) in sample_keys}
    if len(expected) != len(sample_keys):
        raise ValueError("Original fixture must identify one source session per label and title")
    conn.execute("""CREATE TEMP TABLE original_sample AS
        SELECT s.source_ordinal, s.session_code, s.title, s.id FROM informs.session s
        JOIN target_snapshot snap ON snap.id = s.snapshot_id WHERE s.source_ordinal = ANY(%s)""",
                 (list(expected),))
    rows = conn.execute("SELECT * FROM original_sample ORDER BY source_ordinal").fetchall()
    if {r["source_ordinal"]: (r["session_code"], r["title"]) for r in rows} != expected:
        raise ValueError("Existing database does not contain the original sample for this HTML snapshot")
    # Scope the existing identity query to *every* session of the snapshot, including
    # any unexpected rows that the loader itself did not touch.
    identities = (SQL_DIR / "row_identity.sql").read_text("utf-8").strip().removesuffix(";")
    conn.execute(f"""CREATE TEMP VIEW full_snapshot_rows AS
        WITH sample_scope AS (SELECT s.id AS session_id FROM informs.session s
                             JOIN target_snapshot snap ON snap.id = s.snapshot_id)
        SELECT * FROM ({identities}) AS identities""")
    return rows


def check_full_counts(conn, counts):
    rows = conn.execute("SELECT entity, count(*) AS stored FROM full_snapshot_rows GROUP BY entity").fetchall()
    if {r["entity"]: r["stored"] for r in rows} != {k: sum(v.values()) for k, v in counts.items()}:
        raise ValueError("Snapshot-wide SQL counts differ from parsed entity counts")
    changed = conn.execute("""SELECT b.id FROM original_sample b LEFT JOIN full_snapshot_rows r
        ON r.entity = 'session' AND r.source_key = b.source_ordinal::text
        WHERE b.id IS DISTINCT FROM r.id""").fetchall()
    if changed:
        raise ValueError(f"Original sample IDs changed: {changed}")


def verify_replay(conn):
    replay = conn.execute((SQL_DIR / "verify_replay.sql").read_text("utf-8")).fetchall()
    sample = conn.execute((SQL_DIR / "verify_sample_ids.sql").read_text("utf-8")).fetchall()
    if any(r["inserted"] or r["updated"] or r["removed"] for r in replay):
        raise ValueError(f"Replay changed snapshot rows: {replay}")
    if not all(r["preserved"] for r in sample):
        raise ValueError(f"Replay changed original sample IDs: {sample}")
    return replay, sample
