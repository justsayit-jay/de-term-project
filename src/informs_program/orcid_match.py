"""Conservative, deterministic ORCID proposals from publisher-deposited author slots."""
from collections import Counter, defaultdict
from hashlib import sha256
import re
import unicodedata
from urllib.parse import urlencode

from .orcid_pilot import ROOT, canonical_orcid


DATA = ROOT / "data/raw/orcid/evaluation"
SAMPLE = DATA / "sample.json"


def search_url(**params):
    return "https://api.crossref.org/works?" + urlencode(dict(params, rows=10, select="DOI,title,author"))


def searches(talk):
    names = [a["raw_name"] for a in talk["authors"]]
    urls = [search_url(**{"query.title": talk["title"], "query.author": names[0]})]
    for i, author in enumerate(talk["authors"]):
        if author["raw_affiliation"]:
            urls.append(search_url(**{"query.author": names[i], "query.affiliation": author["raw_affiliation"].split(",")[0]}))
        if len(names) > 1:
            peer = names[1 if i == 0 else 0]
            urls.append(search_url(**{"query.author": names[i], "query.bibliographic": peer + " " + talk["title"]}))
    return list(dict.fromkeys(urls))


def normalized(value):
    value = unicodedata.normalize("NFKD", value or "").casefold()
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in value if not unicodedata.combining(c))))


def full_name(value):
    parts = normalized(value).split()
    return len(parts) >= 2 and len(parts[0]) > 1 and len(parts[-1]) > 1


def institution_parts(value):
    parts = {normalized(part) for part in re.split(r"[,;|]", value or "")}
    generic = {"university of california", "university of texas", "state university of new york", "northeastern university"}
    aliases = {"ubc":"university of british columbia","postech":"pohang university of science and technology",
               "unist":"ulsan national institute of science and technology"}
    parts.update(aliases[k] for k in aliases if k in parts)
    units = {p.removeprefix("the ") for p in parts if p.removeprefix("the ") not in generic and (
        ("university" in p.split() or "institute" in p.split() or "universitat" in p.split()
         or "universite" in p.split() or "universidad" in p.split() or "polytechnic" in p.split())
        and len(p.split()) >= 2)}
    if "northeastern university" in parts:
        units.update("northeastern university " + city for city in ("boston", "shenyang")
                     if city in normalized(value).split())
    return units


def topic_pairs(title):
    stop = set("using with under from learning approach methods models model optimal optimization analysis based framework data driven problem".split())
    tokens = normalized(title).split()
    return {f"{a} {b}" for a, b in zip(tokens, tokens[1:])
            if len(a) > 3 and len(b) > 3 and a not in stop and b not in stop}


def similar_title(left, right):
    a, b = normalized(left), normalized(right)
    x, y = set(a.split()), set(b.split())
    return len(x) >= 4 and len(y) >= 4 and (a == b or len(x & y) / len(x | y) >= 0.85)


def match_author(talk, index, works):
    author = talk["authors"][index]
    name = normalized(author["raw_name"])
    if sum(normalized(a["raw_name"]) == name for a in talk["authors"]) != 1:
        return {"orcid": None, "reason": "한 발표에 같은 전체 이름이 두 번 나타나 저자 위치가 모호함",
                "candidates": [], "evidence": {}}
    team = {normalized(a["raw_name"]) for a in talk["authors"] if full_name(a["raw_name"])} - {name}
    orgs = institution_parts(author["raw_affiliation"])
    evidence = defaultdict(dict)
    for w in works:
        slots = [a for a in w["authors"] if normalized(a["name"]) == name]
        if len(slots) != 1 or not full_name(name) or not slots[0]["orcid"]:
            continue
        slot = slots[0]
        try:
            oid = canonical_orcid(slot["orcid"])
        except ValueError:
            continue
        peers = sorted(team & {normalized(a["name"]) for a in w["authors"]})
        affiliation = sorted(orgs & {p for s in slot["orgs"] for p in institution_parts(s)})
        title = similar_title(talk["title"], w["title"])
        evidence[oid][w["doi"]] = {"doi": w["doi"], "title": w["title"], "peers": peers,
                                   "affiliation": affiliation, "title_match": title}
    supported, contextual = {}, []
    for oid, by_doi in evidence.items():
        signals = by_doi.values()
        if any(s["peers"] or s["affiliation"] or s["title_match"] for s in signals):
            contextual.append(oid)
        if any((s["title_match"] and (s["peers"] or s["affiliation"])) or
               (s["peers"] and s["affiliation"]) for s in signals):
            supported[oid] = "출판사 저자란의 iD와 발표 제목·공저자·저자 소속 중 두 가지 이상이 같은 논문에서 일치"
        else:
            institution_titles = {normalized(s["title"]) for s in signals if s["affiliation"]}
            if len(institution_titles) >= 2 and any(topic_pairs(talk["title"]) & topic_pairs(t) for t in institution_titles):
                supported[oid] = "서로 다른 제목·DOI 두 건에 같은 저자 iD와 학회 소속이 있고 발표와 연속 주제어가 겹침"
    oid = next(iter(supported)) if len(contextual) == len(supported) == 1 else None
    if oid:
        reason = supported[oid]
    elif len(contextual) > 1:
        reason = "발표 맥락과 겹치는 서로 다른 iD가 있어 보류"
    elif evidence:
        reason = "동명 저자 iD는 있으나 한 논문에서 일치한 제목·공저자·소속 근거가 부족"
    else:
        reason = "검색한 논문에서 정확한 전체 이름의 저자란에 유효한 iD를 찾지 못함"
    return {"orcid": oid, "reason": reason, "candidates": sorted(evidence),
            "evidence": {k: list(v.values()) for k, v in evidence.items()}}


def select_holdout(talks, pilot, per_day=3):
    names = {normalized(a["raw_name"]) for t in pilot for a in t["authors"]}
    titles = {normalized(t["title"]) for t in pilot}
    sessions = {t["session_code"] for t in pilot}
    counts, sample = Counter(), []
    def rank(t):
        key = f"informs-orcid-holdout-v1/{t['source_ordinal']}/{t['presentation_order']}"
        return sha256(key.encode()).digest()
    for t in sorted(talks, key=rank):
        people = {normalized(a["raw_name"]) for a in t["authors"]}
        if (counts[t["day"]] >= per_day or t["session_code"] in sessions or
                normalized(t["title"]) in titles or names & people):
            continue
        sample.append(t)
        counts[t["day"]] += 1
        names.update(people)
        titles.add(normalized(t["title"]))
        sessions.add(t["session_code"])
    return sorted(sample, key=lambda t: (t["day"], t["source_ordinal"], t["presentation_order"]))
