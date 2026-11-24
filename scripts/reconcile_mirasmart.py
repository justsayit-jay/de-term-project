"""Compare cached MiraSmart pages with the saved program and export verified affiliations."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path

from lxml.etree import ParserError

from src.informs_program.mirasmart_detail import DETAIL_AFFILIATIONS, match_affiliations, normalized, read_detail
from src.informs_program.parser import parse_program, split_status
from src.informs_program.snapshot import DEFAULT_MANIFEST, ROOT, read_snapshot

from .collect_mirasmart import BASE, SESSION_LINK, linked_id, parse_page


AFFILIATION_FIELDS = ("program_sha256", "session_ordinal", "presentation_order", "title", "author_order",
                      "author_name", "affiliation", "source_url")
COMPARISON_FIELDS = ("session_ordinal", "session_code", "presentation_order", "title", "status", "comparison",
                     "session_id", "detail_id", "source_url", "detail_program_number", "detail_title_missing",
                     "detail_registration_marker", "presentation_times", "topic", "co_topic_1",
                     "co_topic_2", "additional_topics", "file_links", "submission_ids", "highlighted_authors",
                     "author_order_differs", "author_names_absent_in_program_block", "abstract_comparison",
                     "program_affiliations_missing", "detail_affiliations_verified")


def write_csv(path, fields, rows):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def session_lookup(sessions, index):
    by_title_and_slot = defaultdict(list)
    for session_id, online in index["sessions"].items():
        by_title_and_slot[normalized(online["schedule_title"]),
                          normalized(online["slot"].replace(" | ", ", "))].append(session_id)
    lookup = {}
    for session in sessions:
        titles = [session.title]
        if session.label:
            titles.append(f"{session.label} - {session.title}")
        matches = {session_id for title in titles for session_id in
                   by_title_and_slot[normalized(title), normalized(session.slot)]}
        if len(matches) == 1:
            lookup[session.ordinal], = matches
    if len(set(lookup.values())) != len(lookup):
        raise ValueError("Multiple program sessions match the same live session")
    return lookup


def source_url(detail_id):
    return f"{BASE}PresentationDetail.aspx?evdid={detail_id}"


def comparable_detail_title(title):
    return split_status(title.removeprefix("(NOT REGISTERED)").lstrip())[2]


def author_names(authors):
    return Counter(normalized(author.name) for author in authors)


def choose_presentation(candidates, item):
    matching_order = [(detail_id, detail) for detail_id, detail in candidates if detail.order == item.order]
    if len(candidates) == 1 and len(matching_order) == 1:
        return matching_order[0]
    names = author_names(item.authors)
    matching_names = [(detail_id, detail) for detail_id, detail in candidates
                      if names and names == author_names(detail.authors)]
    if len(matching_names) == 1:
        return matching_names[0]
    return None


def compare_item(row, item, detail, track):
    co_topics = [detail.fields.get(label, "") for label in ("Co-Topic 1", "Co-Topic 2")]
    topics = list(dict.fromkeys(value for value in [detail.fields.get("Topic", ""), *co_topics]
                                if value and normalized(value) != normalized(track)))
    source_names = [normalized(author.name) for author in item.authors]
    detail_names = [normalized(author.name) for author in detail.authors]
    program_author_text = normalized(item.raw_authors)
    if not item.abstract and detail.abstract:
        abstract_comparison = "detail_only"
    elif item.abstract and not detail.abstract:
        abstract_comparison = "program_only"
    else:
        abstract_comparison = "equal" if normalized(item.abstract) == normalized(detail.abstract) else "different"
    row.update({
        "detail_program_number": detail.order,
        "detail_title_missing": not comparable_detail_title(detail.title),
        "detail_registration_marker": "NOT REGISTERED" if detail.title.startswith("(NOT REGISTERED)") else "",
        "presentation_times": detail.times,
        "topic": detail.fields.get("Topic"),
        "co_topic_1": co_topics[0],
        "co_topic_2": co_topics[1],
        "additional_topics": " | ".join(topics),
        "file_links": " | ".join(detail.file_labels),
        "submission_ids": " | ".join(detail.submission_ids),
        "highlighted_authors": sum(author.highlighted for author in detail.authors),
        "author_order_differs": source_names != detail_names and Counter(source_names) == Counter(detail_names),
        "author_names_absent_in_program_block": sum(name not in program_author_text for name in detail_names),
        "abstract_comparison": abstract_comparison,
    })


def schedule_additional_topics(snapshot):
    page = parse_page(snapshot.read_bytes())
    topics = {}
    for box in page.xpath('//div[@class="EventContainer"]'):
        link, = box.xpath('.//a[starts-with(@href,"EventDetail.aspx?evt=")]')
        values = box.xpath('.//span[substring(@id, string-length(@id) - 9) = "lblCoTrack"]')
        topics[linked_id(SESSION_LINK, link)] = [topic.strip() for value in values
                                               for topic in value.text_content().split(";") if topic.strip()]
    return topics


def compare_sessions(sessions, lookup, index, co_tracks):
    rows = []
    for session in sessions:
        session_id = lookup.get(session.ordinal)
        online = index["sessions"].get(session_id, {})
        fields = online.get("fields", {})
        topics = list(dict.fromkeys([*(fields.get(label) for label in ("Topic", "Co-Topic 1", "Co-Topic 2")),
                                     *co_tracks.get(session_id, [])]))
        available_roles = {role: name for role, name in fields.items()
                           if role.startswith("Session Chair") or role == "Moderator"}
        additional_roles = {role: name for role, name in available_roles.items() if name and
                            not any(normalized(name) in normalized(raw) for raw in session.moderators)}
        rows.append({
            "session_ordinal": session.ordinal, "session_code": session.label, "title": session.title,
            "session_id": session_id, "source_url": f"{BASE}EventsAAG.aspx" if session_id else "",
            "program_track": session.track, "topic": fields.get("Topic"),
            "co_topic_1": fields.get("Co-Topic 1"), "co_topic_2": fields.get("Co-Topic 2"),
            "schedule_co_topics": " | ".join(co_tracks.get(session_id, [])),
            "additional_topics": " | ".join(topic for topic in topics if topic and
                                            normalized(topic) != normalized(session.track)),
            "program_room": session.room, "online_room": fields.get("Room"),
            "online_roles": json.dumps(available_roles, ensure_ascii=False),
            "role_names_absent_in_program": json.dumps(additional_roles, ensure_ascii=False),
        })
    return rows


def reconcile(cache, report, affiliation_path):
    meta, source = read_snapshot(DEFAULT_MANIFEST)
    sessions = parse_program(source)
    index = json.loads((cache / "index.json").read_text("utf-8"))
    lookup = session_lookup(sessions, index)
    details = defaultdict(list)
    page_errors = {}
    for detail_id, session_id in index["presentations"].items():
        path = cache / "pages" / f"{detail_id}.html.gz"
        if not path.exists():
            page_errors[detail_id] = "Detail page unavailable in cache"
            continue
        try:
            detail = read_detail(gzip.decompress(path.read_bytes()))
            if detail.session_id != session_id:
                raise ValueError(f"Detail session {detail.session_id} disagrees with search session {session_id}")
        except (ValueError, ParserError, OSError) as error:
            page_errors[detail_id] = str(error)
            continue
        key = session_id, normalized(comparable_detail_title(detail.title))
        details[key].append((detail_id, detail))

    comparisons = []
    affiliation_rows = []
    unfilled_affiliations = Counter()
    matched = set()
    for session in sessions:
        session_id = lookup.get(session.ordinal)
        for item in session.items:
            candidates = details.get((session_id, normalized(item.title)), [])
            pair = choose_presentation(candidates, item)
            if not candidates and item.abstract:
                candidates = [(detail_id, detail) for detail_id, detail in details.get((session_id, ""), [])
                              if detail.order == item.order and normalized(detail.abstract) == normalized(item.abstract)
                              and author_names(detail.authors) == author_names(item.authors) and item.authors]
                pair = choose_presentation(candidates, item)
            row = {"session_ordinal": session.ordinal, "session_code": session.label,
                   "presentation_order": item.order, "title": item.title, "status": item.status,
                   "session_id": session_id,
                   "program_affiliations_missing": sum(not author.affiliation for author in item.authors),
                   "detail_affiliations_verified": 0}
            comparisons.append(row)
            if pair is None:
                row["comparison"] = "no_session_match" if session_id is None else (
                    "order_or_title_ambiguous" if candidates else "no_detail_match")
                unfilled_affiliations["presentation_unmatched"] += row["program_affiliations_missing"]
                continue
            detail_id, detail = pair
            if detail_id in matched:
                raise ValueError(f"Multiple program rows match presentation {detail_id}")
            matched.add(detail_id)
            url = source_url(detail_id)
            row.update(comparison="matched", detail_id=detail_id, source_url=url)
            compare_item(row, item, detail, session.track)
            verified = list(match_affiliations(item.authors, detail.authors))
            verified_orders = {order for order, _, _ in verified}
            online_authors = defaultdict(list)
            for author in detail.authors:
                online_authors[normalized(author.name)].append(author)
            for order, author in enumerate(item.authors, 1):
                if author.affiliation or order in verified_orders:
                    continue
                same_name = online_authors[normalized(author.name)]
                if len(same_name) == 1 and not same_name[0].affiliation:
                    reason = "online_affiliation_missing"
                else:
                    reason = "author_unmatched_or_ambiguous"
                unfilled_affiliations[reason] += 1
            for order, name, affiliation in verified:
                affiliation_rows.append(dict(program_sha256=meta["sha256"], session_ordinal=session.ordinal,
                                             presentation_order=item.order, title=item.title, author_order=order,
                                             author_name=name, affiliation=affiliation, source_url=url))
                row["detail_affiliations_verified"] += 1

    session_rows = compare_sessions(sessions, lookup, index, schedule_additional_topics(cache / "schedule.html"))
    matched_rows = [row for row in comparisons if row["comparison"] == "matched"]
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "program_sha256": meta["sha256"],
        "source_schedule": f"{BASE}EventsAAG.aspx", "source_search": f"{BASE}SearchHome.aspx",
        "program_sessions": len(sessions), "search_sessions": len(index["sessions"]), "matched_sessions": len(lookup),
        "program_items": len(comparisons), "detail_links": len(index["presentations"]),
        "detail_pages_read": len(index["presentations"]) - len(page_errors),
        "presentation_comparison": Counter(row["comparison"] for row in comparisons),
        "program_authors_missing_affiliation": sum(row["program_affiliations_missing"] for row in comparisons),
        "verified_affiliations": len(affiliation_rows),
        "program_affiliations_unfilled_by_detail": dict(+unfilled_affiliations),
        "items_with_verified_affiliations": sum(row["detail_affiliations_verified"] > 0 for row in comparisons),
        "items_with_presentation_times": sum(bool(row["presentation_times"]) for row in matched_rows),
        "items_with_different_program_numbers": sum(row["detail_program_number"] is not None and
                                                    row["detail_program_number"] != row["presentation_order"]
                                                    for row in matched_rows),
        "items_with_online_registration_marker": sum(bool(row["detail_registration_marker"]) for row in matched_rows),
        "items_with_detail_title_missing": sum(row["detail_title_missing"] for row in matched_rows),
        "items_with_additional_topics": sum(bool(row["additional_topics"]) for row in matched_rows),
        "sessions_with_additional_topics": sum(bool(row["additional_topics"]) for row in session_rows),
        "sessions_with_additional_role_names": sum(row["role_names_absent_in_program"] != "{}" for row in session_rows),
        "sessions_with_room_only_online": sum(not row["program_room"] and bool(row["online_room"]) for row in session_rows),
        "file_link_labels": Counter(label for row in matched_rows for label in row["file_links"].split(" | ") if label),
        "items_with_submission_ids": sum(bool(row["submission_ids"]) for row in matched_rows),
        "items_with_highlighted_authors": sum(row["highlighted_authors"] > 0 for row in matched_rows),
        "items_with_author_order_differences": sum(row["author_order_differs"] for row in matched_rows),
        "author_names_absent_in_program_blocks": sum(row["author_names_absent_in_program_block"] for row in matched_rows),
        "abstract_comparison": Counter(row["abstract_comparison"] for row in matched_rows),
    }
    report.mkdir(parents=True, exist_ok=True)
    write_csv(report / "presentations.csv", COMPARISON_FIELDS, comparisons)
    write_csv(report / "sessions.csv", tuple(session_rows[0]), session_rows)
    write_csv(report / "unmatched_online.csv", ("detail_id", "source_url", "session_id", "title", "order", "error"),
              [dict(detail_id=key, source_url=source_url(key), session_id=index["presentations"][key], error=value)
               for key, value in page_errors.items()] +
              [dict(detail_id=key, source_url=source_url(key), session_id=detail.session_id, title=detail.title,
                    order=detail.order) for values in details.values() for key, detail in values if key not in matched])
    (report / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if affiliation_path is not None:
        if page_errors or len(index["presentations"]) != len(comparisons):
            raise ValueError("The complete presentation detail inventory is required to replace the affiliation dataset")
        write_csv(affiliation_path, AFFILIATION_FIELDS, affiliation_rows)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".local/mirasmart")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/mirasmart_detail")
    parser.add_argument("--export-affiliations", action="store_true")
    args = parser.parse_args()
    summary = reconcile(args.cache, args.report, DETAIL_AFFILIATIONS if args.export_affiliations else None)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
