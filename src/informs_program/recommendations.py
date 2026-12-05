"""Read-only, evidence-backed recommendations for the INFORMS 2026 program."""

import argparse
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import groupby
import json
import re
import unicodedata

import psycopg
from psycopg.rows import dict_row

from .__main__ import database_url
from .snapshot import ROOT


SQL_PATH = ROOT / "sql/recommend_interests.sql"
# Keep the SELECT columns and their Python reader on the same application version.
RANKING_SQL = SQL_PATH.read_text("utf-8")


# One canonical term per interest. Multi-word English interests are phrases.
TOPIC_ALIASES = {
    "manufacturing": ("제조", "제조업"),
    "scheduling": ("스케줄링", "일정계획", "일정 계획"),
    "supply chain": ("공급망", "공급사슬", "공급 사슬", "supply chains"),
    "optimization": ("최적화", "optimisation"),
    "machine learning": ("머신러닝", "머신 러닝", "기계학습", "기계 학습"),
    "reinforcement learning": ("강화학습", "강화 학습"),
    "predictive maintenance": ("예지보전", "예지 보전", "예측 정비"),
    "logistics": ("물류",),
    "inventory": ("재고", "inventories"),
    "auction": ("경매", "auctions"),
    "healthcare": ("헬스케어", "보건의료", "health care"),
}
CANONICAL = {name: topic for topic, aliases in TOPIC_ALIASES.items()
             for name in (topic, *aliases)}


class ProgramNotLoaded(Exception):
    """The database is reachable but has no snapshot for the requested conference."""


@dataclass(frozen=True)
class Evidence:
    topic: str
    kind: str
    session_ordinal: int | None
    presentation_order: int | None
    put_code: int | None
    field: str
    title: str
    excerpt: str
    url: str
    matched_text: str
    match_start: int


@dataclass(frozen=True)
class SessionInfo:
    source_ordinal: int
    code: str | None
    title: str
    room: str | None
    starts_at: str
    ends_at: str
    timezone: str
    url: str


@dataclass(frozen=True)
class SessionPick:
    rank: int
    session: SessionInfo
    matching_presentations: int
    eligible_presentations: int
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class ResearcherPick:
    """A program author with matching conference evidence and optional verified works."""

    rank: int
    author_key: str
    name: str
    affiliation: str | None
    orcid_id: str | None
    session: SessionInfo
    program_title: str
    program_url: str
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class Recommendations:
    interests: tuple[str, ...]
    snapshot_sha256: str | None = None
    eligible_sessions: int = 0
    eligible_researchers: int = 0
    session_candidates: int = 0
    researcher_candidates: int = 0
    sessions: tuple[SessionPick, ...] = ()
    researchers: tuple[ResearcherPick, ...] = ()


def normalize_interests(raw: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", raw).casefold()
    topics = []
    for part in re.split(r"[,;\n]+", normalized):
        phrase = " ".join(re.sub(r"[-‐‑–]", " ", part).split())
        if not any(char.isalnum() for char in phrase):
            continue
        words = phrase.split()
        if phrase not in CANONICAL and all(word in CANONICAL for word in words):
            topics.extend(CANONICAL[word] for word in words)
        else:
            topics.append(CANONICAL.get(phrase, phrase))
    return tuple(dict.fromkeys(topics))


def interest_pattern(topic: str) -> str:
    variants = (topic, *TOPIC_ALIASES.get(topic, ()))
    phrases = ["[-[:space:]‐‑–]+".join(re.escape(word) for word in variant.split()) for variant in variants]
    return "(?<![[:alnum:]_])(?:" + "|".join(phrases) + ")(?![[:alnum:]_])"


def query_parameters(topics: tuple[str, ...], excluded_author_keys: tuple[str, ...] = ()) -> dict:
    return {"topics": list(topics), "patterns": [interest_pattern(topic) for topic in topics],
            "excluded_author_keys": sorted({key for key in excluded_author_keys if key})}


def source_evidence(row) -> Evidence:
    text = row["source_text"]
    matched = row["matched_text"]
    # PostgreSQL offsets count characters from one, including non-ASCII text.
    position = row["match_position"] - 1
    start, end = 0, len(text)
    if row["field"] == "abstract":
        start = max(0, position - 65)
        end = min(len(text), position + len(matched) + 95)
    prefix = "…" if start else ""
    excerpt = prefix + text[start:end] + ("…" if end < len(text) else "")
    return Evidence(
        topic=row["topic"], kind=row["kind"], session_ordinal=row["evidence_session_ordinal"],
        presentation_order=row["presentation_order"], put_code=row["put_code"], field=row["field"],
        title=row["title"], excerpt=excerpt, url=row["url"], matched_text=matched,
        match_start=position - start + len(prefix),
    )


def recommend(interests: str, *, excluded_author_keys: tuple[str, ...] = (),
              excluded_orcids: tuple[str, ...] = ()) -> Recommendations:
    topics = normalize_interests(interests)
    if not topics:
        return Recommendations(interests=())
    with psycopg.connect(database_url(), row_factory=dict_row, connect_timeout=5,
                         options="-c default_transaction_read_only=on -c statement_timeout=20000") as conn:
        rows = conn.execute(RANKING_SQL, query_parameters(topics, excluded_author_keys + excluded_orcids)).fetchall()
    if not rows:
        raise ProgramNotLoaded()

    sessions, researchers = [], []
    counts = {"session": 0, "researcher": 0}
    for (category, _), records in groupby(rows, key=lambda row: (row["category"], row["rank"])):
        if category is None:  # The snapshot exists but there were no matches.
            continue
        witnesses = list(records)
        row = witnesses[0]
        counts[category] = row["candidates"]
        session = SessionInfo(
            source_ordinal=row["session_ordinal"], code=row["session_code"], title=row["session_title"],
            room=row["room"], starts_at=row["local_start"].isoformat(timespec="minutes"),
            ends_at=row["local_end"].isoformat(timespec="minutes"), timezone=row["timezone"], url=row["session_url"],
        )
        evidence = tuple(source_evidence(witness) for witness in witnesses)
        if category == "session":
            sessions.append(SessionPick(row["rank"], session, row["matching_talks"], row["eligible_talks"], evidence))
        else:
            researchers.append(ResearcherPick(
                rank=row["rank"], author_key=row["author_key"], name=row["display_name"], affiliation=row["raw_affiliation"],
                orcid_id=row["orcid_id"], session=session, program_title=row["program_title"],
                program_url=row["program_url"], evidence=evidence,
            ))
    return Recommendations(
        interests=topics, snapshot_sha256=rows[0]["sha256"],
        eligible_sessions=rows[0]["eligible_sessions"], eligible_researchers=rows[0]["eligible_researchers"],
        session_candidates=counts["session"], researcher_candidates=counts["researcher"],
        sessions=tuple(sessions), researchers=tuple(researchers),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Export the same recommendations and source evidence shown in the app.")
    parser.add_argument("profiles", nargs="+", help="One interest profile per argument, e.g. 'manufacturing, scheduling'.")
    args = parser.parse_args()
    profiles = []
    for raw in args.profiles:
        result = recommend(raw)
        profiles.append({"input": raw, "parameters": query_parameters(result.interests), **asdict(result)})
    report = {"sql": SQL_PATH.relative_to(ROOT).as_posix(),
              "sql_sha256": sha256(RANKING_SQL.encode("utf-8")).hexdigest(),
              "profiles": profiles}
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
