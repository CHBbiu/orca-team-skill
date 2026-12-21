"""Offline checks for the compact stage guide view. No run state, no guide reads."""
import unittest
from unittest.mock import patch

import guide_view
import workflow


class GuideViewTest(unittest.TestCase):
    def test_stage_view_stays_compact(self):
        for stage in workflow.STAGES:
            text = guide_view.render(stage)
            self.assertLessEqual(len(text), 500, stage)
            self.assertIn(stage, text)

    def test_stage_view_names_are_deduplicated(self):
        for stage in workflow.STAGES:
            text = guide_view.render(stage)
            lines = [line for line in text.splitlines() if line.startswith("- ")]
            names = [line.split(" · ")[0][2:].strip() for line in lines]
            expected = list(dict.fromkeys(key.split("/")[1] for key in workflow.STAGES[stage]))
            self.assertEqual(names, expected, stage)
            self.assertEqual(len(names), len(set(names)), stage)
            self.assertEqual(expected.count("tdd"), 1 if stage == "build" else 0, stage)

    def test_stage_view_is_chinese_and_needs_no_guide_read(self):
        with patch.object(workflow, "guide", side_effect=AssertionError("Unexpected file read")):
            for stage in workflow.STAGES:
                text = guide_view.render(stage)
                for line in text.splitlines():
                    if line.startswith("- "):
                        self.assertRegex(line, "[一-鿿]", stage)

    def test_stage_view_points_come_from_summary(self):
        for stage in workflow.STAGES:
            text = guide_view.render(stage)
            for key in workflow.STAGES[stage]:
                bare = key.split("/")[1]
                self.assertIn(guide_view.SUMMARY[bare], text, stage)

    def test_single_skill_reads_only_that_guide(self):
        for stage, group in workflow.STAGES.items():
            for key in group:
                path = workflow.guide(key)
                text = guide_view.render(stage, skill=key.split("/")[1])
                self.assertIn(path.read_text("utf-8"), text)
                others = [k for k in group if k != key
                          and k.split("/")[1] != key.split("/")[1]]
                for other in others:
                    self.assertNotIn("name: " + other.split("/")[1], text)

    def test_tdd_skill_covers_both_guides(self):
        text = guide_view.render("build", skill="tdd")
        self.assertIn("name: tdd", text)
        self.assertGreaterEqual(text.count("# "), 2)
        self.assertIn("Test-Driven Development", text)
        self.assertIn("TDD Bug Fix", text)

    def test_compact_view_shows_no_front_matter(self):
        for stage in workflow.STAGES:
            self.assertNotIn("name:", guide_view.render(stage))

    def test_unknown_skill_is_rejected(self):
        with self.assertRaises(ValueError):
            guide_view.render("design", skill="tdd")
        with self.assertRaises(ValueError):
            guide_view.render("build", skill="no-such-skill")

    def test_skill_outside_the_stage_is_rejected(self):
        with self.assertRaises(ValueError):
            guide_view.render("build", skill="in-your-own-words")
        with self.assertRaises(ValueError):
            guide_view.render("design", skill="handoff")

    def test_unknown_stage_is_rejected(self):
        with self.assertRaises(ValueError):
            guide_view.render("no-such-stage")
        with self.assertRaises(ValueError):
            guide_view.render("no-such-stage", full=True)

    def test_full_view_uses_workflow_guides(self):
        for stage in workflow.STAGES:
            self.assertEqual(guide_view.render(stage, full=True), workflow.guides(stage))

    def test_full_view_ignores_skill_argument(self):
        self.assertEqual(guide_view.render("build", skill="tdd", full=True),
                         workflow.guides("build"))

    def test_summary_covers_every_stage_skill_once(self):
        expected = {key.split("/")[1] for group in workflow.STAGES.values() for key in group}
        self.assertEqual(set(guide_view.SUMMARY), expected)
        self.assertEqual(len(guide_view.SUMMARY), 14)

    def test_workflow_files_are_untouched(self):
        self.assertFalse(hasattr(workflow, "render"))
        before = workflow.guide("matt/tdd").read_bytes()
        guide_view.render("build")
        guide_view.render("build", skill="tdd")
        self.assertEqual(workflow.guide("matt/tdd").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
