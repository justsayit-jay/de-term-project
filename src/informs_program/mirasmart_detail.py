"""Read public itinerary details and match their authors to the program book."""

from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata

from lxml import html

from .parser import abstract_text, text
from .snapshot import ROOT


PUNCTUATION = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "‐": "-", "–": "-", "—": "-"})
DETAIL_AFFILIATIONS = ROOT / "data/raw/mirasmart/informs_2026_detail_affiliations.csv"
MIRASMART_ROOT = "https://submissions.mirasmart.com/InformsAnnual2026/"


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").translate(PUNCTUATION).casefold().split())


@dataclass(frozen=True)
class DetailAuthor:
    name: str
    affiliation: str | None
    highlighted: bool


@dataclass(frozen=True)
class PresentationDetail:
    session_id: str
    session_title: str
    title: str
    order: int | None
    times: str | None
    fields: dict[str, str]
    authors: tuple[DetailAuthor, ...]
    abstract: str | None
    file_labels: tuple[str, ...]
    submission_ids: tuple[str, ...]


def read_authors(section):
    authors = []
    for anchor in section.xpath('.//a'):
        name = text(anchor)
        if not name:
            continue
        affiliation = None
        for sibling in anchor.itersiblings():
            if sibling.tag == "a":
                break
            if "PersonAffiliation" in sibling.get("class", "").split():
                affiliation = text(sibling) or None
                break
        authors.append(DetailAuthor(name, affiliation, bool(anchor.xpath('.//b | .//strong'))))
    return tuple(authors)


def read_detail(body):
    page = html.fromstring(body, parser=html.HTMLParser(encoding="utf-8"))
    event_link, = page.xpath('//a[starts-with(@href,"EventDetail.aspx?evt=")]')
    container, = event_link.xpath('ancestor::*[h3][1]')
    heading = container.xpath('./h3[1]')[0]
    session_id = event_link.get("href").split("=", 1)[1]
    fields = {}
    for label in container.xpath('./div/*/span[@class="FieldLabel"] | ./div/span[@class="FieldLabel"]'):
        value = label.getnext()
        if value is not None and value.tag == "br":
            value = value.getnext()
        fields[text(label).rstrip(":")] = text(value) if value is not None else " ".join((label.tail or "").split())
    order = fields.get("Program Number", "")
    time_rows = [text(row) for row in container.xpath('./div[@class="sectionRow"]')]
    times = next((row for row in time_rows if re.fullmatch(r"\d{1,2}:\d{2}\s*[AP]M\s*[-–]\s*\d{1,2}:\d{2}\s*[AP]M", row, re.I)), None)
    authors = container.xpath('./div[@id="ctl00_BodyContent_divAuthorSection"]')
    abstract = container.xpath('./div[@style="margin-bottom:20px"]')
    files = container.xpath('./div[@id="ctl00_BodyContent_divFileLinks"]//a')
    file_links = [link.get("href", "") for link in files]
    submission_ids = tuple(dict.fromkeys(match[1] for href in file_links
                                         if (match := re.search(r"View\w+\((\d+)", href))))
    return PresentationDetail(session_id, text(event_link), text(heading), int(order) if order.isdecimal() else None,
                              times, fields, read_authors(authors[0]) if authors else (),
                              abstract_text(abstract[0]) if abstract else None,
                              tuple(text(link) for link in files), submission_ids)


def match_affiliations(source_authors, detail_authors):
    source_by_name = defaultdict(list)
    details_by_name = defaultdict(list)
    for order, author in enumerate(source_authors, 1):
        source_by_name[normalized(author.name)].append((order, author))
    for author in detail_authors:
        details_by_name[normalized(author.name)].append(author.affiliation)

    for name, source_rows in source_by_name.items():
        affiliations = details_by_name[name]
        missing = [(order, author) for order, author in source_rows if not author.affiliation]
        if not missing or len(source_rows) != len(affiliations):
            continue
        choices = set(affiliations)
        if len(choices) == 2 and len(source_rows) == 2 and len(missing) == 1:
            existing, = (author.affiliation for _, author in source_rows if author.affiliation)
            organization = f", {normalized(existing)}, "
            identified = [value for value in choices if value and f", {normalized(value)}, " in organization]
            if len(identified) == 1:
                choices.remove(identified[0])
        if len(choices) == 1 and (affiliation := next(iter(choices))):
            for order, author in missing:
                yield order, author.name, affiliation


def apply_verified_affiliations(snapshot_hash, sessions, rows):
    items_by_session = {session.ordinal: {item.order: item for item in session.items} for session in sessions}
    seen = set()
    for row in rows:
        if row["program_sha256"] != snapshot_hash:
            continue
        session_ordinal = int(row["session_ordinal"])
        if session_ordinal not in items_by_session:
            continue
        presentation_order = int(row["presentation_order"])
        author_order = int(row["author_order"])
        key = session_ordinal, presentation_order, author_order
        item = items_by_session[session_ordinal].get(presentation_order)
        if item is None or item.title != row["title"]:
            raise ValueError(f"Detail affiliation has an unknown presentation at {key}")
        if not 1 <= author_order <= len(item.authors) or item.authors[author_order - 1].name != row["author_name"]:
            raise ValueError(f"Detail affiliation has an unknown author at {key}")
        if key in seen or not row["affiliation"].strip():
            raise ValueError(f"Duplicate or empty detail affiliation at {key}")
        seen.add(key)
        author = item.authors[author_order - 1]
        if not author.affiliation:
            author.affiliation = row["affiliation"]
