"""Read selected sessions from the saved INFORMS 2026 HTML."""

import re
from dataclasses import dataclass
from datetime import datetime
from itertools import takewhile
from zoneinfo import ZoneInfo

from lxml import etree, html


PARSER_VERSION = "html-program-v2"


@dataclass
class Author:
    name: str
    affiliation: str | None


@dataclass
class Item:
    order: int
    title: str
    kind: str
    status: str
    status_marker: str | None
    abstract: str | None
    raw_authors: str
    authors: list[Author]


@dataclass
class Session:
    ordinal: int
    label: str | None
    title: str
    room: str | None
    kind: str
    track: str | None
    slot: str
    starts_at: datetime
    ends_at: datetime
    moderators: list[str]
    items: list[Item]
    status: str = "unmarked"
    status_marker: str | None = None


def text(node):
    return " ".join(node.text_content().split())


def abstract_text(node):
    """Preserve HTML paragraphs and line breaks, collapsing source indentation."""
    parts = []
    for edge, element in etree.iterwalk(node, events=("start", "end", "comment", "pi")):
        if element is not node:
            if element.tag in {"p", "div", "li"}:
                parts.append("\n\n")
            elif element.tag == "br" and edge == "start":
                parts.append("\n")
        if edge == "start":
            value = element.text
        else:
            value = element.tail if element is not node else None
        if value:
            parts.append(re.sub(r"\s+", " ", value))
    body = re.sub(r" +", " ", "".join(parts))
    body = re.sub(r" *\n *", "\n", body)
    return re.sub(r"\n{3,}", "\n\n", body).strip() or None


def authors_from(block):
    # In this snapshot only the lead name + affiliation is inside <b>.
    if len(block) != 1 or block[0].tag != "b" or (block.text or "").strip():
        return []
    lead = block[0]
    name, _, affiliation = text(lead).partition(",")
    tail = (lead.tail or "").strip()
    if not name or (tail and not tail.startswith(",")):
        return []
    authors = [Author(name.strip(), affiliation.strip() or None)]
    for token in tail.lstrip(",").split(","):
        name_part = " ".join(token.split())
        if name_part.casefold().replace(".", "") in {"md", "phd"}:
            authors[-1].name += ", " + name_part
        elif name_part:
            authors.append(Author(name_part, None))
    return authors


STATUS = {
    "no show": "no_show",
    "canceled": "cancelled",
    "cancelled": "cancelled",
    "late cancellation": "cancelled",
    "late cancelation": "cancelled",
    "late cancellatinon": "cancelled",
}


def split_status(title):
    marker = re.match(r"\*{2,}([^*]+)\*{2,}", title)
    if not marker:
        return "unmarked", None, title
    status = STATUS.get(marker[1].strip().casefold(), "other")
    return status, marker[0], title[marker.end():].lstrip()


def read_item(heading, session_kind):
    match = re.fullmatch(r"(\d+)\s*-\s*(.+)", text(heading))
    if not match:
        raise ValueError(f"Unexpected numbered item: {text(heading)!r}")
    number, printed_title = match.groups()
    status, marker, title = split_status(printed_title)
    if not title:
        raise ValueError(f"Missing item title after status marker: {printed_title!r}")
    author_block = heading.getnext()
    if author_block is None or author_block.get("class") != "AuthorBlock":
        raise ValueError(f"Missing AuthorBlock after {title!r}")
    description = author_block.getnext()
    abstract = None
    if description is not None and description.tag == "div" and not description.get("class"):
        abstract = abstract_text(description)
    if session_kind == "Panel Session" and title in {"Moderator Panelist", "Panelist"}:
        kind = "panel_role"
    elif title == "Discussant":
        kind = "discussant"
    elif session_kind == "Poster Session":
        kind = "poster"
    elif session_kind == "Plenary Keynote":
        kind = "keynote"
    else:
        kind = "talk"
    return Item(int(number), title, kind, status, marker, abstract,
                text(author_block), authors_from(author_block))


def session_times(slot):
    day, clocks = slot.rsplit(", ", 1)
    start, end = clocks.split(" - ")
    zone = ZoneInfo("America/Los_Angeles")
    def local_time(clock):
        return datetime.strptime(f"2026 {day} {clock}", "%Y %A, %B %d %I:%M %p").replace(tzinfo=zone)
    return local_time(start), local_time(end)


def session_nodes(event):
    return list(takewhile(lambda n: n.get("class") != "EventNumber", event.itersiblings()))


def read_session_header(event, ordinal, nodes):
    if len(nodes) < 4 or nodes[1].get("class") != "EventTitle":
        raise ValueError(f"Expected room, title, type and track at source session {ordinal}")
    room, title, kind, track = map(text, nodes[:4])
    if not title or not kind:
        raise ValueError(f"Missing title or type at source session {ordinal}")
    slot = text(event.getparent()[0])
    starts, ends = session_times(slot)
    moderators = [text(m) for node in nodes for m in node.xpath('./div[@class="Moderator"]')]
    status, marker, _ = split_status(title)
    return Session(ordinal, text(event) or None, title, room or None, kind,
                   track or None, slot, starts, ends, moderators, [], status, marker)


def parse_program(html_bytes: bytes, selected: set[tuple[str, str]] | None = None) -> list[Session]:
    """Read the whole program or a selection, retaining the one-based source ordinal."""
    root = html.fromstring(html_bytes.decode("utf-8-sig"))
    sessions = []
    found = set()
    for ordinal, event in enumerate(root.xpath('//div[@class="EventNumber"]'), 1):
        room = event.getnext()
        heading = room.getnext()
        if heading.get("class") != "EventTitle":
            raise ValueError(f"Expected EventTitle at source session {ordinal}")
        label, title = key = (text(event), text(heading))
        if selected is not None:
            if key not in selected:
                continue
            if key in found:
                raise ValueError(f"Ambiguous sample selector: {key!r}")
            found.add(key)
        nodes = session_nodes(event)
        session = read_session_header(event, ordinal, nodes)
        session.items = [read_item(node, session.kind) for node in nodes if node.get("class") == "SubmissionTitle"]
        if len({p.order for p in session.items}) != len(session.items):
            raise ValueError(f"Duplicate item number in {key!r}")
        sessions.append(session)
    if selected is None:
        if sum(len(s.items) for s in sessions) != len(root.xpath('//div[@class="SubmissionTitle"]')):
            raise ValueError("Program contains an unattached numbered item")
        if not sessions or len(sessions) != len(root.xpath('//div[@class="EventTitle"]')):
            raise ValueError("Program contains missing or unattached session headings")
    elif missing := selected - found:
        raise ValueError(f"Sample sessions missing from source: {sorted(missing)!r}")
    return sessions


def parse_sample(html_bytes: bytes, selected: set[tuple[str, str]]) -> list[Session]:
    return parse_program(html_bytes, selected)
