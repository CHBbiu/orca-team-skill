"""Offline regression checks. No Orca calls, project changes or live run state."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import acceptance as gate
import workflow


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run = Path(tmp.name) / ("a" * 32)
        self.run.mkdir()
        for mock in (patch.object(gate, "ROOT", Path(tmp.name)),
                     patch.object(gate, "coordinator", return_value="offline-test")):
            mock.start()
            self.addCleanup(mock.stop)
        gate.begin(self.run)
        gate.write_json(self.run / "run.json", {"workspace": str(self.run)})
        self.design = {name: {key: key for key in fields}
                       for name, fields in workflow.template().items()}
        self.design["analysis"] = {"grilling":"用户确认测试范围", "reframe":"skip:本轮是已知范围的本地测试"}
        gate.write_json(self.run / "workflow.json", self.design)
        self.plan = {"tasks": {}, "integration": {"expect": "final result", "mode": "inspect"}}
        for name, worker, deps in [("a", "dsh", []), ("b", "claude", ["a"]), ("c", "dsh", ["b"])]:
            self.plan["tasks"][name] = dict(worker=worker, after=deps, kind="other",
                                           deliver=name, expect=name, mode="inspect")
        gate.write_json(self.run / "acceptance.json", self.plan)
        (self.run / "shared.md").write_text("a-1 b-1 c-1 a-2 b-2 c-2", encoding="utf-8")
        gate.plan_run(self.run, None)

    def report(self, name, n=1):
        worker = self.plan["tasks"][name]["worker"]
        label = f"{name}-{n}"
        gate.reserve(self.run, worker, label, name, worker)
        receipt = {"orcaSessionId": worker, "requestId": label}
        gate.sent(self.run, worker, label, {"ok": True, "result":
                  {"status": "accepted", "receipt": receipt}})
        gate.waited(self.run, worker, label, dict(receipt, status="done", turn="own", outcome="success"))
        prompt = f"Local Orca team assignment {label} for worker {worker}."
        gate.collect(self.run, worker, {"ok": True, "result": {"state": "done", "agent": worker,
                     "orcaSessionId": worker, "entries": [{"role":"user", "text":prompt},
                     {"role":"assistant", "text":label + " response"}]}})

    def complete_checks(self):
        for task in ("a", "b", "c"):
            self.report(task)
        for task in ("a", "b", "c", "integration"):
            gate.verify(self.run, task, [], [])
            gate.approve(self.run, task, task + " inspected")
        self.assertFalse(gate.finish(self.run)["ok"])
        gate.retrospective(self.run, dict(workflow.REVIEW))

    def test_guides(self):
        names = [k.split("/")[1] for group in workflow.STAGES.values() for k in group]
        self.assertEqual(len(set(names)), 14)
        for stage, group in workflow.STAGES.items():
            for k in group:
                self.assertIn("name: " + k.split("/")[1], workflow.guides(stage))

    def test_rework_invalidates_transitive_reports_and_retro(self):
        self.complete_checks()
        gate.reject(self.run, "a", "missing edge case")
        state = gate.status(self.run)
        self.assertEqual(state["checks"], {})
        self.assertEqual([t["status"] for t in state["turns"].values()], ["rejected"]*3)
        with self.assertRaisesRegex(ValueError, "blocked by"):
            self.report("b", 2)
        self.report("a", 2)
        self.assertIn("missing edge case", (self.run / "handoff-dsh-a-2.md").read_text("utf-8"))
        with self.assertRaisesRegex(ValueError, "blocked by"):
            self.report("c", 2)
        self.report("b", 2)
        self.assertIn("reply-dsh-a-2.txt", (self.run / "handoff-claude-b-2.md").read_text("utf-8"))
        self.report("c", 2)
        self.assertFalse(gate.finish(self.run)["ok"])

    def test_recheck_requires_new_review(self):
        self.complete_checks()
        gate.verify(self.run, "integration", [], [])
        gate.approve(self.run, "integration", "second review")
        self.assertFalse(gate.finish(self.run)["ok"])
        gate.retrospective(self.run, dict(workflow.REVIEW))
        self.assertTrue(gate.finish(self.run)["ok"])

    def test_evidence_change(self):
        self.complete_checks()
        for name in ("spec.md", "verify-team/SKILL.md", "retro.md", "reply-dsh-a-1.txt"):
            path = self.run / name
            saved = path.read_bytes()
            path.write_bytes(saved + b"changed")
            self.assertFalse(gate.finish(self.run)["ok"])
            path.write_bytes(saved)

    def test_required_fields_and_dependencies(self):
        with self.assertRaises(ValueError):
            workflow.artifacts(self.plan, workflow.template())
        task = self.plan["tasks"]["a"]
        for bad in (["c"], ["unknown"], ["a"], "a"):
            task["after"] = bad
            with self.assertRaises(ValueError):
                workflow.artifacts(self.plan, gate.proof.design_inputs(self.design))
        task.update(after=[], kind="bug")
        with self.assertRaisesRegex(ValueError, "executable"):
            workflow.artifacts(self.plan, gate.proof.design_inputs(self.design))


if __name__ == "__main__":
    unittest.main()
