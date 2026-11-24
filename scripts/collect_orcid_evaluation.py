"""Freeze the session-disjoint sample or collect the two splits' Crossref search inputs."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row

from src.informs_program.orcid_match import DATA, SAMPLE, normalized, searches, select_holdout
from src.informs_program.orcid_pilot import BUNDLE, SESSIONS, database_url


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sample():
    pilot_bundle = json.loads(BUNDLE.read_text("utf-8"))
    with psycopg.connect(database_url(), row_factory=dict_row) as conn:
        rows = conn.execute("""
            SELECT s.source_ordinal,s.session_code,p.presentation_order,p.title,p.kind,
                   (s.starts_at AT TIME ZONE c.timezone)::date::text AS day,
                   a.author_order,a.raw_name,a.raw_affiliation,mp.detail_url
            FROM informs.presentation_author a JOIN informs.presentation p ON p.id=a.presentation_id
            JOIN informs.session s ON s.id=p.session_id JOIN informs.source_snapshot ss ON ss.id=s.snapshot_id
            JOIN informs.conference c ON c.id=ss.conference_id
            JOIN informs.mirasmart_presentation mp ON mp.presentation_id=p.id
            WHERE ss.sha256=%s AND c.slug='informs-annual-2026'
            ORDER BY s.source_ordinal,p.presentation_order,a.author_order
        """, (pilot_bundle["program_sha256"],)).fetchall()
    talks = {}
    for r in rows:
        t = talks.setdefault((r["source_ordinal"], r["presentation_order"]),
                             {k: v for k, v in r.items() if k not in ("author_order","raw_name","raw_affiliation")})
        t.setdefault("authors", []).append({k: r[k] for k in ("author_order","raw_name","raw_affiliation")})
    pilot = [t for t in talks.values() if t["session_code"] in SESSIONS]
    pool = [t for t in talks.values() if t["kind"] == "talk" and t["session_code"]
            and t["session_code"][0] in "SMTW" and t["day"]]
    holdout = select_holdout(pool, pilot)
    manifest = {"program_sha256": pilot_bundle["program_sha256"], "pilot": pilot, "holdout": holdout}
    if SAMPLE.exists() and json.loads(SAMPLE.read_text("utf-8")) != manifest:
        raise ValueError("Sample differs from frozen manifest")
    save(SAMPLE, manifest)


def retrieve(url):
    req = Request(url, headers={"User-Agent": "INFORMS-research-metadata/1.0", "Accept":"application/json"})
    for attempt in range(4):
        try:
            with urlopen(req, timeout=25) as response:
                return json.load(response)["message"]["items"]
        except (OSError, ValueError) as err:
            if attempt == 3 or isinstance(err, HTTPError) and err.code not in (429,500,502,503,504):
                raise
            delay = err.headers.get("Retry-After", "") if isinstance(err, HTTPError) else ""
            time.sleep(int(delay) if delay.isdigit() else 2 ** (attempt + 1))


def collect(split):
    manifest = json.loads(SAMPLE.read_text("utf-8"))
    tasks = manifest[split]
    by_url = defaultdict(set)
    for t in tasks:
        for url in searches(t):
            by_url[url].update(normalized(a["raw_name"]) for a in t["authors"])
    path = DATA / f"{split}_search.json"
    results = json.loads(path.read_text("utf-8")) if path.exists() else {}
    def one(url):
        try:
            items = retrieve(url)
        except (OSError, ValueError) as exc:
            return url, {"error": str(exc)}
        works = []
        for item in items:
            authors = [{"name":" ".join(filter(None, [a.get("given"),a.get("family")])),
                        "orgs":[v["name"] for v in a.get("affiliation",[]) if v.get("name")],
                        "orcid":a.get("ORCID")} for a in item.get("author", [])]
            if not any(normalized(a["name"]) in by_url[url] and a["orcid"] for a in authors):
                continue
            works.append({"doi":item["DOI"].lower(),"title":(item.get("title") or [""])[0],"authors":authors})
        return url, {"observed_at":datetime.now(timezone.utc).isoformat(), "returned":len(items),"works":works}
    pending = [url for url in by_url if url not in results or "error" in results[url]]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for url, result in pool.map(one, pending):
            results[url] = result
            save(path, results)
    print(split, len(results), "queries;", sum("error" in v for v in results.values()), "failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["sample","pilot","holdout"])
    stage = parser.parse_args().stage
    if stage == "sample":
        sample()
    else:
        collect(stage)
