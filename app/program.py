"""People of the INFORMS 2026 program, told apart by more than their name. Shared by the dashboard pages.

The program lists authors as text: a name and an affiliation on each item. Two listings of one name are
taken as one person when they are on the same item, share a co-author or name the same institution.
docs/person_resolution.md gives the rules, what they were checked against and what they cannot see.

    python app/program.py     what the rules decide on the loaded program, with every inexact match listed
"""

from collections import Counter, defaultdict, deque
from functools import lru_cache
from itertools import combinations
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.build_abstract_embeddings import CACHE, FINGERPRINT  # noqa: E402
from src.informs_program.orcid_match import institution_parts, normalized  # noqa: E402

MENTIONS = """\
SELECT id AS mention_id, presentation_id, raw_name, coalesce(raw_affiliation, '') AS raw_affiliation
FROM informs.presentation_author
ORDER BY id"""

# University systems whose bare name does not say which campus, as in orcid_match.institution_parts.
SYSTEMS = {"university of california", "university of texas", "state university of new york"}
SHORT = {"univ": "university", "uc": "university of california", "ut": "university of texas", "penn": "pennsylvania",
         **dict.fromkeys(("universite", "universidad", "universita", "universitat", "universidade"), "university"),
         # The aliases orcid_match.institution_parts knows.
         "ubc": "university of british columbia", "postech": "pohang university of science and technology",
         "unist": "ulsan national institute of science and technology"}
COMPANY = {"inc", "llc", "ltd", "co", "corp", "gmbh"}
# Words that say what kind of institution it is: "Georgia Tech" is not "University of Georgia".
KINDS = {"state", "college", "tech", "institute", "polytechnic", "national", "academy"}
FILLER = {"of", "the", "at", "and", "for", "in", "de", "la", "del", "di", "da", "a", "school", "department", "dept"}
# A name no evidence joins is split into people when at least this many names in the program share its surname.
COMMON_SURNAME = 10
REASONS = ["same item", "same text", "co-author", "spelling", "acronym", "wording"]  # surest first


def clean(part):
    """Lower case without accents or punctuation, with the common short forms written out."""
    return " ".join(SHORT.get(word, word) for word in normalized(part).split()).removeprefix("the ")


def institutions(affiliation):
    """The parts of an affiliation that name an institution, as written; the one to show a person by comes last.

    The long form is "[department,] institution, city, [state,] country". Only its institution is kept: from
    the university, where one is named, to the last part before the city, so that a campus or school written
    after the university stays with it ("University of Tennessee, Knoxville, Knoxville, TN, United States").
    """
    units, named = institution_parts(affiliation), []

    def university(part):  # "Institute for ..." and "Institute of ..." are parts of a university
        return normalized(part).removeprefix("the ") in units and not normalized(part).startswith("institute ")

    for one in re.split(r"[;|]", affiliation):
        parts = [part.strip() for part in one.split(",") if normalized(part)]
        long = len(parts) > 2
        if long:
            country = 2 if normalized(parts[-1]).endswith("republic of") else 1  # "Korea, Republic of"
            state = len(parts) > country + 2 and len(normalized(parts[-country - 1])) == 2
            parts = parts[:max(1, len(parts) - country - state - 1)]
        kept = []
        for part in parts:
            if clean(part) in COMPANY:
                continue
            if kept and clean(kept[-1]) in SYSTEMS:
                kept[-1] += ", " + part  # "University of California, Berkeley"
            else:
                kept.append(part)
        if long and kept:
            first = max((index for index, part in enumerate(kept) if university(part)), default=len(kept) - 1)
            kept = [", ".join(kept[first:])]
        named += sorted(kept, key=university)
    return named


def slip(a, b):
    """One word misspelt as the other: the same letters in another order, or one letter more or less."""
    short, long = sorted((a, b), key=len)
    return len(short) > 4 and (sorted(a) == sorted(b) or (
        len(long) - len(short) == 1 and any(long[:cut] + long[cut + 1:] == short for cut in range(len(long)))))


def acronym(text):
    return "".join(word[0] for word in text.split() if word not in ("of", "the", "and", "at", "for", "in", "de"))


def worded(text):
    """The words that name an institution, and the words that say what kind it is."""
    words = text.replace("institute of technology", "tech").split()
    kinds = {word for word in words if word in KINDS}
    if "university" in words:  # Washington University is not University of Washington
        kinds.add("university of" if words[0] == "university" and words[1:2] and words[1] in FILLER else "university")
    return {word for word in words if word not in FILLER | KINDS | {"university"}}, kinds


@lru_cache(maxsize=None)
def same_institution(a, b):
    """How two cleaned institution names agree: "same text", "spelling", "acronym", "wording", or None."""
    if a == b:
        return "same text"
    words_a, words_b = a.split(), b.split()
    differ = [pair for pair in zip(words_a, words_b) if pair[0] != pair[1]]
    if a.replace(" ", "") == b.replace(" ", "") or (
            len(words_a) == len(words_b) and len(differ) == 1 and slip(*differ[0])):
        return "spelling"
    if any(len(acronym(full)) > 2 and acronym(full) in short for short, full in ((words_a, b), (words_b, a))):
        return "acronym"  # "MIT", and also "MIT Sloan"
    if a not in SYSTEMS and b not in SYSTEMS:
        (names_a, kinds_a), (names_b, kinds_b) = worded(a), worded(b)
        # The kind words must agree, though either name may leave them out or drop a closing "University".
        if names_a and names_b and (names_a <= names_b or names_b <= names_a) and (
                not kinds_a or not kinds_b or kinds_a ^ kinds_b <= {"university"}):
            return "wording"
    return None


def evidence(mentions):
    """Each pair of listings of one name with a reason to take them as one person, one row per pair and reason."""
    names = [normalized(name) for name in mentions.raw_name]
    places = [frozenset(map(clean, institutions(affiliation))) for affiliation in mentions.raw_affiliation]
    items, ids = list(mentions.presentation_id), list(mentions.mention_id)
    on_item, listings = defaultdict(set), defaultdict(list)
    for row, name in enumerate(names):
        on_item[items[row]].add(name)
        listings[name].append(row)
    found = []
    for name, rows in listings.items():
        for a, b in combinations(rows, 2):
            if items[a] == items[b]:
                found.append((name, ids[a], ids[b], "same item", ""))
                continue
            shared = (on_item[items[a]] & on_item[items[b]]) - {name}
            if shared:
                found.append((name, ids[a], ids[b], "co-author", min(shared)))
            agree = [(same_institution(*sorted((x, y))), *sorted((x, y))) for x in places[a] for y in places[b]]
            agree = [match for match in agree if match[0]]
            if agree:
                reason, x, y = min(agree, key=lambda match: (REASONS.index(match[0]), match[1:]))
                found.append((name, ids[a], ids[b], reason, x if x == y else f"{x} = {y}"))
    return pd.DataFrame(found, columns=["name", "a", "b", "reason", "detail"])


def groups(ids, pairs):
    """Union-find: each id mapped to one id of its group, given the pairs that belong together."""
    parent = {item: item for item in ids}

    def top(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for a, b in pairs:
        parent[top(a)] = top(b)
    return {item: top(item) for item in ids}


def resolve(mentions, pairs=None):
    """The listings with the person each belongs to, and one row per person.

    Listings of one name that evidence() joins are one person. Where it leaves a name in several groups,
    a common surname is split into one person per group, labelled with the institution, and a rarer name
    stays one person marked unconfirmed.
    """
    pairs = evidence(mentions) if pairs is None else pairs
    group = groups(mentions.mention_id, zip(pairs.a, pairs.b))
    names = [normalized(name) for name in mentions.raw_name]
    written, affiliations, items = list(mentions.raw_name), list(mentions.raw_affiliation), list(mentions.presentation_id)
    places = [(institutions(affiliation) or ["No affiliation given"])[-1] for affiliation in affiliations]
    rows_of = defaultdict(lambda: defaultdict(list))
    for row, mention in enumerate(mentions.mention_id):
        rows_of[names[row]][group[mention]].append(row)
    surnames = Counter(name.rpartition(" ")[2] for name in rows_of)

    def usual(values):
        return Counter(values).most_common(1)[0][0]

    person, people = [None] * len(mentions), []
    for name, parts in rows_of.items():
        every = [row for part in parts.values() for row in part]
        split = len(parts) > 1 and surnames[name.rpartition(" ")[2]] >= COMMON_SURNAME
        for part in parts.values() if split else [every]:
            label = usual(written[row] for row in every) + (f" ({usual(places[row] for row in part)})" if split else "")
            for row in part:
                person[row] = label
            people.append((label, name, usual(affiliations[row] for row in part) or "No affiliation given",
                           len({items[row] for row in part}), " | ".join(sorted({places[row] for row in part})),
                           split, len(parts) > 1 and not split))
    people = pd.DataFrame(people, columns=["person", "name", "affiliation", "program_items", "listed_with",
                                           "split", "unconfirmed"])
    return (mentions.assign(name=names, person=person),
            people.sort_values("person", key=lambda column: column.str.casefold()).set_index("person"))


def coauthors(listed):
    """Who is listed with whom: {person: {co-author: [the program items they share]}}."""
    on_item = defaultdict(set)
    for item, person in zip(listed.presentation_id, listed.person):
        on_item[item].add(person)
    links = defaultdict(dict)
    for item, people in on_item.items():
        for a, b in combinations(sorted(people), 2):
            links[a].setdefault(b, []).append(item)
            links[b].setdefault(a, []).append(item)
    return dict(links)


def spread(start, links):
    """Breadth-first search: every reachable person mapped to the person one hop closer to start."""
    closer = {start: None}
    queue = deque([start])
    while queue:
        person = queue.popleft()
        for coauthor in links.get(person, ()):
            if coauthor not in closer:
                closer[coauthor] = person
                queue.append(coauthor)
    return closer


def embeddings(query):
    """Item ids and unit vectors from scripts/build_abstract_embeddings.py, or None when missing or out of date."""
    if not CACHE.exists():
        return None
    with np.load(CACHE) as saved:
        if saved["fingerprint"].item() != query(FINGERPRINT).iat[0, 0]:
            return None
        return saved["presentation_ids"], saved["embeddings"]


def closest(ids, vectors, own, count):
    """The items closest in abstract to any of the items in `own`: their ids, the own item each is closest to, the scores."""
    row_of = {item: row for row, item in enumerate(ids.tolist())}
    rows = [row_of[item] for item in own if item in row_of]
    if not rows:
        return [], [], []
    scores = vectors @ vectors[rows].T
    scores[rows] = -1  # never one of the own items
    best = scores.max(axis=1)
    top = np.argsort(-best, kind="stable")[:count]
    return ([int(ids[row]) for row in top], [int(ids[rows[scores[row].argmax()]]) for row in top],
            [float(best[row]) for row in top])


def toward(ids, vectors, own, count):
    """The items closest in abstract to the items in `own` taken together, these included: their ids and scores.

    The items in `own` are compared as one direction, the mean of their vectors, so an item ranks high when
    it is close to what they share and not merely to one of them.
    """
    row_of = {item: row for row, item in enumerate(ids.tolist())}
    rows = [row_of[item] for item in own if item in row_of]
    if not rows:
        return [], []
    centre = vectors[rows].mean(axis=0)
    scores = vectors @ (centre / np.linalg.norm(centre))
    top = np.argsort(-scores, kind="stable")[:count]
    return [int(ids[row]) for row in top], [float(scores[row]) for row in top]


def report():
    """Print what the rules decide on the loaded program."""
    import psycopg
    from src.informs_program.__main__ import database_url

    sys.stdout.reconfigure(encoding="utf-8")
    with psycopg.connect(database_url(), connect_timeout=5, options="-c default_transaction_read_only=on") as conn:
        cursor = conn.execute(MENTIONS)
        mentions = pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])
    pairs = evidence(mentions)
    listed, people = resolve(mentions, pairs)
    times = listed.groupby("name").size()
    print(f"{len(listed):,} listings of {len(times):,} names: {(times == 1).sum():,} listed once, "
          f"{(times > 1).sum():,} more than once")
    print("\nNames listed more than once whose listings form one group, as each kind of evidence is added:")
    for count, reason in enumerate(REASONS, 1):
        used = pairs[pairs.reason.isin(REASONS[:count])]
        group = listed.mention_id.map(groups(listed.mention_id, zip(used.a, used.b)))
        whole = (group.groupby(listed.name).nunique() == 1) & (times > 1)
        print(f"  + {reason:<10} {whole.sum():>6,}   ({(pairs.reason == reason).sum():,} pairs of listings)")
    left = people[people.split | people.unconfirmed]
    print(f"\nNames no evidence makes whole: {left.name.nunique():,}")
    print(f"  surname shared by {COMMON_SURNAME}+ names, split: {people[people.split].name.nunique():,} names "
          f"into {people.split.sum():,} people")
    print(f"  rarer surname, kept as one person and marked unconfirmed: {people.unconfirmed.sum():,}")

    def network(label, persons):
        links = coauthors(listed.assign(person=persons))
        seen, largest = set(), 0
        for person in links:
            if person not in seen:
                linked = spread(person, links)
                seen.update(linked)
                largest = max(largest, len(linked))
        print(f"  {label:<10} {persons.nunique():>6,} people  {sum(map(len, links.values())) // 2:>7,} links  "
              f"largest linked group {largest:,}")

    print("\nCo-author network:")
    network("by name", listed.name)
    network("resolved", listed.person)
    for reason in REASONS[3:]:
        matches = pairs[pairs.reason == reason].groupby("detail").name.nunique()
        print(f"\nInstitution names matched by {reason}: {len(matches)} (names relying on each)")
        for detail, names in matches.items():
            print(f"  {names:>3}  {detail}")


if __name__ == "__main__":
    report()
