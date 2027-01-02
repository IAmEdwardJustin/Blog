import unittest

from build import BuildError, exam_body


class ExamTests(unittest.TestCase):
    def test_remove(self):
        body, count = exam_body("Q\n[solution]\nSecret\n[/solution]\nQ2", False)
        self.assertEqual(count, 1)
        self.assertNotIn("Secret", body)
        self.assertIn("answer-space", body)
        self.assertIn("Q2", body)

    def test_keep(self):
        body, count = exam_body("题\n[solution]\n证明\n[/solution]", True)
        self.assertIn("证明", body)
        self.assertEqual(count, 1)

    def test_invalid(self):
        for s in ["", "[solution]", "[/solution]", "[solution]\n[solution]",
                  "Q [solution]", "~~~\n[solution]\nA\n[/solution]\n~~~"]:
            with self.subTest(s=s), self.assertRaises(BuildError):
                exam_body(s, False)

    def test_plot(self):
        body, count = exam_body("~~~plot\nx^2\n~~~", False)
        self.assertEqual(count, 0)
        self.assertIn("language-plot", body)
