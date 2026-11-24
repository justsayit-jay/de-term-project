import unittest

from src.informs_program.orcid_pilot import canonical_orcid, publication_doi, validate_decision


class OrcidPilot(unittest.TestCase):
    def test_orcid_identity_includes_its_checksum(self):
        self.assertEqual(canonical_orcid("https://orcid.org/0000-0003-2124-738x"), "0000-0003-2124-738X")
        with self.assertRaisesRegex(ValueError, "ORCID"):
            canonical_orcid("0000-0003-2124-7381")

    def test_only_a_self_doi_identifies_a_work(self):
        identifiers = {"external-id": [
            {"external-id-type": "doi", "external-id-value": "10.1234/BOOK", "external-id-relationship": "part-of"},
            {"external-id-type": "doi", "external-id-value": "https://doi.org/10.1234/PAPER", "external-id-relationship": "self"},
        ]}
        self.assertEqual(publication_doi(identifiers), "10.1234/paper")
        self.assertIsNone(publication_doi({"external-id": identifiers["external-id"][:1]}))

    def test_candidates_cannot_create_a_researcher_link(self):
        review = {"status": "candidate", "candidate_orcids": ["0000-0003-2124-738X"],
                  "orcid_id": "0000-0003-2124-738X", "evidence": []}
        with self.assertRaisesRegex(ValueError, "verified"):
            validate_decision(review)

    def test_verified_links_require_independent_attribution(self):
        review = {"status": "verified", "candidate_orcids": ["0000-0003-2124-738X"],
                  "orcid_id": "0000-0003-2124-738X", "evidence": [
                      {"kind": "orcid_record", "url": "https://orcid.org/0000-0003-2124-738X", "note": "Public record"}
                  ]}
        with self.assertRaisesRegex(ValueError, "evidence"):
            validate_decision(review)
        review["evidence"].append({"kind": "institution_profile", "url": "https://university.edu/person", "note": "Direct iD"})
        self.assertEqual(validate_decision(review), "0000-0003-2124-738X")
