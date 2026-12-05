"""Run with python -m streamlit run app.py from the project root."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
import re
from urllib.parse import quote

import psycopg
import streamlit as st

from src.informs_program.profile_ui import profile_for_search, select_card_contact, show_profile
from src.informs_program.profiles import InvalidProfile, UnknownProfile
from src.informs_program.recommendations import TOPIC_ALIASES, Evidence, ProgramNotLoaded, ResearcherPick, SessionPick, recommend


def markdown_text(value: str) -> str:
    return re.sub(r"([\\`*_\[\]<>#$~|])", r"\\\1", value)


def source_link(label: str, url: str) -> str:
    target = quote(url, safe=":/?#[]@!$&'()*+,;=%-._~")
    return f"[{label}](<{target}>)"


def highlighted(text: str, proofs: Sequence[Evidence]) -> str:
    spans = sorted((p.match_start, p.match_start + len(p.matched_text)) for p in proofs)
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    parts, previous = [], 0
    for start, end in merged:
        parts.extend((markdown_text(text[previous:start]), "**" + markdown_text(text[start:end]) + "**"))
        previous = end
    parts.append(markdown_text(text[previous:]))
    return "".join(parts)


def show_evidence(proofs: tuple[Evidence, ...]) -> None:
    by_source = defaultdict(list)
    for proof in proofs:
        by_source[proof.kind, proof.session_ordinal, proof.presentation_order, proof.put_code, proof.url].append(proof)
    for entries in by_source.values():
        first = entries[0]
        source = "ORCID work" if first.kind == "orcid_work" else "Presentation"
        if first.field == "session_title":
            source = "Conference session"
        titles = [e for e in entries if e.field in ("title", "session_title")]
        topics = " · ".join(e.topic for e in titles)
        st.caption(f"{source} title · {topics}" if titles else source)
        st.markdown(source_link(highlighted(first.title, titles), first.url))
        for e in entries:
            if e.field == "abstract":
                st.caption(f"Abstract match · {e.topic}")
                st.markdown("> " + " ".join(highlighted(e.excerpt, [e]).split()))


def show_session(pick: SessionPick) -> None:
    session = pick.session
    start = datetime.fromisoformat(session.starts_at)
    end = datetime.fromisoformat(session.ends_at)
    end_format = "%H:%M" if start.date() == end.date() else "%b %d, %H:%M"
    with st.container(border=True, gap="small"):
        code = session.code or "No session code listed"
        st.caption(f"Rank {pick.rank} · {code} · {pick.matching_presentations}/{pick.eligible_presentations} presentations match")
        st.subheader(session.title, anchor=False)
        st.caption(f"{start:%b %d, %H:%M}–{end.strftime(end_format)} · {session.room or 'Room not listed'}")
        show_evidence(pick.evidence)


def show_researcher(pick: ResearcherPick, *, known: bool) -> None:
    with st.container(border=True, gap="small"):
        session_label = pick.session.code or f"Session {pick.session.source_ordinal}"
        st.caption(f"Rank {pick.rank} · {pick.affiliation or 'Affiliation not listed in the program'} · {session_label}")
        st.subheader(pick.name, anchor=False)
        show_evidence(pick.evidence)
        if not any(proof.url == pick.program_url for proof in pick.evidence):
            st.caption(f"Conference presentation by this author · {pick.session.code or pick.session.title}")
            st.markdown(source_link(markdown_text(pick.program_title), pick.program_url))
        if pick.orcid_id:
            st.markdown(source_link("ORCID profile", "https://orcid.org/" + pick.orcid_id))
        st.button("Already in your profile" if known else "I know this researcher",
                  key="known_" + pick.author_key, disabled=known, on_click=select_card_contact,
                  args=(pick.author_key, pick.name), help="Remove a saved contact in My profile." if known else
                  "Save this program author to your profile.")


def main() -> None:
    st.set_page_config(page_title="Session and researcher recommendations · INFORMS 2026", layout="centered")
    st.html("<style>h1, h3 {overflow-wrap: anywhere; text-wrap: balance}</style>")
    st.caption("INFORMS Annual Meeting 2026 · San Francisco")
    view = st.radio("Workspace", ("Search", "My profile"), horizontal=True, key="workspace_view",
                    label_visibility="collapsed")
    if view == "My profile":
        show_profile()
        return
    st.title("Find sessions and researchers")
    state = st.session_state
    if "interests" not in state:
        state.interests = state.get("last_search", "manufacturing")
    with st.form("interest_search", border=False):
        left, right = st.columns([5, 1.2], vertical_alignment="bottom")
        with left:
            raw = st.text_input("Research interests", key="interests", max_chars=200,
                                placeholder="e.g. scheduling, supply chain",
                                help="Suggested topics include " + ", ".join(TOPIC_ALIASES) + ".")
        with right:
            st.form_submit_button("Search", key="find", type="primary", width="stretch")
    state.last_search = raw
    st.caption("Separate interests with commas. You can also search for a phrase such as auction design.")

    try:
        profile, added_name = profile_for_search()
    except (InvalidProfile, UnknownProfile) as exc:
        st.error(str(exc))
        return
    except psycopg.Error:
        st.error("Could not access the profile. Check the PostgreSQL connection and try again.")
        return
    known_authors = profile.data.known_author_keys if profile else ()
    collaborators = bool(profile and profile.data.goal == "collaborators")
    try:
        result = recommend(raw, excluded_author_keys=known_authors) if collaborators else recommend(raw)
    except ProgramNotLoaded:
        st.error("The connected database has no INFORMS 2026 program snapshot. Select the database that contains the restored backup.")
        return
    except psycopg.Error:
        st.error("Could not read the conference program. Check the PostgreSQL connection and confirm that the backup has been restored, then search again.")
        return
    if not result.interests:
        st.info("Enter at least one research interest.")
        return

    st.markdown("**Searched interests** · " + " · ".join(markdown_text(term) for term in result.interests))
    people_label = f"Researchers ({len(result.researchers)})"
    sessions, people = st.tabs([f"Sessions ({len(result.sessions)})", people_label],
                               default=people_label if added_name else None)
    with sessions:
        st.caption(f"{result.session_candidates:,} of {result.eligible_sessions:,} eligible sessions matched · Times are local to San Francisco.")
        if result.sessions:
            if len(result.sessions) < 5:
                st.info("Try a broader interest to find more sessions.")
            for pick in result.sessions:
                show_session(pick)
        else:
            st.info("No presentations matched your interests. Try a different phrase or a broader topic.")
    with people:
        if added_name:
            st.success(f"{markdown_text(added_name)} is in your known researchers.")
        if collaborators:
            st.caption("Find new collaborators · Your known researchers are excluded.")
        st.caption(f"{result.researcher_candidates:,} of {result.eligible_researchers:,} eligible program author entries matched.",
                   help="Based on credited program appearances. A person can have separate entries when the source provides insufficient identity evidence.")
        if result.researchers:
            if len(result.researchers) < 5:
                st.info("Try a broader interest to find more program authors.")
            for pick in result.researchers:
                show_researcher(pick, known=pick.author_key in known_authors)
        else:
            message = ("No new collaborators matched your interests." if collaborators else
                       "No program authors matched your interests.")
            st.info(message + " Try another topic.")


if __name__ == "__main__":
    main()
