"""An attendee's profile and the presentations it leads to. Shared by the profile page and its evaluation.

Claude interviews the attendee, one question at a time, and writes what they are looking for as search
keywords. The profile is stored in attendee.profile (sql/attendee_profile.sql), a schema of the app's own
beside the program data. Recommending uses no model: the keywords find presentations by full-text search,
the rarer keywords counting more, and every presentation is then ranked by how close its abstract is to
those found.

The pages put the repository root on sys.path before importing this module.
"""

import json
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app.agent import FOUND, MODEL
from app.program import toward

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "sql/attendee_profile.sql"
EVALUATION = ROOT / "data/evaluation/profiles.json"
QUESTIONS = 4  # questions one interview may ask, the opening one included
OPENING = ("What do you work on, or what would you like to find at this meeting? Name the problems, methods or "
           "application areas you care about, in any language.")

INTERVIEWER = """\
You interview an attendee of the INFORMS Annual Meeting 2026 (operations research, management science and \
analytics) to learn what they want to find there. A full-text search of presentation titles and abstracts \
will use what you write, so the aim is terms specific enough to search with.

Each turn you receive the questions asked so far with the attendee's answers, and you return either the next \
question or the profile.
- Ask one short question at a time, in the language the attendee answers in, about the problems, methods or \
application areas they care about. Ask only what the answers leave too broad to search with: "optimization" \
or "machine learning" alone matches half the program, so ask which kind, or applied to what.
- Never ask who the attendee is. Leave any name, employer, email or other personal detail they offer out of \
the profile.
- At most {limit} questions are asked in one interview, the first one included. Return the profile as soon as \
the answers are specific enough, and always when no question is left.

To ask, set question and leave summary empty and keywords an empty list. To return the profile, leave \
question empty and set:
summary: one or two sentences in English on what the attendee is looking for.
keywords: 4 to 10 English terms or short phrases that would literally appear in the titles or abstracts \
wanted. Translate other languages, add the standard technical terms and close synonyms, and leave out words \
nearly every talk at this meeting contains, such as "optimization" or "model", unless they are part of a more \
specific phrase."""

# Interviews first, newest first, then the evaluation profiles in the order of their file.
PROFILES = """\
SELECT id, source, label, summary, keywords, answers, model, created_at
FROM attendee.profile
ORDER BY source = 'evaluation', CASE WHEN source = 'evaluation' THEN id ELSE -id END"""

STORE = """\
INSERT INTO attendee.profile (source, label, summary, keywords, answers, model)
VALUES (%(source)s, %(label)s, %(summary)s, %(keywords)s, %(answers)s, %(model)s)
RETURNING id"""

# An evaluation profile that is already loaded is brought in line with its file.
RELOAD = """\
UPDATE attendee.profile
SET summary = %(summary)s, keywords = %(keywords)s, answers = %(answers)s, model = %(model)s
WHERE label = %(label)s"""

# The presentations that hold a profile's keywords, each keyword as a phrase of the title or abstract, under
# the conditions of the assistant's search (app/agent.py, SEARCH). A keyword that few presentations hold says
# more about what is wanted than one that many hold: a keyword held by k of the n presentations counts
# ln(n / k), and a presentation scores the sum over the keywords it holds.
MATCHES = """\
WITH documents AS MATERIALIZED (
    SELECT p.presentation_id,
           setweight(to_tsvector('english', p.title), 'A')
               || setweight(to_tsvector('english', coalesce(p.abstract, '')), 'B') AS vector
    FROM informs.presentation_with_mirasmart p
    JOIN informs.session s ON s.id = p.session_id
    WHERE p.program_status NOT IN ('no_show', 'cancelled')
      AND s.status IS DISTINCT FROM 'cancelled'
), matches AS (
    SELECT k.keyword, d.presentation_id, ts_rank_cd(d.vector, q.query) AS density
    FROM (SELECT DISTINCT unnest(%(keywords)s::text[])) AS k(keyword)
    CROSS JOIN LATERAL phraseto_tsquery('english', k.keyword) AS q(query)
    JOIN documents d ON d.vector @@ q.query
), rarity AS (
    SELECT keyword, ln((SELECT count(*) FROM documents)::float / count(*)) AS weight
    FROM matches
    GROUP BY keyword
)
SELECT m.presentation_id, round(sum(r.weight)::numeric, 2) AS score,
       array_agg(m.keyword ORDER BY r.weight DESC, m.keyword) AS matched
FROM matches m
JOIN rarity r USING (keyword)
GROUP BY m.presentation_id
ORDER BY sum(r.weight) DESC, sum(m.density) DESC, m.presentation_id
LIMIT %(limit)s"""


class Turn(BaseModel):
    question: str
    summary: str
    keywords: list[str]


def interview(client, asked, last=False):
    """The model's next step after the answers so far: a Turn that holds the next question, or the profile.

    asked: the questions and the answers given, in order. last: no question may follow these.
    """
    told = "\n\n".join(f"Question {number}: {question}\nAnswer: {reply}"
                       for number, (question, reply) in enumerate(asked, 1))
    message = client.messages.parse(
        model=MODEL, max_tokens=1024, output_format=Turn, system=INTERVIEWER.format(limit=QUESTIONS),
        messages=[{"role": "user", "content": told + (
            "\n\nNo question is left. Return the profile." if last
            else f"\n\n{len(asked)} of at most {QUESTIONS} questions are asked.")}])
    turn = message.parsed_output if message.stop_reason == "end_turn" else None
    if turn and last:
        turn.question = ""
    if not turn or not (turn.question or turn.keywords):
        raise ValueError("The model returned neither a question nor keywords.")
    return turn


def prepare(url):
    """Create attendee.profile where it is missing and load the evaluation profiles into it."""
    saved = json.loads(EVALUATION.read_text("utf-8"))
    with psycopg.connect(url, connect_timeout=5) as conn:
        conn.execute(SCHEMA.read_text("utf-8"))
        for profile in saved["profiles"]:
            row = {"source": "evaluation", "label": profile["label"], "summary": profile["summary"],
                   "keywords": profile["keywords"], "model": saved["keywords_by"]["model"],
                   "answers": Jsonb([{"question": OPENING, "answer": profile["answer"]}])}
            if not conn.execute(RELOAD, row).rowcount:
                conn.execute(STORE, row)


def save(url, turn, asked):
    """Store the profile an interview ended with. Returns its id."""
    with psycopg.connect(url, connect_timeout=5) as conn:
        return conn.execute(STORE, {
            "source": "interview", "label": None, "summary": turn.summary, "keywords": turn.keywords, "model": MODEL,
            "answers": Jsonb([{"question": question, "answer": reply} for question, reply in asked])}).fetchone()[0]


def recommend(query, vectors, keywords, count):
    """Presentations for a profile's keywords by two methods, best first: (found, close, scores).

    found: the rows of MATCHES, the presentations that hold the keywords. close: every presentation with an
    abstract, ranked by how near it is to those found taken together, with its score; empty when the
    keywords find nothing or the abstract vectors are not built.
    """
    found = query(MATCHES, {"keywords": keywords, "limit": FOUND})
    close, scores = toward(*vectors, found.presentation_id.tolist(), count) if vectors is not None else ([], [])
    return found, close, scores
