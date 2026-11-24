import unittest

from src.informs_program.orcid_match import match_author, select_holdout


def talk(number=1, day="Sun", code="XX01"):
    return {"source_ordinal": number, "session_code": code, "presentation_order": 1,
            "day": day, "title": "Learning under severe supply disruptions",
            "authors": [{"raw_name": "Ellen Wu", "raw_affiliation": "Boston University, Boston, MA"},
                        {"raw_name": "Ahmed Khan", "raw_affiliation": "Example University"}]}


OID = "0000-0002-9401-3384"


def work(doi, title, org="Boston University", oid=OID):
    return {"doi": doi, "title": title, "authors": [
        {"name": "Ellen Wu", "orgs": [org], "orcid": oid},
        {"name": "Ahmed Khan", "orgs": [], "orcid": None}]}


class OrcidMatching(unittest.TestCase):
    def test_corresponding_author_slot_with_shared_title_and_team_proposes_id(self):
        t = talk()
        w = work("10.1/a", t["title"])
        self.assertEqual(match_author(t, 0, [w])["orcid"], OID)
        self.assertIsNone(match_author(t, 1, [w])["orcid"])

    def test_single_shared_institution_and_unrelated_paper_is_not_enough(self):
        t = talk()
        w = work("10.1/a", "Another paper")
        w["authors"].pop()
        self.assertIsNone(match_author(t, 0, [w, w])["orcid"])

    def test_coauthor_and_institution_on_other_paper_can_link(self):
        self.assertEqual(match_author(talk(), 0, [work("10.1/a", "Another paper")])["orcid"], OID)

    def test_institution_substrings_do_not_merge_different_universities(self):
        self.assertIsNone(match_author(talk(), 0, [work("10.1/a", "Another paper", "University of Massachusetts Boston")])["orcid"])

    def test_competing_ids_with_context_are_held(self):
        t = talk()
        works = [work("10.1/a", t["title"]), work("10.1/b", "Another paper", oid="0000-0003-0102-0022")]
        self.assertIsNone(match_author(t, 0, works)["orcid"])

    def test_two_distinct_affiliated_works_need_specific_topic_overlap(self):
        t = talk()
        works = [work("10.1/a", "Inventory under supply disruptions"),
                 work("10.1/b", "Inventory returns and purchasing")]
        for w in works:
            w["authors"].pop()
        self.assertEqual(match_author(t, 0, works)["orcid"], OID)
        works[1]["title"] = works[0]["title"]
        self.assertIsNone(match_author(t, 0, works)["orcid"])

    def test_ambiguous_northeastern_campus_and_repeated_program_name_are_held(self):
        t = talk()
        t["authors"][0]["raw_affiliation"] = "Northeastern University, Shenyang, China"
        w = work("10.1/a", t["title"], "Northeastern University, Boston, US")
        w["authors"].pop()
        self.assertIsNone(match_author(t, 0, [w])["orcid"])
        t["authors"].append(t["authors"][0])
        self.assertIsNone(match_author(t, 0, [work("10.1/a", t["title"])])["orcid"])

    def test_incomplete_or_duplicated_names_do_not_identify_a_slot(self):
        t = talk()
        w = work("10.1/a", t["title"])
        w["authors"][0]["name"] = "E Wu"
        self.assertIsNone(match_author(t, 0, [w])["orcid"])
        w = work("10.1/a", t["title"])
        w["authors"].append(w["authors"][0])
        self.assertIsNone(match_author(t, 0, [w])["orcid"])

    def test_holdout_excludes_pilot_names_titles_sessions_and_is_order_invariant(self):
        a = talk()
        b = talk(2, code="XX02")
        b["title"] = "Different title"
        b["authors"] = [{"raw_name": "Jane Test", "raw_affiliation": "Example University"}]
        result = select_holdout([a, b], [a], 1)
        self.assertEqual(result, [b])
        self.assertEqual(result, select_holdout([b, a], [a], 1))
