"""Cache the public MiraSmart search results and their linked presentation pages."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from http.cookiejar import CookieJar
import json
from pathlib import Path
import re
from threading import Lock, local
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import HTTPCookieProcessor, build_opener

from lxml import html

from src.informs_program.mirasmart_detail import MIRASMART_ROOT


BASE = MIRASMART_ROOT + "Itinerary/"
SESSION_LINK = re.compile(r"EventDetail\.aspx\?evt=(\d+)")
PRESENTATION_LINK = re.compile(r"PresentationDetail\.aspx\?evdid=(\d+)")
SEARCH = "SearchHome.aspx"


class MiraSmart:
    def __init__(self, requests_per_second):
        self.interval = 1 / requests_per_second
        self.next_request = 0.0
        self.lock = Lock()
        self.connections = local()

    def fetch(self, path, fields=None):
        if not hasattr(self.connections, "opener"):
            opener = build_opener(HTTPCookieProcessor(CookieJar()))
            opener.addheaders = [("User-Agent", "INFORMS-2026 academic program comparison")]
            self.connections.opener = opener
            self.fetch("EventsAAG.aspx")
        body = urlencode(fields).encode() if fields is not None else None
        for attempt in range(3):
            with self.lock:
                pause = max(0, self.next_request - monotonic())
                self.next_request = monotonic() + pause + self.interval
            sleep(pause)
            try:
                with self.connections.opener.open(urljoin(BASE, path), data=body, timeout=25) as response:
                    return response.read()
            except HTTPError as error:
                if error.code not in {429, 500, 502, 503, 504} or attempt == 2:
                    raise
                retry_after = error.headers.get("Retry-After", "")
                delay = max(5 * (attempt + 1), int(retry_after) if retry_after.isdigit() else 0)
                with self.lock:
                    self.next_request = max(self.next_request, monotonic() + delay)
            except (TimeoutError, URLError):
                if attempt == 2:
                    raise
                sleep(2 * (attempt + 1))


def hidden_fields(page):
    return {node.get("name"): node.get("value", "")
            for node in page.xpath('//form//input[@name and @type="hidden"]')}


def parse_page(body):
    return html.fromstring(body, parser=html.HTMLParser(encoding="utf-8"))


def linked_id(pattern, node):
    match = pattern.fullmatch(node.get("href", ""))
    return match[1] if match else None


def collect_index(client, directory):
    schedule_body = client.fetch("EventsAAG.aspx")
    (directory / "schedule.html").write_bytes(schedule_body)
    schedule = parse_page(schedule_body)
    schedule_titles = {linked_id(SESSION_LINK, link): link.xpath("normalize-space(.)")
                       for link in schedule.xpath('//a[starts-with(@href,"EventDetail.aspx?evt=")]')}
    if len(schedule_titles) < 1000:
        raise ValueError("The public schedule did not return the full timetable")
    search = parse_page(client.fetch(SEARCH))
    fields = hidden_fields(search)
    fields["ctl00$BodyContent$btnSearch"] = "Search"
    first_search = client.fetch(SEARCH, fields)
    presentations = {}
    sessions = {}
    for day in range(5):
        page = parse_page(first_search)
        if day:
            fields = hidden_fields(page)
            fields.update({
                "__EVENTTARGET": "ctl00$BodyContent$SearchResults$rtsDates",
                "__EVENTARGUMENT": json.dumps({"type": 0, "index": str(day)}),
                "ctl00_BodyContent_SearchResults_rtsDates_ClientState": json.dumps({
                    "selectedIndexes": [str(day)], "logEntries": [], "scrollState": {},
                }),
            })
            page = parse_page(client.fetch(SEARCH, fields))
        seen_pages = set()
        while True:
            active, = page.xpath('//div[@class="rmpView"]')
            page_sessions = []
            for box in active.xpath('.//div[@class="SearchResultsView"]'):
                header = box.xpath('./div/div[1]')[0]
                link, = header.xpath('.//a[starts-with(@href,"EventDetail.aspx?evt=")]')
                session_id = linked_id(SESSION_LINK, link)
                page_sessions.append(session_id)
                labels = {node.xpath("normalize-space(.)"): node.getparent().xpath('normalize-space(./span[2])')
                          for node in header.xpath('.//span[@class="FieldLabel"]')}
                sessions[session_id] = {
                    "schedule_title": schedule_titles.get(session_id),
                    "title": link.xpath("normalize-space(.)"),
                    "slot": box.xpath('normalize-space(./div/div[1]/div[1])'),
                    "fields": labels,
                }
                for item in box.xpath('.//a[starts-with(@href,"PresentationDetail.aspx?evdid=")]'):
                    owner = next(node for node in item.iterancestors("div") if node.get("class") == "SearchResultsView")
                    if owner is not box:
                        continue
                    item_id = linked_id(PRESENTATION_LINK, item)
                    prior_session = presentations.setdefault(item_id, session_id)
                    if prior_session != session_id:
                        raise ValueError(f"Presentation {item_id} is listed under multiple sessions")
            fingerprint = tuple(page_sessions)
            if not fingerprint or fingerprint in seen_pages:
                raise ValueError(f"Date tab {day + 1} returned an empty or repeated result page")
            seen_pages.add(fingerprint)
            next_page = active.xpath('.//a[contains(@href,"$dpPager$")][contains(.,"NextPage")]/@href')
            if not next_page:
                break
            action = re.fullmatch(r"javascript:__doPostBack\('([^']+)',''\)", next_page[0])
            if action is None:
                raise ValueError("The public search pager changed its postback format")
            fields = hidden_fields(page)
            fields.update({"__EVENTTARGET": action[1], "__EVENTARGUMENT": ""})
            page = parse_page(client.fetch(SEARCH, fields))
        print(f"Date tab {day + 1}: {len(seen_pages)} index pages, {len(presentations)} presentations so far", flush=True)
    index = {"schedule": schedule_titles, "sessions": sessions, "presentations": presentations}
    (directory / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    return index


def collect_page(client, directory, item_id):
    path = directory / f"{item_id}.html.gz"
    if path.exists():
        return item_id, None
    try:
        body = client.fetch(f"PresentationDetail.aspx?evdid={item_id}")
        page = parse_page(body)
        if not page.xpath('//h3') or not page.xpath('//a[starts-with(@href,"EventDetail.aspx?evt=")]'):
            return item_id, "Site returned no presentation detail"
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(gzip.compress(body, compresslevel=3))
        temporary.replace(path)
        return item_id, None
    except (ValueError, TimeoutError, URLError) as error:
        return item_id, str(error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".local/mirasmart"))
    parser.add_argument("--rate", type=float, default=10)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--index-only", action="store_true", help="refresh just the public search index")
    args = parser.parse_args()
    if args.rate <= 0 or args.workers <= 0:
        parser.error("rate and workers must be positive")
    args.cache.mkdir(parents=True, exist_ok=True)
    pages = args.cache / "pages"
    pages.mkdir(exist_ok=True)
    client = MiraSmart(args.rate)
    index_file = args.cache / "index.json"
    if args.index_only:
        collect_index(client, args.cache)
        return
    index = json.loads(index_file.read_text("utf-8")) if index_file.exists() else collect_index(client, args.cache)
    errors = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for count, (item_id, error) in enumerate(pool.map(lambda i: collect_page(client, pages, i),
                                                          index["presentations"]), 1):
            if error:
                errors[item_id] = error
            if count % 250 == 0 or count == len(index["presentations"]):
                print(f"Details processed: {count}/{len(index['presentations'])}, {len(errors)} errors", flush=True)
    (args.cache / "errors.json").write_text(json.dumps(errors, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
