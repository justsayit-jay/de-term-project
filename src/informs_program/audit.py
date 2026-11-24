"""Dry-run the saved program with the sample parser and reconcile its source blocks."""

import argparse
import csv
import json
import re
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from lxml import html

from .parser import PARSER_VERSION, STATUS, read_item, read_session_header, session_nodes, text
from .snapshot import DEFAULT_MANIFEST, ROOT, read_snapshot


class SourceCounts(HTMLParser):
    """Count literal source elements independently of the lxml tree used for parsing."""

    def __init__(self):
        super().__init__()
        self.counts = Counter()

    def handle_starttag(self, tag, attrs):
        if tag == "div":
            name = dict(attrs).get("class")
            if name in {"EventNumber", "EventTitle", "SubmissionTitle", "AuthorBlock"}:
                self.counts[name] += 1


@dataclass
class Audit:
    raw_counts: Counter
    sessions: list = field(default_factory=list)
    items: list = field(default_factory=list)
    issues: list = field(default_factory=list)

    def flag(self, row, severity, reason, evidence):
        self.issues.append(dict(entity=row["entity"], source_ordinal=row["source_ordinal"],
                                session_ordinal=row["session_ordinal"], session_label=row["session_label"],
                                item_order=row.get("item_order"), severity=severity, reason=reason,
                                evidence=evidence))


def joined_abstract_excerpt(node, original):
    """Locate a missing separator where HTML displays a paragraph or line break."""
    if not node.xpath(".//p | .//div | .//li | .//br"):
        return None
    spaced_node = deepcopy(node)
    for child in spaced_node.iterdescendants("p", "div", "li", "br"):
        child.text = " " + (child.text or "")
        child.tail = " " + (child.tail or "")
    spaced = text(spaced_node)
    original = " ".join(original.split())
    if spaced == original:
        return None
    pos = next((i for i, (a, b) in enumerate(zip(original, spaced)) if a != b), len(original))
    return original[max(0, pos - 24):pos + 24].strip()


def review_item(audit, row, item, session, heading):
    """Annotate discrepancies for review without changing the loader's parsed item."""
    title = re.sub(r"^\d+\s*-\s*", "", row["raw_heading"])
    marker = re.match(r"^(\*+([^*]+)\*+)\s*(.*)$", title)
    token, status = None, "unmarked"
    if marker:
        token, label, title = marker.groups()
        status = STATUS.get(label.strip().casefold(), "other")
    row["reviewed_status"] = status
    if (status, token) != (item.status, item.status_marker) or status == "other":
        audit.flag(row, "review", "status_marker", row["raw_heading"])
    if session.kind == "Panel Session" and title in {"Moderator Panelist", "Panelist"}:
        row["reviewed_kind"] = "panel_role"
    elif title == "Discussant":
        row["reviewed_kind"] = "discussant"
    if row["reviewed_kind"] != item.kind:
        audit.flag(row, "review", "role_as_talk", row["raw_heading"])

    if not item.authors:
        audit.flag(row, "review", "unresolved_authors", item.raw_authors)
    elif any(a.name.casefold().strip(".") in {"md", "ph.d", "phd"} for a in item.authors):
        audit.flag(row, "review", "author_credential_as_name", item.raw_authors)
    if not item.abstract:
        audit.flag(row, "source", "empty_abstract", row["raw_heading"])
    else:
        evidence = joined_abstract_excerpt(heading.getnext().getnext(), item.abstract)
        if evidence:
            audit.flag(row, "review", "abstract_boundary_join", evidence)
    if any(value and value.upper() in {"TBD", "TBA"} for value in (title, item.abstract)):
        audit.flag(row, "source", "placeholder_text", row["raw_heading"])


def scan(source: bytes) -> Audit:
    document = source.decode("utf-8-sig")
    counter = SourceCounts()
    counter.feed(document)
    counter.close()
    audit = Audit(counter.counts)
    root = html.fromstring(document)
    # Reserve one inventory row per source item before attempting to attach it to a session.
    # The ordinal also locates the item beyond libxml2's 65,535-line reporting limit.
    index = {}
    for pos, node in enumerate(root.xpath('//div[@class="SubmissionTitle"]'), 1):
        row = dict(entity="item", source_ordinal=pos, session_ordinal=None, session_label=None,
                   item_order=None, raw_heading=text(node), outcome="rejected", parser_kind=None,
                   reviewed_kind=None, parser_status=None, reviewed_status=None)
        index[node] = row
        audit.items.append(row)

    for pos, event in enumerate(root.xpath('//div[@class="EventNumber"]'), 1):
        nodes = session_nodes(event)
        headings = [n for n in nodes if n.get("class") == "SubmissionTitle"]
        session_row = dict(entity="session", source_ordinal=pos, session_ordinal=pos, session_label=text(event),
                           title=None, session_type=None, status=None, status_marker=None,
                           source_items=len(headings), parsed_items=0, outcome="rejected")
        audit.sessions.append(session_row)
        for node in headings:
            index[node].update(session_ordinal=pos, session_label=text(event))
        try:
            session = read_session_header(event, pos, nodes)
        except ValueError as exc:
            audit.flag(session_row, "error", "session_header", str(exc))
            for node in headings:
                audit.flag(index[node], "error", "invalid_parent_session", text(node))
            continue
        session_row.update(title=session.title, session_type=session.kind, status=session.status,
                           status_marker=session.status_marker, outcome="parsed")
        for reason, value in [("empty_code", session.label), ("empty_room", session.room),
                              ("empty_track", session.track), ("session_without_items", headings)]:
            if not value:
                audit.flag(session_row, "source", reason, session.title)
        printed_marker = re.match(r"^\*+(?:canceled|cancelled)\*+", session.title, re.I)
        expected = ("cancelled", printed_marker[0]) if printed_marker else ("unmarked", None)
        if (session.status, session.status_marker) != expected:
            audit.flag(session_row, "review", "session_cancel_marker", session.title)
        orders = []
        for node in headings:
            row = index[node]
            try:
                item = read_item(node, session.kind)
            except ValueError as exc:
                audit.flag(row, "error", "item_parse", str(exc))
                continue
            row.update(item_order=item.order, outcome="parsed", parser_status=item.status,
                       reviewed_status=item.status, parser_kind=item.kind, reviewed_kind=item.kind)
            orders.append(item.order)
            review_item(audit, row, item, session, node)
        session_row["parsed_items"] = len(orders)
        if len(orders) != len(set(orders)):
            audit.flag(session_row, "error", "duplicate_item_number", str(orders))
        elif len(orders) == len(headings) and orders != list(range(1, len(orders) + 1)):
            audit.flag(session_row, "source", "nonconsecutive_item_numbers", str(orders))
    for row in audit.items:
        if row["session_ordinal"] is None:
            audit.flag(row, "error", "orphan_item", row["raw_heading"])
    return audit


def summarize(audit):
    sessions = [s for s in audit.sessions if s["outcome"] == "parsed"]
    items = [i for i in audit.items if i["outcome"] == "parsed"]
    raw = audit.raw_counts
    coverage = {}
    for name, total, records, parsed in [
        ("sessions", raw["EventNumber"], audit.sessions, sessions),
        ("items", raw["SubmissionTitle"], audit.items, items),
    ]:
        coverage[name] = dict(source=total, parsed=len(parsed), rejected=len(records) - len(parsed),
                              unaccounted=total - len(records))
    types = Counter(s["session_type"] for s in sessions)
    item_totals = Counter()
    for s in sessions:
        item_totals[s["session_type"]] += s["parsed_items"]
    return dict(source_elements=dict(raw), coverage=coverage,
                session_types={k: dict(sessions=types[k], items=item_totals[k]) for k in sorted(types)},
                session_statuses=dict(Counter(s["status"] for s in sessions)),
                item_distributions={k: dict(Counter(i[k] for i in items)) for k in
                                    ["parser_kind", "reviewed_kind", "parser_status", "reviewed_status"]},
                issue_counts={s: dict(Counter(i["reason"] for i in audit.issues if i["severity"] == s))
                              for s in ["error", "review", "source"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, help="directory for the four dry-run reports")
    args = parser.parse_args()
    meta, source = read_snapshot(args.manifest)
    audit = scan(source)
    summary = dict(source_file=meta["filename"], sha256=meta["sha256"], parser_version=PARSER_VERSION, **summarize(audit))
    out = args.output or ROOT / "reports/full_parse" / PARSER_VERSION / Path(meta["filename"]).stem
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, rows, fields in [
        ("sessions", audit.sessions, "entity source_ordinal session_ordinal session_label title session_type status status_marker source_items parsed_items outcome"),
        ("items", audit.items, "entity source_ordinal session_ordinal session_label item_order raw_heading outcome parser_kind reviewed_kind parser_status reviewed_status"),
        ("exceptions", audit.issues, "entity source_ordinal session_ordinal session_label item_order severity reason evidence"),
    ]:
        with (out / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields.split())
            writer.writeheader()
            writer.writerows(rows)
    print(f"{summary['coverage']}\n{out}")
    if summary["issue_counts"]["error"] or any(v["unaccounted"] for v in summary["coverage"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
