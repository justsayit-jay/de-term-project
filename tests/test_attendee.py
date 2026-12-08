import unittest
from unittest.mock import Mock

import numpy as np

from app.attendee import OPENING, Turn, interview
from app.program import toward
from scripts.evaluate_recommendations import relevant


class Ranking(unittest.TestCase):
    ids = np.array([10, 11, 12, 13])
    # Unit vectors: 10 and 11 point apart, 12 lies between them, 13 points away from both.
    vectors = np.array([[1.0, 0.0], [0.0, 1.0], [0.6, 0.8], [-1.0, 0.0]])

    def test_items_are_ranked_by_closeness_to_the_seeds_taken_together(self):
        ids, scores = toward(self.ids, self.vectors, [10, 11], 3)

        self.assertEqual(ids, [12, 10, 11])  # the item between the seeds comes before either seed
        self.assertAlmostEqual(scores[0], 1.4 / 2 ** 0.5)

    def test_seeds_without_a_vector_are_ignored(self):
        self.assertEqual(toward(self.ids, self.vectors, [10, 99], 1)[0], [10])
        self.assertEqual(toward(self.ids, self.vectors, [99], 1), ([], []))


class Interview(unittest.TestCase):
    def client(self, turn, stop_reason="end_turn"):
        client = Mock()
        client.messages.parse.return_value = Mock(parsed_output=turn, stop_reason=stop_reason)
        return client

    def test_the_model_is_told_the_answers_and_how_many_questions_are_asked(self):
        client = self.client(Turn(question="Which kind?", summary="", keywords=[]))

        turn = interview(client, [(OPENING, "optimization")])

        self.assertEqual(turn.question, "Which kind?")
        told = client.messages.parse.call_args.kwargs["messages"][0]["content"]
        self.assertIn("Answer: optimization", told)
        self.assertIn("1 of at most 4 questions", told)

    def test_no_question_follows_the_last_answer(self):
        client = self.client(Turn(question="One more?", summary="Routing.", keywords=["vehicle routing"]))

        turn = interview(client, [(OPENING, "routing")], last=True)

        self.assertEqual((turn.question, turn.keywords), ("", ["vehicle routing"]))

    def test_an_empty_or_cut_off_reply_is_an_error(self):
        for client in (self.client(Turn(question="", summary="", keywords=[])),
                       self.client(None, stop_reason="max_tokens")):
            with self.assertRaises(ValueError):
                interview(client, [(OPENING, "routing")])


class Evaluation(unittest.TestCase):
    def test_a_track_is_relevant_when_it_contains_a_wanted_part_in_any_case(self):
        self.assertTrue(relevant("MSOM: Healthcare", ["health"]))
        self.assertFalse(relevant("Finance Section", ["health"]))
        self.assertFalse(relevant("", ["health"]))


if __name__ == "__main__":
    unittest.main()
