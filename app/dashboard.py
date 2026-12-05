"""INFORMS 2026 pipeline dashboard: load volume, completeness, replay and ORCID review.

Local cluster:      python scripts/run_dashboard.py
Other PostgreSQL:   streamlit run app/dashboard.py   (same connection settings as the loaders)

Every figure is the result of the SQL in its SQL tab. The database session is read-only.
"""

from pathlib import Path
import sys

import pandas as pd
import plotly.graph_objects as go
import psycopg
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.hosted import own_database  # noqa: E402
from src.informs_program.__main__ import database_url  # noqa: E402

# Mark and label colors for Streamlit's light and dark themes.
INK = {
    "light": {"bar": "#257de0", "track": "#cce3fd", "text": "#191919", "muted": "#666666"},
    "dark": {"bar": "#338ced", "track": "#0e3d7e", "text": "#efefef", "muted": "#9c9c9c"},
}

SOURCE = """\
SELECT c.name AS conference, snap.filename, snap.sha256, snap.retrieved_at,
       (SELECT parser_version FROM informs.ingestion_run ORDER BY id DESC LIMIT 1) AS parser_version,
       (SELECT max(executed_at) FROM informs.ingestion_run) AS last_run
FROM informs.conference c
JOIN informs.source_snapshot snap ON snap.conference_id = c.id
ORDER BY snap.retrieved_at DESC
LIMIT 1"""

TABLES = [
    ("Program book", "conference"), ("Program book", "source_snapshot"), ("Program book", "session"),
    ("Program book", "presentation"), ("Program book", "presentation_author"),
    ("Program book", "ingestion_run"),
    ("MiraSmart detail", "mirasmart_session"), ("MiraSmart detail", "mirasmart_presentation"),
    ("ORCID", "author_orcid_match"), ("ORCID", "researcher"), ("ORCID", "orcid_snapshot"),
    ("ORCID", "orcid_affiliation"), ("ORCID", "orcid_work"), ("ORCID", "orcid_sync_run"),
]
TABLE_COUNTS = "\nUNION ALL\n".join(
    f"SELECT '{source}' AS source, '{table}' AS table_name, count(*) AS row_count FROM informs.{table}"
    for source, table in TABLES)

SESSION_TYPES = """\
SELECT s.session_type, count(DISTINCT s.id) AS sessions, count(p.id) AS program_items
FROM informs.session s
LEFT JOIN informs.presentation p ON p.session_id = s.id
GROUP BY s.session_type
ORDER BY program_items DESC"""

SESSION_DAYS = """\
SELECT (s.starts_at AT TIME ZONE c.timezone)::date AS conference_day,
       count(*) AS sessions, count(DISTINCT s.slot_text) AS time_slots
FROM informs.session s
JOIN informs.source_snapshot snap ON snap.id = s.snapshot_id
JOIN informs.conference c ON c.id = snap.conference_id
GROUP BY 1
ORDER BY 1"""

ITEM_STATUS = """\
SELECT kind,
       count(*) FILTER (WHERE status = 'unmarked') AS unmarked,
       count(*) FILTER (WHERE status = 'no_show') AS no_show,
       count(*) FILTER (WHERE status = 'cancelled') AS cancelled,
       count(*) FILTER (WHERE status = 'other') AS other,
       count(*) AS total
FROM informs.presentation
GROUP BY kind
ORDER BY total DESC"""

COMPLETENESS = """\
SELECT 'Presentation abstract' AS field,
       count(*) FILTER (WHERE btrim(coalesce(abstract, '')) <> '') AS filled, count(*) AS total
FROM informs.presentation
UNION ALL
SELECT 'Presentation time (MiraSmart)', count(mp.starts_at), count(*)
FROM informs.presentation p
LEFT JOIN informs.mirasmart_presentation mp ON mp.presentation_id = p.id
UNION ALL
SELECT 'Author affiliation', count(*) FILTER (WHERE btrim(coalesce(raw_affiliation, '')) <> ''), count(*)
FROM informs.presentation_author
UNION ALL
SELECT 'Session code', count(*) FILTER (WHERE btrim(coalesce(session_code, '')) <> ''), count(*)
FROM informs.session
UNION ALL
SELECT 'Session room', count(*) FILTER (WHERE btrim(coalesce(room, '')) <> ''), count(*)
FROM informs.session
UNION ALL
SELECT 'Session track', count(*) FILTER (WHERE btrim(coalesce(track, '')) <> ''), count(*)
FROM informs.session"""

MISSING_ABSTRACTS = """\
SELECT s.session_type, count(*) AS items_without_abstract
FROM informs.presentation p
JOIN informs.session s ON s.id = p.session_id
WHERE btrim(coalesce(p.abstract, '')) = ''
GROUP BY s.session_type
ORDER BY items_without_abstract DESC"""

RUNS = """\
SELECT r.id AS run_id, r.executed_at, r.parser_version,
       sum((e.value ->> 'inserted')::int) AS inserted,
       sum((e.value ->> 'updated')::int) AS updated,
       sum((e.value ->> 'skipped')::int) AS unchanged
FROM informs.ingestion_run r
CROSS JOIN LATERAL jsonb_each(r.entity_counts) AS e
GROUP BY r.id
ORDER BY r.id"""

ORCID_STATUS = """\
SELECT status, count(*) AS author_rows
FROM informs.author_orcid_match
GROUP BY status
ORDER BY author_rows DESC"""

ORCID_SYNC = """\
SELECT status, count(*) AS sync_runs, count(DISTINCT researcher_id) AS researchers,
       max(observed_at) AS last_observed
FROM informs.orcid_sync_run
GROUP BY status
ORDER BY sync_runs DESC"""


def percent(filled, total):
    """Two decimals, and never '100' while a row is still missing."""
    value = 100 * filled / total
    if filled < total:
        value = min(value, 99.99)
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def finish(fig, height, right=0):
    fig.update_layout(height=height, margin={"l": 0, "r": right, "t": 8, "b": 0}, showlegend=False)
    fig.update_xaxes(fixedrange=True)
    fig.update_yaxes(fixedrange=True)
    return fig


def ranked_bars(frame, label, value, ink, hover):
    fig = go.Figure(go.Bar(
        x=frame[value], y=frame[label], orientation="h",
        marker={"color": ink["bar"], "cornerradius": 4},
        text=[f"{number:,}" for number in frame[value]], textposition="outside",
        textfont={"color": ink["text"]}, cliponaxis=False,
        customdata=frame.drop(columns=[label, value]), hovertemplate=hover + "<extra></extra>",
    ))
    fig.update_layout(bargap=0.35)
    fig.update_xaxes(visible=False, range=[0, frame[value].max() * 1.12])
    fig.update_yaxes(autorange="reversed", ticksuffix="  ", tickfont={"color": ink["muted"]})
    return finish(fig, 28 * len(frame) + 24)


def columns(frame, label, value, ink, hover):
    fig = go.Figure(go.Bar(
        x=frame[label], y=frame[value], width=0.18,
        marker={"color": ink["bar"], "cornerradius": 4},
        text=[f"{number:,}" for number in frame[value]], textposition="outside",
        textfont={"color": ink["text"]}, cliponaxis=False,
        customdata=frame.drop(columns=[label, value]), hovertemplate=hover + "<extra></extra>",
    ))
    fig.update_xaxes(tickfont={"color": ink["muted"]})
    fig.update_yaxes(visible=False, range=[0, frame[value].max() * 1.15])
    return finish(fig, 280)


def meters(frame, ink):
    share = 100 * frame["filled"] / frame["total"]
    fig = go.Figure([
        go.Bar(x=[100] * len(frame), y=frame["field"], orientation="h", hoverinfo="skip",
               marker={"color": ink["track"], "cornerradius": 4}),
        go.Bar(x=share, y=frame["field"], orientation="h",
               marker={"color": ink["bar"], "cornerradius": 4},
               customdata=frame[["filled", "total"]],
               hovertemplate="%{y}<br>%{customdata[0]:,} of %{customdata[1]:,} filled<extra></extra>"),
    ])
    for row in frame.itertuples():
        fig.add_annotation(x=1, xref="paper", xanchor="left", xshift=10, y=row.field, showarrow=False,
                           text=f"{percent(row.filled, row.total)} · {row.filled:,} / {row.total:,}",
                           font={"color": ink["text"]})
    fig.update_layout(barmode="overlay", bargap=0.6)
    fig.update_xaxes(visible=False, range=[0, 100])
    fig.update_yaxes(autorange="reversed", ticksuffix="  ", tickfont={"color": ink["muted"]})
    return finish(fig, 32 * len(frame) + 24, right=190)


def panel(title, sql, frame, figure=None, caption=None):
    """One result three ways: the chart, the rows behind it, and the SQL that produced them."""
    st.subheader(title)
    if caption:
        st.caption(caption)
    tabs = st.tabs((["Chart"] if figure is not None else []) + ["Table", "SQL"])
    if figure is not None:
        tabs[0].plotly_chart(figure, width="stretch", key=title, config={"displayModeBar": False})
    numbers = {name: st.column_config.NumberColumn(format="localized")
               for name in frame.select_dtypes("number").columns}
    tabs[-2].dataframe(frame, hide_index=True, width="stretch", height="content", column_config=numbers)
    tabs[-1].code(sql, language="sql", wrap_lines=True)


def main():
    st.set_page_config(page_title="INFORMS 2026 · Pipeline dashboard", layout="wide")
    ink = INK[st.context.theme.type or "light"]
    own_database()
    try:
        conn = psycopg.connect(database_url(), autocommit=True, connect_timeout=5,
                               options="-c default_transaction_read_only=on")
    except psycopg.OperationalError as error:
        st.error(f"Could not connect to PostgreSQL: {error}")
        st.info("Run `python scripts/run_dashboard.py` for the local cluster, or set DATABASE_URL "
                "or the PG* variables the loaders use.")
        st.stop()

    def query(sql):
        cursor = conn.execute(sql)
        return pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])

    with conn:
        source = query(SOURCE).iloc[0]
        counts = query(TABLE_COUNTS)
        session_types = query(SESSION_TYPES)
        session_days = query(SESSION_DAYS)
        item_status = query(ITEM_STATUS)
        completeness = query(COMPLETENESS)
        missing_abstracts = query(MISSING_ABSTRACTS)
        runs = query(RUNS)
        orcid_status = query(ORCID_STATUS)
        orcid_sync = query(ORCID_SYNC)
    rows = counts.set_index("table_name")["row_count"]

    st.title("INFORMS 2026 · Pipeline dashboard")
    st.caption(f"{source.conference} · source `{source.filename}` · sha256 `{source.sha256[:12]}…` · "
               f"retrieved {source.retrieved_at:%Y-%m-%d %H:%M %Z} · parser `{source.parser_version}` · "
               f"last load {source.last_run:%Y-%m-%d %H:%M %Z}")
    for tile, (label, table) in zip(st.columns(4), [
            ("Sessions", "session"), ("Program items", "presentation"),
            ("Author mentions", "presentation_author"), ("ORCID-verified researchers", "researcher")]):
        tile.metric(label, f"{rows[table]:,}", border=True)

    left, right = st.columns(2, gap="large")
    with left:
        panel("Rows loaded per table", TABLE_COUNTS, counts)
    with right:
        panel("Program items by session type", SESSION_TYPES, session_types,
              ranked_bars(session_types, "session_type", "program_items", ink,
                          "%{y}<br>%{x:,} program items<br>%{customdata[0]:,} sessions"))
        session_days["day"] = [f"{day:%a %b} {day.day}" for day in session_days["conference_day"]]
        panel("Sessions per conference day", SESSION_DAYS,
              session_days[["conference_day", "sessions", "time_slots"]],
              columns(session_days[["day", "sessions", "time_slots"]], "day", "sessions", ink,
                      "%{x}<br>%{y:,} sessions<br>%{customdata[0]} time slots"),
              caption="Days in the conference time zone.")

    left, right = st.columns(2, gap="large")
    with left:
        gaps = ", ".join(f"{row.session_type} {row.items_without_abstract:,}"
                         for row in missing_abstracts.itertuples())
        panel("Field completeness", COMPLETENESS + "\n\n" + MISSING_ABSTRACTS,
              completeness.assign(share=[percent(row.filled, row.total) for row in completeness.itertuples()]),
              meters(completeness.sort_values("filled", key=lambda filled: filled / completeness["total"]), ink),
              caption=f"Items without an abstract, by session type: {gaps or 'none'}.")
    with right:
        panel("Item status by kind", ITEM_STATUS, item_status,
              caption="Status markers such as `***No Show***` and `***Late Cancellation***` read from item titles.")

    left, right = st.columns(2, gap="large")
    with left:
        latest = runs.iloc[-1]
        panel("Load replay", RUNS, runs,
              caption=f"Latest run #{latest.run_id}: {latest.inserted:,} inserted · {latest.updated:,} updated · "
                      f"{latest.unchanged:,} unchanged. Re-reading the same snapshot should insert and "
                      "update nothing.")
    with right:
        reviewed = rows["author_orcid_match"]
        panel("ORCID match review", ORCID_STATUS, orcid_status,
              ranked_bars(orcid_status, "status", "author_rows", ink, "%{y}<br>%{x:,} author rows"),
              caption=f"{reviewed:,} of {rows['presentation_author']:,} author mentions reviewed "
                      f"({percent(reviewed, rows['presentation_author'])}) · {rows['researcher']:,} researchers · "
                      f"{rows['orcid_work']:,} works · {rows['orcid_affiliation']:,} affiliations.")
        panel("ORCID record sync", ORCID_SYNC, orcid_sync,
              caption="Outcome of each ORCID record fetch: new, changed, unchanged or failed.")


main()
