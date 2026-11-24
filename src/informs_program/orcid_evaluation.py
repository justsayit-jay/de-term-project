"""Replay automatic proposals and independent reference decisions. Use --apply for reviewed DB links."""
import argparse
from collections import Counter
import csv
from datetime import datetime
import gzip
from hashlib import sha256
import json

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .orcid_match import DATA, SAMPLE, match_author, normalized, searches
from .orcid_pilot import (BUNDLE, ROOT, author_key, database_url, load_profile,
                          pilot_authors, upsert, validate_decision)


REPORT = ROOT / "reports/orcid_evaluation"


def metrics(rows):
    proposed = sum(bool(r["auto_orcid"]) for r in rows)
    known = sum(bool(r["reference_orcid"]) for r in rows)
    judged = [r for r in rows if r["auto_orcid"] and r["reference_orcid"]]
    correct = sum(r["auto_orcid"] == r["reference_orcid"] for r in judged)
    return {"rows": len(rows), "proposals": proposed, "confirmed_references": known,
            "agreement": correct, "wrong_id": len(judged) - correct,
            "unjudged_proposals": proposed - len(judged), "abstentions": len(rows) - proposed,
            "manual_only": known - len(judged), "unknown_reference": len(rows) - known,
            "judged_precision": correct / len(judged) if judged else None,
            "auto_proposal_rate": proposed / len(rows), "agreed_auto_link_rate": correct / len(rows),
            "reviewed_link_rate": known / len(rows),
            "recall_on_confirmed": correct / known if known else None}


def review_map(references):
    reviews = {author_key(r): r for r in references}
    if len(reviews) != len(references):
        raise ValueError("Duplicate reference author key")
    return reviews


def evaluate(talks, corpus, references):
    refs = review_map(references)
    rows = []
    used = set()
    for t in talks:
        urls = searches(t)
        used.update(urls)
        works = {w["doi"]: w for url in urls for w in corpus[url].get("works", [])}
        failed = [u for u in urls if "error" in corpus[u]]
        for index, a in enumerate(t["authors"]):
            key = t["source_ordinal"], t["presentation_order"], a["author_order"]
            ref = refs[key]
            if (t["session_code"], t["title"], a["raw_name"], a["raw_affiliation"]) != tuple(
                    ref[k] for k in ("session_code","title","raw_name","raw_affiliation")):
                raise ValueError(f"Reference does not match sample row {key}")
            m = match_author(t, index, works.values())
            if failed:
                m.update(orcid=None, reason="일부 검색 실패로 자동 판정 보류")
            if not ref["orcid_id"]:
                decision = "보류"
            elif not m["orcid"]:
                decision = "기준 검토에서 추가 확인"
            elif m["orcid"] == ref["orcid_id"]:
                decision = "자동 제안과 기준 검토 일치"
            else:
                decision = "자동 제안과 불일치, 기준 검토 적용"
            rows.append({"source_ordinal":key[0], "session_code":t["session_code"],
                         "presentation_order":key[1], "author_order":key[2], "raw_name":a["raw_name"],
                         "raw_affiliation":a["raw_affiliation"], "auto_orcid":m["orcid"], "auto_reason":m["reason"],
                         "reference_orcid":ref["orcid_id"], "reference_status":ref["status"],
                         "decision_path":decision,
                         "reference_reason":ref["reason"], "reference_urls":[s["url"] for s in ref["evidence"]],
                         "auto_evidence":m["evidence"], "search_urls":urls, "failed_queries":failed})
    if len(rows) != len(refs) or set(refs) != {author_key(r) for r in rows} or used != set(corpus):
        raise ValueError("Frozen inputs do not cover exactly the rows and searches in this split")
    return rows


def disjoint(pilot, holdout):
    def values(talks):
        return ({t["session_code"] for t in talks}, {normalized(t["title"]) for t in talks},
                {normalized(a["raw_name"]) for t in talks for a in t["authors"]})
    return all(a.isdisjoint(b) for a, b in zip(values(pilot), values(holdout)))


def apply_reviewed(conn, source_hash, rows, references, profiles, rule_hash):
    keys = {author_key(r) for r in rows}
    db = {author_key(a): a for a in pilot_authors(conn, source_hash, {r["session_code"] for r in rows})
          if author_key(a) in keys}
    refs = review_map(references)
    ids = {validate_decision(r) for r in references} - {None}
    if keys != db.keys() or keys != refs.keys() or ids != profiles.keys():
        raise ValueError("Reviews, profiles and snapshot author rows do not agree")
    changes = Counter()
    researcher_ids = {}
    match_rows = []
    for row in rows:
        key = author_key(row)
        author, ref = db[key], refs[key]
        if any(author[k] != ref[k] for k in ("raw_name", "raw_affiliation", "title","session_code")):
            raise ValueError(f"DB identity mismatch for {key}")
        oid = ref["orcid_id"]
        previous = conn.execute("""
            SELECT m.checked_at,m.status,r.orcid_id FROM informs.author_orcid_match m
            LEFT JOIN informs.researcher r ON r.id=m.researcher_id WHERE presentation_author_id=%s
            FOR UPDATE OF m""", (author["id"],)).fetchone()
        checked = datetime.fromisoformat(ref["checked_at"])
        if previous and (previous["checked_at"] > checked or
                         previous["orcid_id"] and previous["orcid_id"] != oid):
            raise ValueError(f"Review conflicts with a newer or verified decision for {key}")
        if oid and oid not in researcher_ids:
            if profiles[oid]["orcid_id"] != oid:
                raise ValueError("Profile key mismatch")
            existing = conn.execute("""
                SELECT r.id,max(s.observed_at) AS observed FROM informs.researcher r
                LEFT JOIN informs.orcid_sync_run s ON s.researcher_id=r.id AND s.status <> 'failed'
                WHERE r.orcid_id=%s GROUP BY r.id""",(oid,)).fetchone()
            if existing and existing["observed"] and existing["observed"] > datetime.fromisoformat(profiles[oid]["observed_at"]):
                researcher_ids[oid] = existing["id"]
            else:
                researcher_ids[oid] = load_profile(conn, profiles[oid], author["raw_name"], changes)
        evidence = {"reason":ref["reason"], "sources":ref["evidence"], "searches":ref["searches"],
                    "automatic":{"rule_sha256":rule_hash,"orcid_id":row["auto_orcid"],"reason":row["auto_reason"],
                                 "sources_by_candidate":row["auto_evidence"],"search_urls":row["search_urls"],
                                 "failed_queries":row["failed_queries"]}}
        match_rows.append((author["id"], ref["status"], researcher_ids.get(oid), "public_evidence" if oid else None,
                           ref["candidate_orcids"], Jsonb(evidence), checked))
    changes["author_orcid_match"] = upsert(conn, "author_orcid_match", ("presentation_author_id",),
        ("status","researcher_id","verification_method","candidate_orcids","evidence","checked_at"), match_rows)
    stored = conn.execute("""
        SELECT v.presentation_author_id,v.match_status,v.orcid_id,v.evidence FROM informs.presentation_author_with_orcid v
        WHERE v.presentation_author_id=ANY(%s)""", ([a["id"] for a in db.values()],)).fetchall()
    actual = {r["presentation_author_id"]:(r["match_status"],r["orcid_id"],r["evidence"]) for r in stored}
    expected = {db[key]["id"]:(ref["status"], ref["orcid_id"]) for key, ref in refs.items()}
    if ({aid:v[:2] for aid,v in actual.items()} != expected or
        any(actual[aid][2] != evidence.obj for aid,_,_,_,_,evidence,_ in match_rows)):
        raise ValueError("PostgreSQL links or evidence differ from the adjudicated decisions")
    return dict(changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(SAMPLE.read_text("utf-8"))
    pilot = json.loads(BUNDLE.read_text("utf-8"))
    reference = json.loads((DATA/"reference.json").read_text("utf-8"))
    source_hash = manifest["program_sha256"]
    if (source_hash != pilot["program_sha256"] or source_hash != reference["program_sha256"] or
        not disjoint(manifest["pilot"],manifest["holdout"]) or
        {r["orcid_id"] for r in reference["reviews"] if r["orcid_id"]} & set(pilot["profiles"])):
        raise ValueError("Evaluation splits have different snapshots or overlap")
    REPORT.mkdir(parents=True, exist_ok=True)
    rule_hash = sha256((ROOT/"src/informs_program/orcid_match.py").read_bytes().replace(b"\r\n",b"\n")).hexdigest()
    summary = {"program_sha256":source_hash,"rule_sha256":rule_hash}
    splits = {}
    for split, ref in [("pilot", pilot), ("holdout",reference)]:
        corpus = json.loads((DATA/f"{split}_search.json").read_text("utf-8"))
        rows = evaluate(manifest[split],corpus,ref["reviews"])
        summary[split] = metrics(rows) | {"sessions":len({r["session_code"] for r in rows}),
             "searches":len(corpus), "failed_searches":sum("error" in q for q in corpus.values()),
             "reference_statuses":dict(Counter(r["reference_status"] for r in rows))}
        splits[split] = rows
    if args.apply:
        profiles = json.loads(gzip.decompress((DATA/"profiles.json.gz").read_bytes()))
        with psycopg.connect(database_url(),row_factory=dict_row) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('informs.program.sample'))")
            parameters = (conn,source_hash,splits["holdout"],reference["reviews"],profiles,rule_hash)
            changed = apply_reviewed(*parameters)
            replay = apply_reviewed(*parameters)
            if any(replay.values()):
                raise ValueError("Identical replay modified DB rows")
            database = conn.execute("SELECT current_database() AS db").fetchone()["db"]
        print(json.dumps({"database":database,"changes":changed,"replay":replay}))
    for split, rows in splits.items():
        with (REPORT/f"{split}.csv").open("w",encoding="utf-8-sig",newline="") as stream:
            writer = csv.DictWriter(stream,fieldnames=rows[0].keys())
            writer.writeheader()
            for row in rows:
                writer.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in row.items()})
    (REPORT/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
