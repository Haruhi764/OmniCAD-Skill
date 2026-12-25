"""The short entry point and the contract guide must agree with the audit gate."""
from pathlib import Path
from unittest import TestCase


class ReviewInstructions(TestCase):
    def test_independent_review_at_both_user_entry_points(self):
        root = Path(__file__).resolve().parents[1]
        for path, prohibition in (("SKILL.md", "Never let the drawing Agent write or sign"),
                                  ("references/acceptance-v12.md", "禁止由绘图 Agent 自行编写或签发")):
            with self.subTest(path=path):
                text = (root / path).read_text(encoding="utf-8")
                for term in (prohibition, "visual_review.json", "visual: true",
                             "pdf-compare", "release-authority.md"):
                    self.assertIn(term, text)
                self.assertNotIn("--review review.json", text)
