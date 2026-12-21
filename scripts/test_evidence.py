"""Offline stage boundaries and evidence lifecycle."""
import sys
import unittest
from unittest.mock import patch

import acceptance as gate
import test_workflow
import team


class EvidenceTests(unittest.TestCase):
    setUp = test_workflow.WorkflowTest.setUp
    report = test_workflow.WorkflowTest.report
    complete_checks = test_workflow.WorkflowTest.complete_checks

    def test_design_is_required_and_sealed(self):
        self.design["analysis"]["grilling"] = "skip:"
        gate.write_json(self.run / "workflow.json", self.design)
        with self.assertRaisesRegex(ValueError, "grilling"):
            gate.plan_run(self.run, "change")
        self.design["analysis"]["grilling"] = "skip:用户已明确目标、范围和成功标准"
        gate.write_json(self.run / "workflow.json", self.design)
        gate.plan_run(self.run, "confirmed")
        self.proof("grilling").write_text("changed")
        with self.assertRaises(ValueError):
            self.report("a")

    def proof(self, name):
        return self.run / gate.read_json(self.run / "gate.json")["proofs"][name]["path"]

    def test_build_review_and_report(self):
        self.complete_checks()
        for skill in ("handoff", "bro", "retro", "correct", "no-prose"):
            path = self.proof(skill)
            saved = path.read_bytes()
            path.write_bytes(b"{}")
            self.assertFalse(gate.finish(self.run)["ok"])
            path.write_bytes(saved)
        result = gate.finish(self.run)
        self.assertTrue(result["ok"])
        data = gate.read_json(self.run / "report.json")
        self.assertEqual(len(data["skills"]), 14)
        self.assertEqual(data["skills"]["tdd"]["status"], "skipped")
        self.assertEqual(data["phase"], "completed")
        self.assertIn("tdd", (self.run / "report.md").read_text("utf-8"))

    def test_review_requires_build(self):
        self.complete_checks()
        self.proof("tdd").unlink()
        self.assertEqual(gate.status(self.run, compact=True)["summary"]["missing"], 1)
        with self.assertRaisesRegex(ValueError, "tdd"):
            gate.retrospective(self.run, dict(gate.workflow.REVIEW))
        self.assertFalse(gate.finish(self.run)["ok"])

    def test_no_unsupported_skip(self):
        self.complete_checks()
        for invalid in ("skip:本轮没有需要复盘的内容", "failed", "pending"):
            with self.assertRaisesRegex(ValueError, "retro"):
                gate.retrospective(self.run, dict(gate.workflow.REVIEW, retro=invalid))

    def test_verifier_compatibility(self):
        with gate.edit(self.run) as state:
            state["workflow"] = 1
            state.pop("proofs")
        self.complete_checks()
        self.assertTrue(gate.finish(self.run)["ok"])

    def test_integration_recheck_clears_both_later_stages(self):
        self.complete_checks()
        gate.verify(self.run, "integration", [], [])
        self.assertEqual(gate.status(self.run, compact=True)["summary"]["missing"], 8)
        gate.approve(self.run, "integration", "second independent check")
        self.assertEqual(gate.status(self.run, compact=True)["summary"]["missing"], 4)
        self.assertFalse(gate.finish(self.run)["ok"])

    def test_reject_discards_stale_proofs(self):
        self.complete_checks()
        gate.reject(self.run, "a", "wrong count")
        state = gate.read_json(self.run / "gate.json")
        self.assertEqual(len(state["proofs"]), 6)
        self.assertEqual(state["rejections"], 1)
        self.assertFalse(gate.finish(self.run)["ok"])

    def test_code_requires_pre_and_post_evidence(self):
        self.plan["tasks"]["a"].update(kind="bug", mode="command")
        gate.write_json(self.run / "acceptance.json", self.plan)
        gate.plan_run(self.run, "test executable fix")
        self.report("a")
        gate.verify(self.run, "a", ["spec.md"], [sys.executable, "-c", "print('verified')"])
        with self.assertRaisesRegex(ValueError, "before"):
            gate.approve(self.run, "a", "looks good")
        gate.approve(self.run, "a", "independent rerun passed", before="test a failed on 0",
                     after="test a passed on 0")

    def test_handoff_modification_blocks_review(self):
        self.complete_checks()
        (self.run / "handoff-dsh-a-1.md").write_text("changed")
        self.assertFalse(gate.finish(self.run)["ok"])

    def test_cli_compact_and_full(self):
        self.complete_checks()
        with patch.object(team, "RUNS", self.run.parent):
            def cli(command, *options):
                with patch.object(sys, "argv", ["team.py", command, str(self.run), *options]):
                    return team.main()
            small = cli("status")
            self.assertNotIn("checks", small)
            self.assertEqual(small["summary"]["missing"], 0)
            self.assertIn("checks", cli("status", "--full"))
            gate.write_json(self.run / "dsh.json", {"ok": True, "result":{"outcome":{
                "kind":"structured", "sessionId":"dsh"}}})
            chat = {"ok": True, "result":{"state":"done","entries":[
                {"role":"assistant", "text":"stale"*5000},
                {"role":"user","text":"Local Orca team assignment c-1 for worker dsh."},
                {"role":"assistant","text":"c-1 response"}]}}
            with patch.object(team, "orca", return_value=chat):
                self.assertEqual(cli("read", "dsh")["preview"], "c-1 response")
                self.assertEqual(cli("read", "dsh", "--full"), chat)
            self.assertTrue(cli("finish")["ok"])

    def test_stage_index_is_local_and_chinese(self):
        with patch.object(gate.workflow, "guide", side_effect=AssertionError("Unexpected file read")):
            for stage in gate.workflow.STAGES:
                rows = team.guide_view.render(stage)
                self.assertLessEqual(len(rows), 500)
                for line in rows.splitlines():
                    if line.startswith("- "):
                        self.assertRegex(line, "[一-鿿]")

    def test_failed_retest_clears_descendants(self):
        self.complete_checks()
        gate.verify(self.run, "a", [], [sys.executable, "-c", "raise SystemExit(1)"])
        self.assertEqual(set(gate.status(self.run)["checks"]), {"a"})
        with self.assertRaisesRegex(ValueError, "blocked by"):
            gate.verify(self.run, "c", [], [])

    def test_failed_source_blocks_dispatch(self):
        self.report("a")
        gate.verify(self.run, "a", [], [sys.executable, "-c", "raise SystemExit(1)"])
        with self.assertRaisesRegex(ValueError, "blocked by"):
            self.report("b")

    def test_wrong_receipt_does_not_release_worker(self):
        gate.reserve(self.run, "dsh", "a-1", "a", "dsh")
        with self.assertRaisesRegex(ValueError, "Unmatched"):
            gate.waited(self.run, "dsh", "a-1", {"requestId":"other", "status":"done"})
        self.assertEqual(gate.status(self.run)["turns"]["a"]["status"], "sent")

    def test_missing_prompt_is_never_approval(self):
        gate.reserve(self.run, "dsh", "a-1", "a", "dsh")
        receipt = {"orcaSessionId":"dsh", "requestId":"confirmed"}
        gate.sent(self.run, "dsh", "a-1", {"ok":True, "result":{"status":"accepted", "receipt":receipt}})
        gate.waited(self.run, "dsh", "a-1", dict(receipt, status="done", turn="own", outcome="success"))
        gate.collect(self.run, "dsh", {"ok":True,"result":dict(receipt, state="done", agent="dsh",
                     limited=True, entries=[{"role":"assistant","text":"a-1 done"}])})
        self.assertEqual(gate.status(self.run)["turns"]["a"]["status"], "failed")
        self.assertFalse(gate.finish(self.run)["ok"])
        self.report("a", 2)


if __name__ == "__main__":
    unittest.main()
