"""Co-author network of the INFORMS 2026 program: who presents with whom, and how many hops apart.

A page of the dashboard app:   python scripts/run_dashboard.py

Two people are linked when they are listed on the same program item. The program lists authors as
text, so app/program.py first decides which listings are one person: those of one name that share an
item, a co-author or an institution. A name it leaves in several groups is split into people when the
surname is common, and otherwise kept as one person marked as unconfirmed (docs/person_resolution.md).
Hops are a breadth-first search over the links. The database session is read-only.

The similar-abstracts option adds the program items whose abstracts are closest to the selected
person's. It reads the vectors scripts/build_abstract_embeddings.py writes; similarity joins program
items, never people, and is not a co-author link.

The question box at the top hands a question in words to the assistant of app/agent.py, telling it that
this page draws the co-author chains it finds. It is the only part that needs an Anthropic API key.

The track box draws everyone listed on one track's program items and the co-author links among them,
placed by a force-directed layout.
"""

from html import escape
from math import cos, pi, sin, sqrt
from pathlib import Path
import sys
import textwrap

import numpy as np
import pandas as pd
import psycopg
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.agent import api_key, verified_orcids  # noqa: E402
from app.hosted import own_database  # noqa: E402
from app.program import MENTIONS, closest, embeddings, spread  # noqa: E402
from app.views import INK, card, chain, diagram, people_and_links, show, symbol, work  # noqa: E402
from scripts.build_abstract_embeddings import MODEL  # noqa: E402
from src.informs_program.__main__ import database_url  # noqa: E402

LABELLED_COAUTHORS = 15
SIMILAR_ITEMS = 8
GRAVITY = 1.0  # how strongly the track layout pulls everyone to the middle
EXAMPLES = [
    "Who presents on electric vehicle routing, and how are they connected through co-authors?",
    "병원 일정 최적화를 발표하는 사람들은 공저로 서로 어떻게 연결되어 있나요?",
]

# Added to the assistant's instructions when the question is asked on this page.
HINT = """\
This question was asked on the co-author network page. Under your answer the page draws the people it is \
about and the co-author links among them: everyone you pass to coauthor_path, with the chains it returns, and \
the authors of the program items you cite. So answer through connections. Find the people the question is \
about: find_person for a name, and for a topic the authors of the presentations search_program returns. Then \
make one coauthor_path call from the person the question centres on, or else the first author of the best \
match, to the others. For a question about a single person, connect them to their most frequent co-authors. \
In the answer say who is connected to whom, in how many hops, through whom and through which shared program \
items, and who could not be reached. Cite only program items whose authors belong in the figure."""

TRACKS = """\
SELECT s.track, count(DISTINCT s.id) AS sessions, count(p.id) AS program_items
FROM informs.session s
JOIN informs.presentation p ON p.session_id = s.id
WHERE s.track IS NOT NULL
GROUP BY s.track
ORDER BY s.track"""

TRACK_ITEMS = """\
SELECT p.id AS presentation_id
FROM informs.presentation p
JOIN informs.session s ON s.id = p.session_id
WHERE s.track = %(track)s"""

# The page picks the items and their scores from the embeddings; SQL adds what the program says about them.
SIMILAR = """\
SELECT pick.rank, round(pick.similarity::numeric, 2) AS similarity, p.title AS similar_item,
       (SELECT string_agg(a.raw_name, '; ' ORDER BY a.author_order)
        FROM informs.presentation_author a WHERE a.presentation_id = p.id) AS authors,
       s.session_code, to_char(s.starts_at AT TIME ZONE c.timezone, 'Dy Mon DD HH24:MI') AS starts,
       own.title AS closest_to, own_session.session_code AS closest_to_session, pick.own_id, pick.similar_id
FROM unnest(%(similar)s::bigint[], %(own)s::bigint[], %(scores)s::float8[])
     WITH ORDINALITY AS pick(similar_id, own_id, similarity, rank)
JOIN informs.presentation p ON p.id = pick.similar_id
JOIN informs.session s ON s.id = p.session_id
JOIN informs.source_snapshot snap ON snap.id = s.snapshot_id
JOIN informs.conference c ON c.id = snap.conference_id
JOIN informs.presentation own ON own.id = pick.own_id
JOIN informs.session own_session ON own_session.id = own.session_id
ORDER BY pick.rank"""


def rings(start, closer, hops):
    """Start in the middle, co-authors on a ring around it, their co-authors fanned out behind them."""
    behind = {}
    for person, before in closer.items():
        if 0 < hops[person] <= 2:
            behind.setdefault(before, []).append(person)
    place = {start: (0.0, 0.0, "top center")}
    share = 2 * pi / sum(2 + len(behind.get(person, ())) for person in behind[start])
    angle = 0.0
    for person in behind[start]:
        fan = share * (2 + len(behind.get(person, ())))
        middle = angle + fan / 2
        place[person] = (cos(middle), sin(middle), "top center" if sin(middle) >= 0 else "bottom center")
        for index, farther in enumerate(behind.get(person, ())):
            turn = angle + fan * (index + 0.5) / len(behind[person])
            place[farther] = (2 * cos(turn), 2 * sin(turn), "top center")
        angle += fan
    return place


def neighbourhood(people, links, closer, hops, start, ink):
    """The selected person, their co-authors and the co-authors of those, plus how far the rest are."""
    coauthors = sum(1 for distance in hops.values() if distance == 1)
    st.subheader(start)
    st.caption(f"{people.affiliation[start]} · {coauthors} co-author{'s' if coauthors > 1 else ''} · "
               f"{len(closer) - 1:,} people reachable through co-authors, the farthest {max(hops.values())} "
               f"hop{'s' if max(hops.values()) > 1 else ''} away. "
               + ("Hover a dot for the name." if coauthors > LABELLED_COAUTHORS else "Hover an outer dot for the name."))
    if people.unconfirmed[start]:
        st.warning(f"{start} is listed with institutions that nothing joins ({people.listed_with[start]}) "
                   "and may be more than one person, so this map may mix their co-authors.")
    place = rings(start, closer, hops)
    labelled = 1 if coauthors <= LABELLED_COAUTHORS else 0
    points = pd.DataFrame({
        "x": [x for x, _, _ in place.values()], "y": [y for _, y, _ in place.values()],
        "level": [hops[person] for person in place],
        "label": [person if hops[person] <= labelled else "" for person in place],
        "hover": [card(people, person) + (f"<br>{hops[person]} hop{'s' if hops[person] > 1 else ''}" if hops[person] else "")
                  for person in place],
        "side": [side for _, _, side in place.values()],
        "symbol": [symbol(people, person) for person in place]})
    lines = [(place[person][:2], place[coauthor][:2])
             for person in place for coauthor in links[person] if coauthor in place and person < coauthor]
    reach = pd.Series(hops).value_counts().sort_index().iloc[1:].rename_axis("hops").reset_index(name="people")
    near = pd.DataFrame({
        "person": list(place), "affiliation": [people.affiliation[person] for person in place],
        "hops": [hops[person] for person in place], "reached_through": [closer[person] for person in place],
        "unconfirmed": [people.unconfirmed[person] for person in place]}).iloc[1:]
    chart, table, sql = st.tabs(["Chart", "Table", "SQL"])
    wide, narrow = chart.columns([4, 1], gap="large")
    wide.plotly_chart(diagram(points, lines, ["Selected person", "Co-author (1 hop)", "2 hops"], ink, 560, True),
                      width="stretch", config={"displayModeBar": False})
    narrow.caption("People by hops")
    narrow.dataframe(reach, hide_index=True, width="stretch", height="content")
    table.caption("People within two hops, as drawn.")
    table.dataframe(near, hide_index=True, width="stretch", height="content")
    sql.code(MENTIONS, language="sql", wrap_lines=True)
    sql.caption("People and links are built from these listings by app/program.py: listings of one name are one "
                "person when they share an item, a co-author or an institution (docs/person_resolution.md). "
                "Hops are a breadth-first search over the links, outward from the selected person.")


def similar_abstracts(query, listed, people, hops, start, ink):
    """The program items closest in abstract to the selected person's, and who is listed on them."""
    name = start
    st.subheader("Similar abstracts")
    found = embeddings(query)
    if found is None:
        st.info("This option needs abstract embeddings that match the current program data. Build them with "
                "`python scripts/build_abstract_embeddings.py` (needs torch and transformers), then reload.")
        return
    similar, own, scores = closest(*found, sorted(set(listed.presentation_id[listed.person == start])), SIMILAR_ITEMS)
    if not similar:
        st.info(f"{name} has no program item with a usable abstract, so there is nothing to compare.")
        return
    params = {"similar": similar, "own": own, "scores": scores}
    items = query(SIMILAR, params)
    on_item = listed[listed.presentation_id.isin(similar)].groupby("presentation_id").person.agg(set)
    items["nearest_author_hops"] = pd.array(
        [min((hops[person] for person in on_item[item] if person in hops), default=None) for item in items.similar_id],
        dtype="Int64")
    st.caption(f"The {len(items)} program items {name} is not listed on whose abstracts are closest to {name}'s, by "
               f"cosine similarity of `{MODEL}` embeddings of title and abstract. A score ranks text similarity; "
               "it is not a probability, and a dashed line is not a co-author link.")

    # One row per similar item, kept next to the others that are close to the same item of this person.
    placed = (items.assign(first=items.groupby("own_id")["rank"].transform("min"))
              .sort_values(["first", "rank"]).reset_index(drop=True))
    placed["y"] = -placed.index
    own = placed.groupby("own_id", sort=False).agg(y=("y", "mean"), title=("closest_to", "first"),
                                                   code=("closest_to_session", "first"))
    points = pd.concat([
        pd.DataFrame({"x": 0, "y": [placed.y.mean()], "level": 0, "label": name, "hover": card(people, start),
                      "side": "top center", "symbol": symbol(people, start)}),
        pd.DataFrame({"x": 1, "y": own.y, "level": 1, "label": own.code.fillna(""),
                      "hover": ["<b>" + escape(title) + "</b><br>Listed: " + name for title in own.title],
                      "side": "top center", "symbol": "square"}),
        pd.DataFrame({"x": 2, "y": placed.y, "level": 2,
                      "label": [f"  {row.similarity} · {escape(textwrap.shorten(row.similar_item, 64, placeholder='…'))}"
                                f"<br>  {escape(textwrap.shorten(row.authors, 80, placeholder='…'))}"
                                for row in placed.itertuples()],
                      "hover": [f"<b>{escape(row.similar_item)}</b><br>{escape(row.authors)}<br>"
                                f"{row.session_code or 'No session code'} · {row.starts}<br>"
                                f"Abstract similarity {row.similarity}"
                                for row in placed.itertuples()],
                      "side": "middle right", "symbol": "square"})])
    lines = [((0, placed.y.mean()), (1, y)) for y in own.y]
    dashed = [((1, own.y[row.own_id]), (2, row.y)) for row in placed.itertuples()]
    fig = diagram(points, lines, ["Selected person", "Their program item", "Similar item, not theirs"], ink,
                  90 + 52 * len(placed), False, dashed)
    fig.update_xaxes(range=[-1, 9])
    chart, table, sql = st.tabs(["Chart", "Table", "SQL"])
    chart.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    table.caption(f"nearest_author_hops: co-author hops from {name} to the closest listed author, "
                  "empty when no co-author path joins them.")
    table.dataframe(items[["rank", "similarity", "similar_item", "authors", "session_code", "starts",
                           "nearest_author_hops", "closest_to"]], hide_index=True, width="stretch", height="content")
    sql.code(SIMILAR, language="sql", wrap_lines=True)
    sql.json(params)
    sql.caption("Which items are similar is decided outside SQL: scripts/build_abstract_embeddings.py embeds every "
                "title and abstract, and this page ranks the cosine similarity of those vectors to the person's items.")


@st.cache_data(show_spinner="Laying out the track…")
def spring(count, pairs):
    """Where to draw people so that linked ones sit together (after Fruchterman and Reingold, 1991).

    A link pulls its two people together, everyone pushes everyone else away, and a pull to the middle keeps
    the separate groups in one picture. The moves shrink round by round until the picture settles.
    """
    spot = np.random.default_rng(0).uniform(-1, 1, (count, 2))
    a, b = np.array(pairs, dtype=int).reshape(-1, 2).T
    ideal = 1 / sqrt(count)  # the distance two linked people settle at
    for heat in np.linspace(0.1, 0.001, 150):
        gap = spot[:, None] - spot[None]
        far = np.maximum(np.hypot(gap[..., 0], gap[..., 1]), 1e-6)
        move = (gap * (ideal / far)[..., None] ** 2).sum(axis=1) - GRAVITY * spot
        tie = spot[a] - spot[b]
        pull = tie * (np.hypot(tie[:, 0], tie[:, 1]) / ideal)[:, None]
        np.add.at(move, a, -pull)
        np.add.at(move, b, pull)
        length = np.maximum(np.hypot(move[:, 0], move[:, 1]), 1e-9)
        spot += move * (np.minimum(length, heat) / length)[:, None]
    return spot


def track_network(query, listed, people, links, track, ink):
    """Everyone listed on a track's program items, and the co-author links among them."""
    params = {"track": track}
    here = listed[listed.presentation_id.isin(query(TRACK_ITEMS, params).presentation_id)]
    inside = sorted(set(here.person))
    number = {person: index for index, person in enumerate(inside)}
    within = {person: [coauthor for coauthor in links.get(person, ()) if coauthor in number] for person in inside}
    pairs = tuple((number[a], number[b]) for a in inside for b in within[a] if a < b)
    grouped, groups = set(), []
    for person in inside:
        if person not in grouped:
            groups.append(list(spread(person, within)))
            grouped.update(groups[-1])
    groups.sort(key=len, reverse=True)
    named = {max(group, key=lambda person: len(within[person]))
             for group in groups[:LABELLED_COAUTHORS] if len(group) > 1}

    def some(number, one, many=None):
        return f"{number:,} {one if number == 1 else many or one + 's'}"

    st.subheader(track)
    st.caption(f"{some(len(inside), 'person', 'people')} on {some(here.presentation_id.nunique(), 'program item')} · "
               f"{some(len(pairs), 'co-author link')} among them, on any program item · "
               f"{some(len(groups), 'separate group')}, the largest of {some(len(groups[0]), 'person', 'people')}. "
               "In each of the larger groups the person with the most co-authors is named; hover a dot for the "
               "others. Drag to zoom in, double-click to zoom out.")
    spot = spring(len(inside), pairs)
    points = pd.DataFrame({
        "x": spot[:, 0], "y": spot[:, 1], "level": [1 if person in named else 2 for person in inside],
        "label": [person if person in named else "" for person in inside],
        "hover": [card(people, person) + f"<br>{len(within[person])} co-author{'' if len(within[person]) == 1 else 's'} "
                  "in this track" for person in inside],
        "side": "top center", "symbol": [symbol(people, person) for person in inside]})
    fig = diagram(points, [(spot[a], spot[b]) for a, b in pairs],
                  ["", "Most co-authors in their group", "Other people"], ink, 640, True)
    fig.update_xaxes(fixedrange=False)
    fig.update_yaxes(fixedrange=False)
    fig.data = (*fig.data[:2], *reversed(fig.data[2:]))  # the named people last, so that the other dots do not cover the names
    fig.update_layout(legend_traceorder="reversed")
    chart, table, sql = st.tabs(["Chart", "Table", "SQL"])
    chart.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    table.caption("People listed on this track's program items.")
    table.dataframe(pd.DataFrame({
        "person": inside, "affiliation": [people.affiliation[person] for person in inside],
        "coauthors_in_track": [len(within[person]) for person in inside],
        "items_in_track": here.groupby("person").presentation_id.nunique()[inside].values,
        "unconfirmed": [people.unconfirmed[person] for person in inside],
    }).sort_values(["coauthors_in_track", "person"], ascending=[False, True]), hide_index=True, width="stretch")
    sql.code(TRACK_ITEMS, language="sql", wrap_lines=True)
    sql.json(params)
    sql.caption("The people are those app/program.py finds in the listings on these items, and the links are "
                "the co-author links of this page between them. The positions come from a force-directed layout "
                "computed by this page: links pull people together and everyone else is pushed apart, so position "
                "carries no other meaning.")


def main():
    st.set_page_config(page_title="INFORMS 2026 · Co-author network", layout="wide")
    ink = INK[st.context.theme.type or "light"]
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
        listed, people, links, largest = people_and_links(query(MENTIONS))
        split = people[people.split].name.nunique()

        st.title("INFORMS 2026 · Co-author network")
        st.caption("Two people are linked when they are listed on the same program item. Listings of one name count "
                   "as one person when they share an item, a co-author or an institution. A name that nothing joins "
                   f"is split into people, shown with their institution, when its surname is common ({split} names). "
                   f"A diamond marks a rarer name kept as one person without that evidence ({people.unconfirmed.sum()}).")
        for tile, (label, value) in zip(st.columns(5), [
                ("People", len(people)), ("Co-author links", sum(map(len, links.values())) // 2),
                ("Largest linked group", largest), ("Without a co-author", len(people) - len(links)),
                ("Shared names split", split)]):
            tile.metric(label, f"{value:,}", border=True)

        key, orcid = api_key(), verified_orcids(query, listed)
        with st.container(border=True):
            st.markdown("**Ask in words**")
            st.caption("Claude finds the people a question is about in the program data and draws the co-author "
                       "chains between them. To browse one person's co-authors yourself, use the selectors below.")
            request = st.chat_input(
                "Ask how people or topics are connected" if key
                else "Needs an Anthropic API key: set ANTHROPIC_API_KEY or save .local/anthropic-api-key",
                disabled=not key) or st.session_state.pop("network_ask", None)
            if request:
                st.session_state.network_run = work(key, conn, query, request, listed, people, links, orcid,
                                                    "network", HINT)
            if "network_run" in st.session_state:
                show(st.session_state.network_run, people, links, orcid, ink, "network_ask", listed)
                st.button("Clear answer", on_click=st.session_state.pop, args=("network_run",))
            elif key:
                for question in EXAMPLES:
                    st.button(question, on_click=st.session_state.update, kwargs={"network_ask": question})

        with st.container(border=True):
            st.markdown("**Browse a track**")
            tracks = query(TRACKS).set_index("track")
            track = st.selectbox(
                "Track", tracks.index, index=None, placeholder="Choose a track to see who presents with whom in it",
                format_func=lambda name: f"{name} · {tracks.program_items[name]} item"
                                         f"{'' if tracks.program_items[name] == 1 else 's'}",
                label_visibility="collapsed")
            if track:
                track_network(query, listed, people, links, track, ink)

        left, right = st.columns(2, gap="large")
        start = left.selectbox("Person", people.index, index=None, placeholder="Type a name")
        end = right.selectbox("Connect to (optional)", people.index, index=None, placeholder="Type a name")
        with_similar = st.toggle("Similar abstracts", help="Below the co-authors, also show the program items "
                                 "whose abstracts are closest to this person's.")
        if not start:
            st.info("Choose a person to see their co-authors. Add a second person to see how many hops apart they are.")
            st.stop()
        closer = spread(start, links)
        hops = {}
        for person, before in closer.items():
            hops[person] = 0 if before is None else hops[before] + 1
        if len(closer) == 1:
            st.info(f"{start} has no co-author in this program.")
        elif not end or end == start:
            neighbourhood(people, links, closer, hops, start, ink)
        elif end not in closer:
            st.warning(f"No co-author path connects {start} and {end} in this program.")
        else:
            chain(query, people, links, closer, start, end, ink)
        if with_similar:
            similar_abstracts(query, listed, people, hops, start, ink)


main()
