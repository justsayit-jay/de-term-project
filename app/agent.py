"""The assistant behind the dashboard's question boxes: Claude chooses tools, the program database answers them.

Anthropic API key:   ANTHROPIC_API_KEY, or the file .local/anthropic-api-key

The model is offered six tools and decides which to call: full-text search of titles and abstracts,
presentations with similar abstracts, people and their co-authors, the co-author chains from one person to
others, earlier works from ORCID, and a read-only SQL query that it writes itself. It answers from what the
tools returned, citing program items by number, names people worth meeting and proposes three follow-up
questions. Every question is appended to .local/assistant-log.jsonl with the tool calls behind its answer.

The pages put the repository root on sys.path before importing this module.
"""

from datetime import datetime
import functools
import inspect
import json
import os
from pathlib import Path
import re
import textwrap
import time

import anthropic
from anthropic import beta_tool
from anthropic.lib.tools import ToolError
import pandas as pd
import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, ValidationError

from app.program import closest, spread
from src.informs_program.orcid_match import normalized

ROOT = Path(__file__).resolve().parents[1]
MODEL = "claude-haiku-5-5"
KEY_FILE = ROOT / ".local/anthropic-api-key"
LOG = ROOT / ".local/assistant-log.jsonl"
CALLS = 6  # tool calls one question may spend
FOUND = 12  # presentations one search returns
SIMILAR_ITEMS = 8
PEOPLE = 5  # people one name lookup describes, and program items described for each
REACHED = 8  # people one co-author lookup reaches
WORKS_SHOWN = 15
ROWS = 50  # rows a query written by the model may return
ABSTRACT = 600  # characters of an abstract the model reads
DAYS = """\
SELECT DISTINCT (s.starts_at AT TIME ZONE c.timezone)::date AS conference_day
FROM informs.session s
JOIN informs.source_snapshot snap ON snap.id = s.snapshot_id
JOIN informs.conference c ON c.id = snap.conference_id
ORDER BY conference_day"""

# A presentation matches on any keyword and ranks by how many it holds, title above abstract.
SEARCH = """\
SELECT p.presentation_id, round(ts_rank_cd(d.vector, q.query)::numeric, 2) AS score
FROM informs.presentation_with_mirasmart p
JOIN informs.session s ON s.id = p.session_id
JOIN informs.source_snapshot snap ON snap.id = s.snapshot_id
JOIN informs.conference c ON c.id = snap.conference_id
CROSS JOIN websearch_to_tsquery('english', %(terms)s) AS q(query)
CROSS JOIN LATERAL (SELECT setweight(to_tsvector('english', p.title), 'A')
                           || setweight(to_tsvector('english', coalesce(p.abstract, '')), 'B') AS vector) AS d
WHERE d.vector @@ q.query
  AND p.program_status NOT IN ('no_show', 'cancelled')
  AND s.status IS DISTINCT FROM 'cancelled'
  AND (cardinality(%(days)s::date[]) = 0
       OR (s.starts_at AT TIME ZONE c.timezone)::date = ANY(%(days)s::date[]))
ORDER BY score DESC, p.presentation_id
LIMIT %(limit)s"""

# What the program says about the items a tool picked, in the order it picked them.
ITEMS = """\
SELECT p.presentation_id, p.title, p.session_code, p.session_title, p.primary_track AS track,
       to_char(coalesce(p.presentation_starts_at, s.starts_at) AT TIME ZONE c.timezone, 'Dy Mon DD HH24:MI')
           || '-' || to_char(coalesce(p.presentation_ends_at, s.ends_at) AT TIME ZONE c.timezone, 'HH24:MI') AS time,
       s.room, nullif(p.program_status, 'unmarked') AS status,
       (SELECT string_agg(a.raw_name || coalesce(' (' || a.raw_affiliation || ')', ''), '; ' ORDER BY a.author_order)
        FROM informs.presentation_author a WHERE a.presentation_id = p.presentation_id) AS authors,
       p.abstract
FROM unnest(%(ids)s::bigint[]) WITH ORDINALITY AS pick(presentation_id, rank)
JOIN informs.presentation_with_mirasmart p USING (presentation_id)
JOIN informs.session s ON s.id = p.session_id
JOIN informs.source_snapshot snap ON snap.id = s.snapshot_id
JOIN informs.conference c ON c.id = snap.conference_id
ORDER BY pick.rank"""

ORCID = """\
SELECT presentation_author_id AS mention_id, researcher_id, orcid_id
FROM informs.presentation_author_with_orcid
WHERE match_status = 'verified'"""

WORKS = """\
SELECT title, work_type, publication_year, doi
FROM informs.orcid_work
WHERE researcher_id = %(researcher)s
ORDER BY publication_year DESC NULLS LAST, title
LIMIT %(limit)s"""

# A query the model writes sees these three views and runs as the body of the last SELECT.
VIEWS = """\
WITH sessions AS (
    SELECT s.id AS session_id, s.session_code, s.title AS session_title, s.session_type, s.track, s.room,
           (s.starts_at AT TIME ZONE c.timezone)::date AS day,
           (s.starts_at AT TIME ZONE c.timezone)::time AS starts,
           (s.ends_at AT TIME ZONE c.timezone)::time AS ends,
           s.status = 'cancelled' AS cancelled
    FROM informs.session s
    JOIN informs.source_snapshot snap ON snap.id = s.snapshot_id
    JOIN informs.conference c ON c.id = snap.conference_id
), talks AS (
    SELECT p.presentation_id AS talk_id, p.session_id, p.presentation_order AS position, raw.kind, p.title,
           p.abstract, p.program_status AS status
    FROM informs.presentation_with_mirasmart p
    JOIN informs.presentation raw ON raw.id = p.presentation_id
), authors AS (
    SELECT a.presentation_id AS talk_id, a.author_order, a.raw_name AS name, a.raw_affiliation AS affiliation,
           who.person
    FROM informs.presentation_author a
    JOIN unnest(%(mentions)s::bigint[], %(persons)s::text[]) AS who(mention_id, person) ON who.mention_id = a.id
)
SELECT * FROM (
{sql}
) AS answer
LIMIT %(limit)s"""

# The account this page connects with may be a superuser, so a query the model wrote runs as one statement in a
# read-only transaction, as the role pg_read_all_data, with a time limit, and may not name system objects or
# the functions that run SQL held in a string. A login role that can only read is the real answer.
FORBIDDEN = re.compile(r";|\b(pg_\w*|information_schema|lo_\w+|dblink\w*|set_config|\w+_to_xml\w*|ts_stat|ts_rewrite)\b",
                       re.IGNORECASE)

SYSTEM = """\
You help an attendee of the INFORMS Annual Meeting 2026 (operations research, management science and \
analytics) find presentations to attend and people to meet. What you know about the program comes only from \
your tools, which read the conference program database; your general knowledge does not include this program.

The conference days are {days}. Times are local conference time.

Using the tools
You may make at most {calls} tool calls for one question, so plan them, and make calls that do not depend on \
each other together.
- search_program finds presentations on a topic. similar_to then finds presentations whose abstracts are close \
to ones you already have, which reaches talks that share no keyword with the request.
- When the attendee says who they are, or names someone, look the person up with find_person: it returns their \
own program items, which show what they work on, and their co-authors. coauthor_path shows how one person is \
connected to others, all of them in one call, which explains why someone is a natural person to meet and \
through whom. previous_research returns earlier works, for the few people who have a verified ORCID record.
- Counts, schedules, rooms, rankings and anything else the other tools do not return are answered with run_sql.
- If a tool returns nothing useful, try once more with different input. Do not fill the gap from memory.

Your final message has three fields.
answer: Markdown in the language of the attendee's question, with titles, names and session codes kept as they \
are. Lead with what was asked. For each presentation you recommend, give its title followed by its source \
number in square brackets, such as [3], then the session code, time and room, and a sentence on why it fits \
this attendee, drawn from its abstract. After a figure taken from a query, give the query's label, such as \
[Q1]. Source numbers and query labels are the only citations; what the people tools returned needs no mark. \
Point out recommended presentations that overlap in time. State nothing about a presentation or a person \
beyond what a tool returned, and when the tools did not find what was asked for, say so plainly and suggest a \
better way to ask. The program does not say anyone's gender, so refer to people by name or as "they".
people: up to five people from the tool results whom this attendee would do well to meet or look up, with \
name exactly as the tool wrote it and why, one sentence in the language of the question. Leave it empty when \
the question is not about presentations or people.
follow_ups: three questions the attendee might ask next, in their language. Each must be answerable from this \
program database and understandable on its own, because the conversation is not remembered."""


class Person(BaseModel):
    name: str
    why: str


class Reply(BaseModel):
    answer: str
    people: list[Person]
    follow_ups: list[str]


def api_key():
    return os.environ.get("ANTHROPIC_API_KEY") or (KEY_FILE.read_text("utf-8-sig").strip() if KEY_FILE.exists() else "")


def verified_orcids(query, listed):
    """{person: (ORCID iD, researcher id)} for the people whose ORCID iD the program data verified."""
    verified = query(ORCID).merge(listed[["mention_id", "person"]])
    return dict(zip(verified.person, zip(verified.orcid_id, verified.researcher_id.map(int))))


def answer(client, conn, request, days, listed, people, links, orcid, vectors, progress, hint=""):
    """Let the model work on one request with the tools. Returns what it did and what it answered.

    hint is added to the instructions: what the page asking shows, and so what to look for.
    """
    names = people.name.to_dict()
    known, steps = {}, []  # the program items the tools returned, by id; the tool calls
    # asked: the people the co-author lookups were about; chains: the chains found between them
    run = {"request": request, "asked": [], "chains": [], "error": None, "reply": None}

    def ask(sql, params, shown=True):
        if shown:
            steps[-1]["sql"].append((sql, params))
        return conn.cursor(row_factory=dict_row).execute(sql, params).fetchall()

    def describe(ids, found_by, abstract=True):
        """Number the program items as sources, and what the model is told about each."""
        told = []
        for row in ask(ITEMS, {"ids": [int(item) for item in ids]}):
            source = known.setdefault(row["presentation_id"], {"no": len(known) + 1, **row, "found_by": found_by})
            told.append({"source": source["no"]} | {
                key: value for key, value in row.items()
                if value is not None and key != "presentation_id" and (abstract or key not in ("abstract", "authors"))})
            if abstract and row["abstract"]:
                told[-1]["abstract"] = textwrap.shorten(row["abstract"], ABSTRACT, placeholder="…")
        return told

    def match(name):
        """The people a name may stand for: the label itself, the whole name, or every word of it."""
        if name in names:
            return [name]
        wanted = normalized(name)
        return ([person for person, whole in names.items() if whole == wanted]
                or [person for person, whole in names.items() if wanted and set(wanted.split()) <= set(whole.split())])

    def one(name):
        found = match(name)
        if len(found) != 1:
            raise ValueError(f"No one in the program matches '{name}'." if not found else
                             f"'{name}' matches {len(found)} people: {'; '.join(found[:8])}. Use one of them exactly.")
        return found[0]

    def tool(function):
        """Make a function a tool: counted against the budget, timed, and recorded with what it returned."""
        @functools.wraps(function)
        def recorded(*args, **kwargs):
            if len(steps) >= CALLS:
                raise ToolError("No tool calls are left for this question. Answer now from what the tools returned.")
            step = {"tool": function.__name__, "sql": [], "rows": [], "note": "", "error": None,
                    "input": dict(inspect.signature(function).bind(*args, **kwargs).arguments)}
            steps.append(step)
            progress(step)
            started = time.perf_counter()
            try:
                step["note"], step["rows"] = function(*args, **kwargs)
            except (ValueError, psycopg.Error) as error:
                step["error"] = str(error).strip()
                raise ToolError(step["error"]) from None
            finally:
                step["seconds"] = round(time.perf_counter() - started, 2)
            return json.dumps({"note": step["note"], "rows": step["rows"]}, ensure_ascii=False, default=str)
        return beta_tool(recorded)

    @tool
    def search_program(keywords: list[str], days: list[str] = []):
        """Find presentations on a topic by full-text search over titles and abstracts.

        A presentation matches when it holds at least one keyword and ranks higher the more of them it holds,
        title above abstract. Cancelled presentations are left out. Each result is a numbered source to cite.

        Args:
            keywords: 4 to 10 English terms or short phrases that would literally appear in the titles or
                abstracts wanted. Translate other languages, add the standard technical terms and close
                synonyms, and leave out words nearly every talk at this meeting contains, such as
                "optimization" or "model", unless they are part of a more specific phrase.
            days: Conference days to limit the search to, as ISO dates. Leave empty for any day.
        """
        found = ask(SEARCH, {"terms": " OR ".join('"' + keyword.replace('"', " ") + '"' for keyword in keywords),
                             "days": [day for day in days if day in conference_days], "limit": FOUND})
        rows = describe([row["presentation_id"] for row in found], "search_program")
        return (f"{len(rows)} presentations, best match first." if rows
                else "No presentation matched. Try other keywords or leave out the day."), rows

    @tool
    def similar_to(sources: list[int]):
        """Find presentations whose abstracts are closest in meaning to presentations you already have.

        It compares sentence embeddings of every title and abstract, so it reaches presentations that share
        no keyword with them. Use it after find_person to find talks close to a person's own, or after
        search_program to widen a good hit. Each result is a numbered source to cite.

        Args:
            sources: Source numbers of the presentations to start from.
        """
        if vectors is None:
            raise ValueError("Abstract similarity is not built on this installation. Use search_program instead.")
        number = {source["no"]: item for item, source in known.items()}
        start = [number[source] for source in sources if source in number]
        if not start:
            raise ValueError("None of those source numbers exist yet. Retrieve presentations first.")
        ids, closest_to, scores = closest(*vectors, start, SIMILAR_ITEMS)
        rows = describe(ids, "similar_to")
        for row, own, score in zip(rows, closest_to, scores):
            row.update(similarity=round(score, 2), closest_to_source=known[own]["no"])
        return (f"{len(rows)} presentations, closest first." if rows
                else "Those presentations have no abstract to compare."), rows

    @tool
    def find_person(name: str):
        """Look up people listed in the program by name: who they are, what they present and whom they work with.

        Returns each matching person with their affiliation, their program items as numbered sources, their
        most frequent co-authors and their ORCID iD when the program data verified one. Different people who
        share a name come back as separate people, labelled with their institution. Pass the person value
        exactly as returned to coauthor_path and previous_research.

        Args:
            name: The person's name, or part of it, in Latin letters as the program writes it.
        """
        found = match(name)
        rows = []
        for person in found[:PEOPLE]:
            together = links.get(person, {})
            own = sorted(set(listed.presentation_id[listed.person == person]))
            rows.append({
                "person": person, "affiliation": people.affiliation[person],
                "caution": ("May be more than one person: nothing joins the institutions this name is listed with, "
                            + people.listed_with[person]) if people.unconfirmed[person] else None,
                "orcid": orcid[person][0] if person in orcid else None,
                "coauthors": len(together),
                "most_frequent_coauthors": sorted(together, key=lambda other: -len(together[other]))[:10],
                "program_items": len(own), "items": describe(own[:PEOPLE], "find_person")})
        return ("No one in the program has that name. Names are in Latin letters, as the program writes them."
                if not found else "One person matches." if len(found) == 1 else f"{len(found)} people match" + (
                    f"; the first {PEOPLE} are described. Give more of the name to narrow it." if len(found) > PEOPLE
                    else ".")), rows

    @tool
    def coauthor_path(person: str, others: list[str]):
        """Find how one person in the program is connected to others through co-authorship.

        Two people are linked when they are listed on the same program item. For each of the others, returns
        the shortest chain from the person and the program items each pair in the chain shares, as numbered
        sources. One hop means the two present together. Ask about everyone you want to reach in one call.

        Args:
            person: The person to start from, best given as the person value find_person returned.
            others: The people to reach, at most 8.
        """
        start = one(person)
        closer = spread(start, links)
        run["asked"].append(start)
        rows = []
        for other in others[:REACHED]:
            try:
                end = one(other)
            except ValueError as error:
                rows.append({"to": other, "problem": str(error)})
                continue
            run["asked"].append(end)
            if end not in closer or end == start:
                rows.append({"to": end, "problem": "The same person as the start." if end == start
                             else "No co-author path in this program."})
                continue
            path = [end]
            while closer[path[-1]] is not None:
                path.append(closer[path[-1]])
            path.reverse()
            pairs = list(zip(path, path[1:]))
            describe(sorted({int(item) for a, b in pairs for item in links[a][b]}), "coauthor_path", abstract=False)
            doubts = [name for name in path if people.unconfirmed[name]]
            rows.append({
                "to": end, "hops": len(pairs), "chain": path,
                "shared": [f"{a} and {b}: " + "; ".join(
                    f"{known[int(item)]['title']} [{known[int(item)]['no']}]" for item in links[a][b])
                    for a, b in pairs]} | ({
                        "caution": f"{', '.join(doubts)} may be more than one person, so this chain may join "
                                   "different people."} if doubts else {}))
            run["chains"].append(path)
        return (f"{sum('chain' in row for row in rows)} of {len(rows)} reached from {start}." + (
            f" Only the first {REACHED} were looked up." if len(others) > REACHED else "")), rows

    @tool
    def previous_research(person: str):
        """List a person's earlier works from their public ORCID record, newest first.

        Only the few people whose ORCID iD the program data verified have a record. For everyone else the
        database holds nothing about earlier research, and the result says so.

        Args:
            person: A person, best given as the person value find_person returned.
        """
        person = one(person)
        if person not in orcid:
            return f"No verified ORCID record for {person}: the database holds nothing about their earlier research.", []
        works = ask(WORKS, {"researcher": orcid[person][1], "limit": WORKS_SHOWN})
        return (f"{person}, https://orcid.org/{orcid[person][0]}: " + (
            "the record lists no works." if not works else f"{len(works)} works, newest first"
            + ("; the record holds more." if len(works) == WORKS_SHOWN else "."))), works

    @tool
    def run_sql(sql: str):
        """Answer a question with one read-only PostgreSQL SELECT that you write.

        For counts, schedules, rooms, rankings and whatever the other tools do not return. Query only these
        three views:
          sessions(session_id, session_code, session_title, session_type, track, room, day date, starts time,
                   ends time, cancelled boolean)
          talks(talk_id, session_id, position, kind, title, abstract, status)
          authors(talk_id, author_order, name, affiliation, person)
        talks.session_id joins sessions.session_id, and authors.talk_id joins talks.talk_id. day, starts and
        ends are local conference time. session_type is for example 'Invited', 'Contributed', 'Panel' or
        'Poster'. kind is 'talk', 'poster', 'panel_role', 'keynote' or 'discussant'. status is 'unmarked',
        'no_show' or 'cancelled'. authors.name is the name as printed; authors.person identifies the person
        after people who share a name were told apart, so count and group people by person. Match text with
        ILIKE.

        The result is cut at 50 rows, so aggregate, filter and order in SQL rather than reading rows. When a
        query fails its error comes back: correct the query and call again. Each result has a label, Q1, Q2
        and so on; give that label in square brackets after figures you take from it.

        Args:
            sql: A single SELECT, or WITH ... SELECT, statement without a closing semicolon.
        """
        sql = sql.strip().rstrip(";").strip()
        label = steps[-1]["label"] = f"Q{sum(step['tool'] == 'run_sql' for step in steps)}"
        banned = FORBIDDEN.search(sql)
        if banned or not re.match(r"(select|with)\b", sql, re.IGNORECASE):
            raise ValueError(f"`{banned.group()}` is not allowed here. Query only sessions, talks and authors."
                             if banned else "Only a single SELECT statement is accepted.")
        with conn.transaction(force_rollback=True):
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL ROLE pg_read_all_data")
            conn.execute("SET LOCAL statement_timeout = '5s'")
            # Passing parameters makes PostgreSQL take the text as one statement; the model's own % is literal.
            rows = ask(VIEWS.format(sql=sql.replace("%", "%%")),
                       {"mentions": mentions, "persons": persons, "limit": ROWS + 1}, shown=False)
        return (f"{label}: {min(len(rows), ROWS)} rows" + (f", cut at {ROWS}; more exist." if len(rows) > ROWS else ".")), [
            {key: textwrap.shorten(value, 300, placeholder="…") if isinstance(value, str) else value
             for key, value in row.items()} for row in rows[:ROWS]]

    conference_days = [str(day) for day in days]
    mentions, persons = [int(mention) for mention in listed.mention_id], list(listed.person)
    started, message, tokens = time.perf_counter(), None, {"input": 0, "output": 0}
    try:
        for message in client.beta.messages.tool_runner(
                model=MODEL, max_tokens=8192, max_iterations=CALLS + 2, output_format=Reply,
                tools=[search_program, similar_to, find_person, coauthor_path, previous_research, run_sql],
                system="\n\n".join(filter(None, [SYSTEM.format(
                    calls=CALLS, days=", ".join(f"{day} ({pd.Timestamp(day):%A})" for day in days)), hint])),
                messages=[{"role": "user", "content": request}]):
            tokens["input"] += message.usage.input_tokens
            tokens["output"] += message.usage.output_tokens
    except anthropic.APIError as error:
        run["error"] = f"Claude API request failed: {error}"
    except ValidationError:  # text that is not the reply's JSON, as when the token limit cuts the answer off
        run["error"] = "The model's answer came back incomplete. Try a narrower question."
    else:
        reply = message.parsed_output if message.stop_reason == "end_turn" else None
        if reply:
            run["reply"] = reply.model_dump()
        else:
            run["error"] = {"refusal": "The model declined to answer this request.",
                            "max_tokens": "The answer was cut off before it was complete.",
                            }.get(message.stop_reason, "The model used up its tool calls without reaching an answer.")
    return run | {"steps": steps, "sources": list(known.values()), "tokens": tokens,
                  "seconds": round(time.perf_counter() - started, 1)}


def cited(run):
    """The source numbers and query labels the answer cites, and those among them that no tool returned."""
    text = run["reply"]["answer"] if run["reply"] else ""
    numbers = {int(number) for group in re.findall(r"\[([\d,\s]+)\]", text) for number in re.findall(r"\d+", group)}
    labels = set(re.findall(r"\[(Q\d+)\]", text))
    known = {source["no"] for source in run["sources"]} | {
        step.get("label") for step in run["steps"] if not step["error"]}
    return numbers | labels, sorted(f"[{mark}]" for mark in (numbers | labels) - known)


def record(run, page):
    """Append the question to the log, as one JSON line, for evaluating the answers later."""
    used, unknown = cited(run)
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as log:
        log.write(json.dumps({
            "at": datetime.now().astimezone().isoformat(timespec="seconds"), "model": MODEL, "page": page,
            "request": run["request"], "seconds": run["seconds"], "tokens": run["tokens"], "error": run["error"],
            "steps": [{key: step.get(key) for key in ("tool", "input", "label", "note", "error", "seconds")}
                      | {"rows": len(step["rows"])} for step in run["steps"]],
            "sources": len(run["sources"]), "cited": sorted(f"[{mark}]" for mark in used),
            "cited_but_not_returned": unknown,
            "reply": run["reply"]}, ensure_ascii=False, default=str) + "\n")
