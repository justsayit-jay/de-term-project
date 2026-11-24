import unittest

from src.informs_program.orcid_evaluation import metrics


class EvaluationMetrics(unittest.TestCase):
    def test_unknown_truth_is_neither_a_false_positive_nor_a_true_negative(self):
        def row(p, gold):
            return {"auto_orcid":p, "reference_orcid":gold}
        result = metrics([row("a","a"), row("b","a"), row("c",None), row(None,"d"), row(None,None)])
        self.assertEqual(result["agreement"], 1)
        self.assertEqual(result["wrong_id"], 1)
        self.assertEqual(result["unjudged_proposals"], 1)
        self.assertEqual(result["judged_precision"], 0.5)
        self.assertEqual(result["auto_proposal_rate"], 3/5)
        self.assertEqual(result["recall_on_confirmed"], 1/3)
        self.assertEqual(result["agreed_auto_link_rate"], 1/5)

    def test_no_proposals_has_undefined_precision(self):
        self.assertIsNone(metrics([{"auto_orcid":None, "reference_orcid":None}])["judged_precision"])
