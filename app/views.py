"""What the dashboard pages share on screen: the people of the program, resolved once, the co-author chains,
and a question put to the assistant with its answer.

The pages put the repository root on sys.path before importing this module.
"""

import json
from math import cos, pi, sin
import textwrap
from urllib.parse import quote_plus

import anthropic
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from app.agent import DAYS, VIEWS, answer, cited, record
from app.program import MENTIONS, coauthors, embeddings, resolve, spread
from src.informs_program.orcid_match import normalized

# One blue ramp, strongest for the selected person and lighter with each hop.
INK = {
    "light": {"hops": ["#0f4a96", "#257de0", "#84b9f3"], "surface": "#ffffff", "text": "#191919", "muted": "#666666"},
    "dark": {"hops": ["#b6d5f8", "#338ced", "#1757ac"], "surface": "#171614", "text": "#efefef", "muted": "#9c9c9c"},
}
SIZES = [20, 13, 9]
RINGS, AROUND = 3, 16  # an answer's people are drawn around one person up to this many rings, with up to this many
                       # branches around the circle, and as rows beyond: names would no longer fit

# The page knows which items each pair in the chain shares; SQL adds what the program says about them.
SHARED = """\
SELECT pair.step, pair.person, pair.coauthor, s.session_code, p.title
FROM unnest(%(steps)s::int[], %(people)s::text[], %(coauthors)s::text[], %(items)s::bigint[])
     AS pair(step, person, coauthor, presentation_id)
JOIN informs.presentation p ON p.id = pair.presentation_id
JOIN informs.session s ON s.id = p.session_id
ORDER BY pair.step, s.starts_at, p.presentation_order"""


@st.cache_data(show_spinner="Telling people apart…")
def people_and_links(mentions):
    """The listings with their person, the people, who is listed with whom, and the size of the largest linked group.

    Recomputed only when the listings change.
    """
    listed, people = resolve(mentions)
    links = coauthors(listed)
    grouped, largest = set(), 0
    for person in links:
        if person not in grouped:
            group = spread(person, links)
            grouped.update(group)
            largest = max(largest, len(group))
    return listed, people, links, largest


def diagram(points, lines, names, ink, height, square, dashed=()):
    """Dots over their links. points: x, y, level, label, hover, side, symbol; lines and dashed: pairs of (x, y)."""
    fig = go.Figure()
    for pairs, dash in ((lines, "solid"), (dashed, "dash")):
        fig.add_trace(go.Scatter(
            x=[x for start, end in pairs for x in (start[0], end[0], None)],
            y=[y for start, end in pairs for y in (start[1], end[1], None)],
            mode="lines", line={"color": ink["muted"], "width": 1, "dash": dash}, opacity=0.45,
            hoverinfo="skip", showlegend=False,
        ))
    # Circles first, so a level's legend key is a diamond only when every dot in it is one.
    for level, group in points.sort_values("symbol").groupby("level"):
        fig.add_trace(go.Scatter(
            x=group.x, y=group.y, mode="markers+text", name=names[level],
            marker={"color": ink["hops"][level], "size": SIZES[level], "opacity": 1, "symbol": group.symbol,
                    "line": {"color": ink["surface"], "width": 2}},
            text=group.label, textposition=group.side, textfont={"color": ink["text"]}, cliponaxis=False,
            hovertext=group.hover, hoverinfo="text",
        ))
    fig.update_layout(height=height, margin={"l": 0, "r": 0, "t": 8, "b": 0},
                      legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0,
                              "font": {"color": ink["muted"]}, "itemsizing": "constant"})
    fig.update_xaxes(visible=False, fixedrange=True)
    fig.update_yaxes(visible=False, fixedrange=True, scaleanchor="x" if square else None)
    return fig


def symbol(people, person):
    """A diamond for a name kept as one person although nothing joins the institutions it is listed with."""
    return "diamond" if people.unconfirmed[person] else "circle"


def card(people, person):
    return (f"<b>{person}</b><br>{people.affiliation[person]}"
            + (f"<br>Unconfirmed, may be more than one person. Listed with: {people.listed_with[person]}"
               if people.unconfirmed[person] else ""))


def chain(query, people, links, closer, start, end, ink):
    """The shortest chain of co-authors from start to end, with the program items behind each link."""
    path = [end]
    while closer[path[-1]] is not None:
        path.append(closer[path[-1]])
    path.reverse()
    steps = [(step, person, coauthor, item) for step, (person, coauthor) in enumerate(zip(path, path[1:]), 1)
             for item in links[person][coauthor]]
    params = dict(zip(("steps", "people", "coauthors", "items"), map(list, zip(*steps))))
    shared = query(SHARED, params)
    st.subheader(f"{path[0]} → {path[-1]}: {len(path) - 1} hop{'s' if len(path) > 2 else ''}")
    st.caption("One shortest chain of co-authors. Other chains of the same length may exist.")
    doubts = [person for person in path if people.unconfirmed[person]]
    if doubts:
        st.warning(f"{', '.join(doubts)} {'is' if len(doubts) == 1 else 'are each'} listed with institutions that "
                   "nothing joins and may be more than one person, so this chain may join different people.")
    points = pd.DataFrame({
        "x": 0, "y": [-step for step in range(len(path))],
        "level": [0 if person in (start, end) else 1 for person in path],
        "label": ["  " + person + " · " + textwrap.shorten(people.affiliation[person], 70, placeholder="…")
                  for person in path],
        "hover": [card(people, person) for person in path], "side": "middle right",
        "symbol": [symbol(people, person) for person in path]})
    lines = [((0, -step), (0, -step - 1)) for step in range(len(path) - 1)]
    fig = diagram(points, lines, ["Selected people", "People in between"], ink, 80 + 44 * len(path), False)
    fig.update_xaxes(range=[-0.2, 10])
    fig.update_layout(showlegend=len(path) > 2)
    chart, table, sql = st.tabs(["Chart", "Table", "SQL"])
    chart.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    table.caption("Program items each pair in the chain shares.")
    table.dataframe(shared, hide_index=True, width="stretch", height="content")
    sql.code(SHARED, language="sql", wrap_lines=True)
    sql.json(params)
    sql.caption("The chain itself is a breadth-first search over the co-author links, which app/program.py "
                "builds from these listings after deciding which of them are one person:")
    sql.code(MENTIONS, language="sql", wrap_lines=True)


def connections(people, links, chains, named, ink):
    """The people an answer is about and the co-author links among them, as one figure.

    Everyone comes after the person they are reached through: along the chains the assistant found, and from
    the people on them to the other people named. Up to RINGS steps deep and AROUND branches wide that is drawn
    as rings around the person the first chain starts from. A longer chain or more branches would leave no room
    for the names, so those are drawn as rows instead: each person under the one before them and a step to the
    right.
    """
    before = {}  # person -> the person they are reached through; None starts a group
    for path in chains:
        before.setdefault(path[0], None)
        for person, coauthor in zip(path, path[1:]):
            before.setdefault(coauthor, person)
    starts, wanted = {path[0] for path in chains}, {path[-1] for path in chains} | set(named)

    def hang(queue):
        """The people named who are not placed yet go under the first person placed who is their co-author."""
        for person in queue:
            for coauthor in links.get(person, {}):
                if coauthor in wanted and coauthor not in before:
                    before[coauthor] = person
                    queue.append(coauthor)

    hang(list(before))
    for person in named:
        if person not in before:
            before[person] = None
            hang([person])
    if not before:
        return
    after = {}
    for person, above in before.items():
        after.setdefault(above, []).append(person)

    def depth(person):
        """How many people deep the branches after a person go, the person included."""
        return 1 + max(map(depth, after.get(person, ())), default=0)

    def leaves(person):
        """How many branches after a person end: the room they need on a ring."""
        return sum(map(leaves, after.get(person, ()))) or 1

    roots = after[None]
    centre = roots[0] if chains or len(roots) == 1 else None  # several groups and no chain: nobody is in the middle
    apart = roots[1:] if centre else []
    inner = depth(centre) - 1
    rings = inner + max(map(depth, apart), default=0)
    joined = sorted((a, b) for a in before for b in links.get(a, {}) if b in before and a < b)
    x, y, side = {}, {}, {}
    ringed = rings <= RINGS and leaves(centre) + sum(map(leaves, apart)) <= AROUND
    if ringed:
        def fan(group, low, high):
            """Each (person, ring) of the group gets a share of the turn from low to high and sits in the middle
            of it; the people after them divide that share one ring further out."""
            whole, room = high - low, sum(leaves(person) for person, _ in group)
            for person, ring in group:
                turn = whole * leaves(person) / room
                angle = low + turn / 2
                x[person], y[person] = ring * cos(angle), ring * sin(angle)
                # A name points outward, above or below only where there is room for that; it sits beside the
                # line when the line goes on to more people.
                beside = (abs(cos(angle)) < 0.85 if person in after
                          else abs(cos(angle)) >= 0.3 or abs(turn) < 0.6)
                side[person] = (("middle right" if cos(angle) >= 0 else "middle left") if beside
                                else "top center" if sin(angle) >= 0 else "bottom center")
                fan([(coauthor, ring + 1) for coauthor in after.get(person, ())], low, low + turn)
                low += turn

        if centre:
            x[centre], y[centre], side[centre] = 0.0, 0.0, "top center"
        # Clockwise from the top: the people after the middle on the first ring, the other groups beyond its rings.
        fan([(person, 1) for person in after.get(centre, ())] + [(root, inner + 1) for root in apart],
            pi / 2, -3 * pi / 2)
        labels = [textwrap.shorten(person, 30, placeholder="…") for person in x]  # the institution is in the hover
        lines = [((x[a], y[a]), (x[b], y[b])) for a, b in joined]
        across = [min(x.values()) - 0.45, max(x.values()) + 0.45]
        down = [min(y.values()) - 0.45, max(y.values()) + 0.45]
        height = round(190 + 80 * (down[1] - down[0]))
        how = (("The person the first chain starts from is in the middle, and each" if chains else "Each")
               + " person is one ring further out than the person they are reached through"
               + ("; a chain the assistant looked up is one shortest chain, and others of that length may exist."
                  if chains else "."))
    else:
        def put(person, hop):
            x[person], y[person], side[person] = hop, -len(y), "middle right"
            for coauthor in after.get(person, ()):
                put(coauthor, hop + 1)

        for person in roots:
            put(person, 0)
        labels = ["  " + person + " · " + textwrap.shorten(people.affiliation[person], 60, placeholder="…")
                  for person in x]
        lines = []
        for person, under in after.items():  # down from a person, then across to each person under them
            if person is not None:
                lines.append(((x[person], y[person]), (x[person], y[under[-1]])))
                lines += [((x[person], y[coauthor]), (x[coauthor], y[coauthor])) for coauthor in under]
        for a, b in joined:  # a link between two people not drawn one under the other bows to the left, clear of the dots
            if before[a] != b and before[b] != a:
                bow = min(0.8, 0.2 * abs(y[a] - y[b]))
                bend = [(x[a] + (x[b] - x[a]) * step / 8 - bow * sin(pi * step / 8), y[a] + (y[b] - y[a]) * step / 8)
                        for step in range(9)]
                lines += zip(bend, bend[1:])
        across, down, height = [-0.5, max(24, max(x.values()) + 12)], [0.4 - len(x), 0.6], 90 + 30 * len(x)
        how = ("Each person is drawn under the one they are reached through, a step to the right for every hop, so "
               "a chain the assistant looked up runs down like a staircase; it is one shortest chain, and others of "
               "that length may exist.")
    points = pd.DataFrame({
        "x": list(x.values()), "y": list(y.values()),
        "level": [0 if person in starts else 1 if person in wanted else 2 for person in x],
        "label": labels, "hover": [card(people, person) for person in x], "side": list(side.values()),
        "symbol": [symbol(people, person) for person in x]})
    fig = diagram(points, lines, ["Start of a chain", "Asked about or on a cited item", "In between"], ink,
                  height, ringed)
    fig.update_xaxes(range=across)
    fig.update_yaxes(range=down)
    st.markdown("**People in this answer and the co-author links among them**")
    st.caption("A line joins two people listed on the same program item. " + how + " Groups with no line between "
               "them may still be connected through people who are not shown."
               + (" A diamond marks a name that may be more than one person."
                  if any(people.unconfirmed[person] for person in x) else ""))
    chart, table = st.tabs(["Chart", "Table"])
    chart.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    table.caption("The links drawn.")
    table.dataframe(pd.DataFrame([(a, b, len(links[a][b])) for a, b in joined],
                                 columns=["person", "coauthor", "shared_program_items"]),
                    hide_index=True, width="stretch", height="content")


def work(key, conn, query, request, listed, people, links, orcid, page, hint=""):
    """Put one question to the assistant, showing the tools it calls while it works, and log it."""
    working = st.empty()
    with working.container():
        st.chat_message("user").write(request)
        with st.status("Choosing tools…", expanded=True) as status:
            run = answer(
                anthropic.Anthropic(api_key=key), conn, request, query(DAYS).conference_day,
                listed, people, links, orcid, embeddings(query),
                lambda step: status.write(f"`{step['tool']}` " + textwrap.shorten(
                    json.dumps(step["input"], ensure_ascii=False), 140, placeholder="…")), hint)
    working.empty()
    record(run, page)
    return run


def show(run, people, links, orcid, ink, ask, listed=None):
    """A question and its answer, then what the answer rests on.

    A follow-up button leaves its question in st.session_state[ask]. The figure draws the people the co-author
    lookups were about and, when listed is given, also the people on the program items the answer cites.
    """
    st.chat_message("user").write(run["request"])
    reply, steps = run["reply"], run["steps"]
    used, unknown = cited(run)
    with st.chat_message("assistant"):
        st.caption((" → ".join(f"`{step['tool']}`" for step in steps) or "No tool call")
                   + f" · {run['seconds']} s · {run['tokens']['input']:,} tokens in, {run['tokens']['output']:,} out")
        if run["error"]:
            st.error(run["error"])
        if reply:
            st.markdown(reply["answer"])
            if unknown:
                st.warning(f"The answer cites {', '.join(unknown)}, which no tool returned. Check those statements.")
        entries = reply["people"] if reply else []
        for column, entry in zip(st.columns(max(len(entries), 3)), entries):
            # The model was asked for the name as a tool wrote it; a name printed in the program is accepted too.
            same = people.index[people.name == normalized(entry["name"])]
            person = entry["name"] if entry["name"] in people.index else same[0] if len(same) == 1 else None
            with column.container(border=True):
                st.markdown(f"**{entry['name']}**")
                st.caption(people.affiliation[person] if person else "Not matched to one person in the program data.")
                st.write(entry["why"])
                st.markdown(" · ".join(
                    ([f"[ORCID](https://orcid.org/{orcid[person][0]})"] if person in orcid else [])
                    + ["[Search Google Scholar](https://scholar.google.com/citations?view_op=search_authors&mauthors="
                       + quote_plus(entry["name"]) + ")"]))
        named = list(run["asked"])
        if listed is not None:  # items a co-author lookup returned are left out: they would add everyone else on them
            items = [source["presentation_id"] for source in run["sources"]
                     if source["no"] in used and source["found_by"] != "coauthor_path"]
            named += list(listed.person[listed.presentation_id.isin(items)])
        connections(people, links, run["chains"], named, ink)
        if reply and reply["follow_ups"]:
            st.caption("Ask next")
            for number, question in enumerate(reply["follow_ups"]):
                st.button(question, key=f"{ask}-{number}", on_click=st.session_state.update, kwargs={ask: question})

    sources, calls, sql = st.tabs([f"Sources ({len(run['sources'])})", f"Tool calls ({len(steps)})", "SQL"])
    sources.caption("Program items the tools returned, numbered as the answer cites them.")
    if run["sources"]:
        table = pd.DataFrame(run["sources"]).drop(columns=["presentation_id", "abstract"])
        table.insert(1, "cited", table.no.isin(used))
        sources.dataframe(table, hide_index=True, width="stretch")
    for number, step in enumerate(steps, 1):
        title = " · ".join(filter(None, [f"{number}. {step['tool']}", step.get("label"),
                                         "failed" if step["error"] else "1 row" if len(step["rows"]) == 1
                                         else f"{len(step['rows'])} rows"]))
        with calls.expander(f"{title} · {step['seconds']} s"):
            st.json(step["input"])
            st.caption(step["error"] or step["note"])
            if step["rows"]:
                st.dataframe(pd.DataFrame(step["rows"]).astype(object), hide_index=True, width="stretch")
        if step["tool"] == "run_sql":
            sql.markdown(f"**{title}**, written by the model")
            sql.code(step["input"]["sql"], language="sql", wrap_lines=True)
        elif step["sql"]:
            sql.markdown(f"**{title}**")
        for text, params in step["sql"]:
            sql.code(text, language="sql", wrap_lines=True)
            sql.json(params, expanded=False)
    if any(step["tool"] == "run_sql" for step in steps):
        sql.caption("A query the model writes runs as the body of this statement, in a read-only transaction, "
                    "as a role that can only read, with a five-second limit:")
        sql.code(VIEWS, language="sql", wrap_lines=True)
