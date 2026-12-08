"""Compare two ways of recommending presentations for a profile: keyword search alone (app/attendee.py,
MATCHES), and abstracts ranked by how close they are to what the keywords found.

    python scripts/evaluate_recommendations.py               load the profiles, compare, write reports/recommendation/
    python scripts/evaluate_recommendations.py --interview   first have the model write every profile's keywords again

The profiles are data/evaluation/profiles.json: an attendee's answer to the profile page's opening question,
the summary and keywords the interview model drew from it, and the program tracks that count as relevant.
They are loaded into attendee.profile and read back from there, as the profile page reads them. --interview
calls the Anthropic API once per profile (ANTHROPIC_API_KEY, or .local/anthropic-api-key) and rewrites the
file; without it no model is called. The database is chosen as for the other commands.

A recommended presentation counts as relevant when its primary track contains one of the profile's
relevant_tracks. Tracks are how the program groups sessions, so a fitting presentation scheduled in another
track, or in the Job Market Showcase, counts as a miss: the precision here is a floor, to compare the two
methods on equal terms and not a measure of how useful the recommendations are. base_rate is the share of
all presentations in the relevant tracks, which is what picking at random would score.
"""

import csv
from datetime import date
import json
from pathlib import Path
import sys

import pandas as pd
import psycopg

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.agent import FOUND, MODEL, api_key  # noqa: E402
from app.attendee import EVALUATION, OPENING, interview, prepare, recommend  # noqa: E402
from app.program import embeddings  # noqa: E402
from scripts.build_abstract_embeddings import MODEL as EMBEDDING_MODEL  # noqa: E402
from src.informs_program.__main__ import database_url  # noqa: E402

REPORTS = ROOT / "reports/recommendation"
TOP = 5
LOADED = "SELECT label, keywords FROM attendee.profile WHERE source = 'evaluation' ORDER BY id"
# The presentations the keyword search can return, with what the report says about each.
PROGRAM = """\
SELECT p.presentation_id, p.title, p.session_code, coalesce(p.primary_track, '') AS track
FROM informs.presentation_with_mirasmart p
JOIN informs.session s ON s.id = p.session_id
WHERE p.program_status NOT IN ('no_show', 'cancelled')
  AND s.status IS DISTINCT FROM 'cancelled'"""
SNAPSHOT = "SELECT sha256 FROM informs.source_snapshot ORDER BY retrieved_at DESC LIMIT 1"


def relevant(track, wanted):
    return any(part.lower() in track.lower() for part in wanted)


def write_keywords(saved):
    """Have the interview model write each profile's summary and keywords from its answer."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key())
    for profile in saved["profiles"]:
        turn = interview(client, [(OPENING, profile["answer"])], last=True)
        profile.update(summary=turn.summary, keywords=turn.keywords)
    saved["keywords_by"] = {"model": MODEL, "on": date.today().isoformat()}
    EVALUATION.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + "\n", "utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    saved = json.loads(EVALUATION.read_text("utf-8"))
    if "--interview" in sys.argv[1:]:
        write_keywords(saved)
    wanted = {profile["label"]: profile["relevant_tracks"] for profile in saved["profiles"]}
    prepare(database_url())
    with psycopg.connect(database_url(), connect_timeout=5, options="-c default_transaction_read_only=on") as conn:
        def query(sql, params=None):
            cursor = conn.execute(sql, params)
            return pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])

        program = query(PROGRAM).set_index("presentation_id")
        vectors = embeddings(query)
        if vectors is None:
            raise SystemExit("The abstract vectors are missing or out of date. Run scripts/build_abstract_embeddings.py.")
        items, by_profile = [], []
        for label, keywords in query(LOADED).itertuples(index=False):
            found, close, scores = recommend(query, vectors, keywords, TOP)
            share = {}
            for method, ids, marks in (("keyword", found.presentation_id.tolist()[:TOP], [None] * TOP),
                                       ("abstract", close, scores)):
                hits = [relevant(program.track[item], wanted[label]) for item in ids]
                share[method] = sum(hits) / TOP
                items += [(label, method, rank, item, mark and round(mark, 3), hit, *program.loc[item])
                          for rank, (item, mark, hit) in enumerate(zip(ids, marks, hits), 1)]
            by_profile.append({"label": label, "keywords": keywords, "relevant_tracks": wanted[label],
                               "base_rate": round(program.track.map(lambda track: relevant(track, wanted[label])).mean(), 3),
                               **share})
        summary = {
            "program_sha256": query(SNAPSHOT).iat[0, 0], "keywords_by": saved["keywords_by"],
            "embedding_model": EMBEDDING_MODEL, "profiles": len(by_profile), "top": TOP, "keyword_seeds": FOUND,
            "precision": {method: round(sum(profile[method] for profile in by_profile) / len(by_profile), 3)
                          for method in ("keyword", "abstract")},
            "base_rate": round(sum(profile["base_rate"] for profile in by_profile) / len(by_profile), 3),
            "by_profile": by_profile}
    REPORTS.mkdir(parents=True, exist_ok=True)
    with (REPORTS / "items.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["profile", "method", "rank", "presentation_id", "similarity", "relevant", "title",
                         "session_code", "track"])
        writer.writerows(items)
    (REPORTS / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"{'profile':<30}{'base rate':>10}{'keyword':>9}{'abstract':>10}   precision in the top {TOP}")
    for profile in by_profile:
        print(f"{profile['label']:<30}{profile['base_rate']:>10.3f}{profile['keyword']:>9.1f}{profile['abstract']:>10.1f}")
    print(f"{'mean':<30}{summary['base_rate']:>10.3f}{summary['precision']['keyword']:>9.3f}"
          f"{summary['precision']['abstract']:>10.3f}")


if __name__ == "__main__":
    main()
