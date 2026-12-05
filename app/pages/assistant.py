"""Ask the INFORMS 2026 program in free text: Claude chooses tools, the program database answers them.

A page of the dashboard app:   python scripts/run_dashboard.py
Anthropic API key:             ANTHROPIC_API_KEY, or the file .local/anthropic-api-key

The model and its six tools are in app/agent.py. This page shows its answer, the people it names and the
co-author chains it found, and under them the sources, tool calls and SQL the answer rests on.
"""

from pathlib import Path
import sys

import pandas as pd
import psycopg
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.agent import CALLS, KEY_FILE, MODEL, api_key, verified_orcids  # noqa: E402
from app.hosted import own_database  # noqa: E402
from app.program import MENTIONS  # noqa: E402
from app.views import INK, people_and_links, show, work  # noqa: E402
from src.informs_program.__main__ import database_url  # noqa: E402

EXAMPLES = [
    "I work on robust optimization for healthcare scheduling. Which talks should I attend, and who should I meet?",
    "월요일에 들을 만한 전기차 충전·경로 최적화 발표를 추천해줘",
    "Which five tracks have the most presentations, and on which day is each busiest?",
]


def main():
    st.set_page_config(page_title="INFORMS 2026 · Ask the program", layout="wide")
    st.title("INFORMS 2026 · Ask the program")
    st.caption(f"`{MODEL}` chooses among six tools, up to {CALLS} calls a question: topic search, similar "
               "abstracts, people, co-author paths, earlier works from ORCID, and SQL it writes itself. "
               "It answers from what they return, and everything it used is listed under the answer.")
    ink = INK[st.context.theme.type or "light"]
    key = api_key()
    if not key:
        st.info(f"No Anthropic API key found. Set ANTHROPIC_API_KEY, or save the key as the only line of "
                f"`{KEY_FILE.relative_to(ROOT).as_posix()}` (that folder is not committed).")
        st.stop()
    request = st.chat_input("Ask about talks, people or the schedule") or st.session_state.pop("ask", None)
    own_database()
    try:
        conn = psycopg.connect(database_url(), autocommit=True, connect_timeout=5,
                               options="-c default_transaction_read_only=on")
    except psycopg.OperationalError as error:
        st.error(f"Could not connect to PostgreSQL: {error}")
        st.stop()

    def query(sql, params=None):
        cursor = conn.execute(sql, params)
        return pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])

    with conn:
        listed, people, links, _ = people_and_links(query(MENTIONS))
        orcid = verified_orcids(query, listed)
        if request:
            st.session_state.run = work(key, conn, query, request, listed, people, links, orcid, "assistant")
        if "run" not in st.session_state:
            st.caption("Try one of these")
            for number, question in enumerate(EXAMPLES):
                st.button(question, key=f"example-{number}", on_click=st.session_state.update, kwargs={"ask": question})
            st.stop()
        show(st.session_state.run, people, links, orcid, ink, "ask")


main()
