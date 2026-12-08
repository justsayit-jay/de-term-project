"""Tell the program what you are looking for: Claude asks, the profile is stored, the program is ranked for it.

A page of the dashboard app:   python scripts/run_dashboard.py
Anthropic API key:             ANTHROPIC_API_KEY, or the file .local/anthropic-api-key (only a new interview needs it)

The interview, the table and the ranking are in app/attendee.py and sql/attendee_profile.sql. A stored profile,
the evaluation profiles of scripts/evaluate_recommendations.py among them, opens again without the model.
"""

from pathlib import Path
import sys
import textwrap

import anthropic
import pandas as pd
import psycopg
from pydantic import ValidationError
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.agent import FOUND, ITEMS, KEY_FILE, MODEL, api_key  # noqa: E402
from app.attendee import MATCHES, OPENING, PROFILES, QUESTIONS, interview, prepare, recommend, save  # noqa: E402
from app.hosted import own_database  # noqa: E402
from app.program import MENTIONS, embeddings  # noqa: E402
from app.views import people_and_links  # noqa: E402
from src.informs_program.__main__ import database_url  # noqa: E402

SHOWN = 10  # presentations a profile is shown
PEOPLE = 8


@st.cache_resource(show_spinner="Preparing the profile table…")
def prepared(url):
    """attendee.profile exists and holds the evaluation profiles. Done once per app process."""
    prepare(url)
    return True


def ask(url):
    """One interview: the questions so far, the box for the next answer, and the profile stored at its end."""
    key = api_key()
    if not key:
        st.info(f"A new interview needs an Anthropic API key. Set ANTHROPIC_API_KEY, or save the key as the only "
                f"line of `{KEY_FILE.relative_to(ROOT).as_posix()}` (that folder is not committed). The stored "
                "profiles above open without it.")
        return
    st.caption("Your answers are stored with the profile, so leave out your name and other personal details.")
    asked = st.session_state.setdefault("asked", [[OPENING, None]])
    said = st.chat_input("Your answer")
    if said:
        asked[-1][1] = said
        try:
            with st.spinner("Reading your answer…"):
                turn = interview(anthropic.Anthropic(api_key=key), asked, last=len(asked) >= QUESTIONS)
        except (anthropic.APIError, ValidationError, ValueError) as error:
            asked[-1][1] = None
            st.error(f"The interview could not go on: {error} Answer again to retry.")
        else:
            if turn.question:
                asked.append([turn.question, None])
            else:
                st.session_state.open = save(url, turn, asked)
                del st.session_state["asked"]
                st.rerun()
    for question, reply in asked:
        st.chat_message("assistant").write(question)
        if reply:
            st.chat_message("user").write(reply)


def show(query, profile):
    """A stored profile, the presentations ranked for it and the people on them."""
    st.markdown(f"**{profile.summary}**")
    st.markdown("Keywords: " + " · ".join(f"`{keyword}`" for keyword in profile.keywords))
    with st.expander("The interview this profile was drawn from"):
        for turn in profile.answers:
            st.chat_message("assistant").write(turn["question"])
            st.chat_message("user").write(turn["answer"])
        st.caption(f"Stored as `attendee.profile` #{profile.name} ({profile.source}) on "
                   f"{profile.created_at:%Y-%m-%d %H:%M %Z}; summary and keywords by `{profile.model}`.")
    found, close, scores = recommend(query, embeddings(query), list(profile.keywords), SHOWN)
    ids = close or found.presentation_id.tolist()[:SHOWN]
    if not ids:
        st.info("No presentation holds any of these keywords. Start a new interview with other terms.")
        return
    items = query(ITEMS, {"ids": ids})
    listed, people, _, _ = people_and_links(query(MENTIONS))
    talks, who, sql = st.tabs([f"Presentations ({len(items)})", "People", "SQL"])

    talks.caption((f"Ranked by how close each abstract is to the {len(found)} presentations the keywords found, taken "
                   "together: cosine similarity of sentence embeddings, no model call." if close
                   else "Abstract similarity is not built on this installation, so this is the keyword search's own "
                        "order.") + " keywords_held lists the keywords of the profile a presentation holds itself.")
    held = dict(zip(found.presentation_id, found.matched))
    table = items.drop(columns=["presentation_id", "session_title", "status", "abstract"])
    table.insert(0, "rank", range(1, len(table) + 1))
    table.insert(1, "keywords_held", items.presentation_id.map(lambda item: ", ".join(held.get(item, []))))
    if close:
        table.insert(1, "similarity", [round(score, 2) for score in scores])
    talks.dataframe(table, hide_index=True, width="stretch", height="content")

    who.caption("People listed on the presentations above: those on the most of them first, then by the best rank.")
    on = listed[listed.presentation_id.isin(ids)]
    table = (on.assign(rank=on.presentation_id.map({item: number for number, item in enumerate(ids, 1)}))
             .groupby("person").agg(recommended_items=("presentation_id", "nunique"), best_rank=("rank", "min"))
             .sort_values(["recommended_items", "best_rank"], ascending=[False, True]).head(PEOPLE).reset_index())
    table.insert(1, "affiliation", table.person.map(people.affiliation))
    who.dataframe(table, hide_index=True, width="stretch", height="content")

    sql.markdown("**The stored profiles**")
    sql.code(PROFILES, language="sql", wrap_lines=True)
    sql.markdown("**The keyword search**: a keyword that few presentations hold counts more")
    sql.code(MATCHES, language="sql", wrap_lines=True)
    sql.json({"keywords": list(profile.keywords), "limit": FOUND}, expanded=False)
    sql.caption("The ranking itself is not SQL: app/program.py (toward) averages the abstract vectors of the "
                "presentations found and orders every abstract by its cosine similarity to that mean.")
    sql.markdown("**What the program says about the ranked presentations**")
    sql.code(ITEMS, language="sql", wrap_lines=True)
    sql.json({"ids": ids}, expanded=False)


def main():
    st.set_page_config(page_title="INFORMS 2026 · Your profile", layout="wide")
    st.title("INFORMS 2026 · Your profile")
    st.caption(f"`{MODEL}` asks up to {QUESTIONS} questions about what you want to find and writes your answers as "
               "search keywords, stored in `attendee.profile`. Ranking the program for a profile uses no model: "
               "the keywords find presentations by full-text search, the rarer keywords counting more, and every "
               "abstract is then ranked by how close it is to those.")
    own_database()
    url = database_url()
    try:
        prepared(url)
        conn = psycopg.connect(url, autocommit=True, connect_timeout=5,
                               options="-c default_transaction_read_only=on")
    except psycopg.Error as error:
        st.error(f"Could not open PostgreSQL for profiles: {error}")
        st.stop()

    def query(sql, params=None):
        cursor = conn.execute(sql, params)
        return pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])

    with conn:
        saved = query(PROFILES).set_index("id")
        ids = saved.index.tolist()
        if st.session_state.get("open") in ids:  # the profile an interview has just stored
            st.session_state.profile = st.session_state.pop("open")
        chosen = st.selectbox(  # 0, which no stored profile has as its id, stands for a new interview
            "Profile", [0, *ids], key="profile",
            format_func=lambda number: "New interview" if not number else (
                f"#{number} · {saved.label[number] if saved.source[number] == 'evaluation' else 'interview'} · "
                + textwrap.shorten(saved.summary[number], 90, placeholder="…")))
        if not chosen:
            ask(url)
        else:
            show(query, saved.loc[chosen])


main()
