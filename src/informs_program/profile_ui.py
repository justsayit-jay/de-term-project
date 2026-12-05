"""Edit a private research profile using official program topics and credited authors."""

import psycopg
import streamlit as st

from .__main__ import database_url
from .mirasmart_detail import MIRASMART_ROOT
from .program_authors import ProgramAuthor, authors_by_keys, is_local_key, search_program_authors
from .program_topics import MAX_SUPPORTING_TOPICS, PROGRAM_TOPICS, canonical_program_topic
from .profiles import (
    GOALS, InvalidProfile, ProfileConflict, ProfileData, SavedProfile, UnknownProfile,
    load_profile, mark_researcher_known, meeting_options, new_return_code, save_profile,
)
from .recommendations import ProgramNotLoaded


KNOWN_DRAFT = "profile_draft_known"


def open_database():
    return psycopg.connect(database_url(), connect_timeout=5, autocommit=True)


def select_card_contact(author_key: str, name: str) -> None:
    state = st.session_state
    if state.get("profile_access"):
        state.contact_to_save = (author_key, name)
        state.workspace_view = "Search"
    else:
        state.contact_to_confirm = (author_key, name)
        state.workspace_view = "My profile"


def profile_for_search() -> tuple[SavedProfile | None, str | None]:
    """Read the active profile or commit a confirmed card and return its display name."""
    state = st.session_state
    state.pop(KNOWN_DRAFT, None)
    state.pop("contact_to_confirm", None)
    selected = state.pop("contact_to_save", None)
    code = state.get("profile_access")
    if not code:
        return None, None
    with open_database() as conn:
        saved = mark_researcher_known(conn, code, selected[0]) if selected else load_profile(conn, code)
    if saved != state.get("profile_saved"):
        state.profile_saved = saved
        state.profile_generation = state.get("profile_generation", 0) + 1
    return saved, selected[1] if selected else None


def _activate(code: str | None, saved: SavedProfile | None, *, show_code: bool = False,
              notice: str = "", warning: bool = False):
    state = st.session_state
    state.profile_access = code
    state.profile_saved = saved
    state.profile_show_code = show_code
    state.profile_notice = notice
    state.profile_warning = warning
    state.pop(KNOWN_DRAFT, None)
    state.pop("profile_pending_code", None)
    if code is None:
        state.pop("contact_to_confirm", None)
        state.pop("contact_to_save", None)
        state.pop("last_search", None)
    # A fresh set of widget keys discards the previous person's draft and form defaults.
    state.profile_generation = state.get("profile_generation", 0) + 1
    st.rerun()


def _contact_choice(person: ProgramAuthor | None, author_key: str, chosen: list[str], prefix: str, *, saved: bool):
    action = "remove" if saved else "add"
    key = f"{prefix}{action}_{author_key}"
    label = person.label if person else "Researcher unavailable · Affiliation not listed"
    with st.popover(label, key=key + "_details", type="secondary" if saved else "tertiary"):
        if person:
            st.text(person.presentation_context)
            st.link_button("Open program presentation", person.url, key=key + "_source", type="tertiary")
        updated = [k for k in chosen if k != author_key] if saved else [*chosen, author_key]
        st.button("Remove researcher" if saved else "Add to known researchers", key=key,
                  disabled=not saved and author_key in chosen, on_click=st.session_state.update,
                  args=({KNOWN_DRAFT: updated},))


def _known_researchers(conn, prefix: str, saved_keys: tuple[str, ...]) -> list[str]:
    state = st.session_state
    page_key = prefix + "page"
    chosen = state.setdefault(KNOWN_DRAFT, list(saved_keys))
    authors = authors_by_keys(conn, chosen, current_only=False)
    st.markdown("**Researchers I already know**")
    if chosen:
        with st.container(horizontal=True):
            for key in chosen:
                _contact_choice(authors.get(key), key, chosen, prefix, saved=True)
    else:
        st.caption("No researchers added.")
    with st.expander("Add a researcher"):
        query = st.text_input("Name or affiliation", key=prefix + "query", max_chars=200,
                              on_change=state.update, args=({page_key: 0},),
                              placeholder="e.g. Yang Li or Montclair State University")
        if query.strip():
            page = state.get(page_key, 0)
            size = 5
            found = search_program_authors(conn, query, limit=size + 1, offset=page * size)
            if not found:
                st.caption("No program authors matched this name or affiliation.")
            else:
                choices = found[:size]
                st.caption(f"Results {page * size + 1}–{page * size + len(choices)}")
                for person in choices:
                    _contact_choice(person, person.author_key, chosen, prefix, saved=False)
                if page or len(found) > size:
                    left, right = st.columns(2)
                    left.button("Previous results", disabled=page == 0, key=prefix + "previous",
                                on_click=state.update, args=({page_key: page - 1},))
                    right.button("Next results", disabled=len(found) <= size, key=prefix + "next",
                                 on_click=state.update, args=({page_key: page + 1},))
    return chosen


def _interest_fields(prefix: str, data: ProfileData) -> tuple[str, tuple[str, ...]]:
    previous_main = canonical_program_topic(data.main_interest)
    if data.main_interest and not previous_main:
        st.text(f"Previous main interest · {data.main_interest}")
        st.caption("Choose an INFORMS topic to replace this interest when you save.")
    primary = st.selectbox("Main interest", PROGRAM_TOPICS,
                           index=PROGRAM_TOPICS.index(previous_main) if previous_main else None,
                           key=prefix + "main_topic", required=True, placeholder="Choose one INFORMS topic",
                           help=f"Choose one topic from the [INFORMS 2026 program]({MIRASMART_ROOT}Itinerary/EventsAAG.aspx).")

    resolved = [canonical_program_topic(label) for label in data.supporting_interests]
    defaults = list(dict.fromkeys(topic for topic in resolved if topic and topic != previous_main))
    if None in resolved or len(defaults) > MAX_SUPPORTING_TOPICS:
        st.text("Previous additional interests · " + " · ".join(data.supporting_interests))
        st.caption("Saving replaces these previous interests with the program topics selected below.")
    if len(defaults) > MAX_SUPPORTING_TOPICS:
        defaults = []
    support_key = prefix + "supporting_topics"
    state = st.session_state
    if support_key not in state:
        state[support_key] = [topic for topic in defaults if topic != primary]
    elif primary in state[support_key]:
        state[support_key] = [topic for topic in state[support_key] if topic != primary]
    supporting = st.multiselect("Also interested in", [t for t in PROGRAM_TOPICS if t != primary],
                                key=support_key, max_selections=MAX_SUPPORTING_TOPICS,
                                placeholder="Choose up to three additional INFORMS topics")
    return primary or "", tuple(supporting)


def _form(conn):
    state = st.session_state
    code = state.get("profile_access")
    saved = state.get("profile_saved")
    prefix = f"profile_{state.get('profile_generation', 0)}_"
    if not saved:
        with st.expander("Returning attendee?"):
            with st.form(prefix + "open", clear_on_submit=True):
                entered = st.text_input("Private return code", type="password", autocomplete="off")
                if st.form_submit_button("Open saved profile"):
                    try:
                        reopened = load_profile(conn, entered)
                    except UnknownProfile as exc:
                        st.error(str(exc))
                    else:
                        _activate(entered.strip(), reopened, notice="Profile opened.")

    options = meeting_options(conn)
    data = saved.data if saved else ProfileData(main_interest="")
    days = sorted(set(options.days).union(data.attendance_days))
    with st.container(border=True):
        st.subheader("Research profile")
        statement = st.text_area("My research", value=data.research_statement, key=prefix + "statement",
                                 placeholder="e.g. I study predictive maintenance in manufacturing.")
        primary, supporting = _interest_fields(prefix, data)
        known = _known_researchers(conn, prefix, data.known_author_keys)
        st.subheader("My INFORMS 2026 visit")
        goal = st.radio("Goal for this meeting", options=list(GOALS), index=list(GOALS).index(data.goal),
                        format_func=GOALS.__getitem__, key=prefix + "goal", horizontal=True)
        selected = st.multiselect("Days I can attend", options=days, default=data.attendance_days,
                                  format_func=lambda d: d.strftime("%a, %b %d") + (
                                      "" if d in options.days else " · outside the current program"),
                                  key=prefix + "days", help="San Francisco local dates. Leave empty for all program days.")
        submitted = st.button("Save changes" if saved else "Save profile", type="primary", key=prefix + "save")
    if submitted:
        if not code:
            if "profile_pending_code" not in state:
                state.profile_pending_code = new_return_code()
            code = state.profile_pending_code
        draft = ProfileData(main_interest=primary, nickname=data.nickname, research_statement=statement,
                            supporting_interests=supporting, known_orcids=tuple(k for k in known if not is_local_key(k)),
                            known_program_keys=tuple(k for k in known if is_local_key(k)),
                            goal=goal, attendance_days=tuple(selected))
        try:
            result = save_profile(conn, code, draft, expected_revision=saved.revision if saved else None)
        except (InvalidProfile, ProfileConflict) as exc:
            st.error(str(exc))
        else:
            _activate(code, result, show_code=saved is None or state.get("profile_show_code", False),
                      notice="Profile saved." if saved is None else "Changes saved.")


def show_profile():
    st.title("My profile")
    state = st.session_state
    notice_area = st.empty()
    if notice := state.pop("profile_notice", ""):
        if state.pop("profile_warning", False):
            notice_area.warning(notice)
        else:
            notice_area.success(notice)
    reload_requested = False
    if state.get("profile_saved"):
        with st.container():
            if state.get("profile_show_code"):
                st.info("Keep your private return code somewhere safe. Anyone with it can reopen and edit this profile.")
                st.code(state.profile_access, language=None)
                if st.button("Hide return code"):
                    state.profile_show_code = False
                    st.rerun()
        left, right = st.columns(2)
        reload_requested = left.button("Reload saved profile")
        if right.button("Close profile"):
            _activate(None, None, notice="Profile closed on this device.")
    if pending := state.get("contact_to_confirm"):
        author_key, name = pending
        if state.get("profile_access"):
            st.button(f"Add {name} and return to researchers", key="confirm_card_contact",
                      on_click=select_card_contact, args=(author_key, name))
        else:
            st.info(f"Open or create your profile to add {name} to your known researchers.")
    try:
        with open_database() as conn:
            if reload_requested:
                _activate(state.profile_access, load_profile(conn, state.profile_access), notice="Latest profile loaded.")
            _form(conn)
    except UnknownProfile:
        _activate(None, None, warning=True, notice="The saved profile is unavailable in the connected database.")
    except ProgramNotLoaded:
        st.error("Load the INFORMS 2026 program to select attendance days and researchers.")
    except psycopg.errors.UndefinedTable:
        st.error("Profile storage needs setup. Apply the profile schema to the restored program database.")
    except psycopg.Error:
        st.error("Could not access profile storage. Check the PostgreSQL connection and try again.")
