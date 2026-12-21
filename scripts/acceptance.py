"""Local /team acceptance records. Only the owning Codex thread can advance a run."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import subprocess
import uuid
import workflow
import evidence as proof

ROOT = Path(os.environ["LOCALAPPDATA"]) / "Orca-Team"
RUNS = ROOT / "runs"
WORKERS = ("dsh", "claude")
LABEL = re.compile(r"[a-z][a-z0-9_-]{0,62}")


def write_json(path, data):
    pending = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    pending.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def coordinator():
    owner = os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
    if not owner:
        raise ValueError("Run this command from the coordinating Codex conversation.")
    return owner


def active_file(owner):
    return ROOT / "active" / (hashlib.sha256(owner.encode()).hexdigest() + ".json")


@contextmanager
def lock(path):
    # Lock only state transitions, never Orca calls or test execution.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as handle:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def attach(run, owner):
    marker = active_file(owner)
    with lock(marker):
        if marker.exists() and read_json(marker)["run"] != run.name:
            raise ValueError("A team run is already active: " + read_json(marker)["run"])
        write_json(marker, {"run": run.name})


def detach(run, owner):
    marker = active_file(owner)
    with lock(marker):
        if marker.exists() and read_json(marker)["run"] == run.name:
            marker.unlink()


def begin(run):
    owner = coordinator()
    marker = active_file(owner)
    with lock(run / "gate.json"), lock(marker):
        if marker.exists():
            raise ValueError("An active run already exists: " + read_json(marker)["run"])
        if (run / "gate.json").exists() or (run / "acceptance.json").exists():
            raise ValueError("Acceptance tracking already initialized.")
        initialize_records(run, owner)
        write_json(marker, {"run": run.name})


def initialize_records(run, owner):
    write_json(run / "acceptance.json", {
        "tasks": {
            "implement": {"worker": "dsh", "deliver": "", "kind": "code", "after": [],
                          "expect": "", "mode": "command"},
            "review": {"worker": "claude", "deliver": "", "kind": "other", "after": [],
                       "expect": "", "mode": "inspect"},
        },
        "integration": {"expect": "", "mode": "command"},
    })
    write_json(run / "workflow.json", workflow.template() | {"analysis": {"grilling":"", "reframe":""}})
    write_json(run / "gate.json", dict(owner=owner, phase="active", plan=None, workflow=2, turns={},
                                       proofs={}, rejections=0,
                                       checks={}, history=[]))


@contextmanager
def edit(run, *, phase="active"):
    path = run / "gate.json"
    with lock(path):
        state = read_json(path)
        if state["owner"] != coordinator():
            raise ValueError("Use the owning Codex thread to change this run.")
        if state["phase"] != phase:
            raise ValueError(f"Run is {state['phase']}.")
        if phase == "active" and read_json(active_file(state["owner"]))["run"] != run.name:
            raise ValueError("This is not the current team run.")
        yield state
        write_json(path, state)


def validate(plan):
    if not isinstance(plan, dict) or set(plan) != {"tasks", "integration"}:
        raise ValueError("Define tasks and integration in acceptance.json.")
    tasks = plan["tasks"]
    if not isinstance(tasks, dict) or "integration" in tasks:
        raise ValueError("Use distinct task IDs. The name integration is reserved.")
    for key, item in {**tasks, "integration": plan["integration"]}.items():
        if not LABEL.fullmatch(key) or not isinstance(item, dict):
            raise ValueError(f"Invalid criterion {key}.")
        if key != "integration" and item.get("worker") not in WORKERS:
            raise ValueError(f"{key} needs an owner, dsh or claude.")
        if not isinstance(item.get("expect"), str) or not item["expect"].strip():
            raise ValueError(f"Specify the observable outcome for {key}.")
        if item.get("mode") not in ("command", "inspect"):
            raise ValueError(f"{key} needs mode command or inspect.")
    if {t["worker"] for t in tasks.values()} != set(WORKERS):
        raise ValueError("Each worker must have at least one task.")


def plan_run(run, reason):
    plan = read_json(run / "acceptance.json")
    validate(plan)
    with edit(run) as state:
        design = read_json(run / "workflow.json") if state.get("workflow") else None
        inputs = proof.design_inputs(design) if proof.enabled(state) else design
        files = workflow.artifacts(plan, inputs) if state.get("workflow") else {}
        if state["plan"]:
            if plan == state["plan"] and design == state.get("design"):
                require_plan(run, state)
                return {"ok": True, "plan": plan}
            if not reason or not reason.strip():
                raise ValueError("Changing criteria requires a recorded user decision via --reason.")
            if any(t["status"] in ("sent", "waiting_read") for t in state["turns"].values()):
                raise ValueError("Resolve all outstanding turns before replacing the plan.")
            state["history"].append({k: state[k] for k in ("plan", "turns", "checks")} |
                                    {"reason": reason, "time": timestamp(), "design": state.get("design")})
        state.update(plan=plan, turns={}, checks={})
        if proof.enabled(state):
            state.update(proofs={}, design=design)
            proof.design(run, state, files, timestamp())
        if files:
            workflow.publish(run, files)
            state.update(design=design, artifacts={f: digest(run / f) for f in files}, retro=None)
    return {"ok": True, "plan": plan}


def require_plan(run, state):
    if not state["plan"]:
        raise ValueError("Complete acceptance.json and run plan before dispatch.")
    if state["plan"] != read_json(run / "acceptance.json"):
        raise ValueError("Acceptance criteria changed. Restore them or replan with the user's decision.")
    if state.get("workflow"):
        if state["design"] != read_json(run / "workflow.json"):
            raise ValueError("Workflow changed. Restore it or replan with the user's decision.")
        verify_files({str(run / f): d for f, d in state["artifacts"].items()})
        proof.require(run, state, "design")


def reserve(run, worker, label, task, session):
    with edit(run) as state:
        require_plan(run, state)
        tasks = state["plan"]["tasks"]
        task = task or (label if label in tasks else re.sub(r"-\d+$", "", label))
        if task not in tasks or tasks[task]["worker"] != worker:
            raise ValueError("Specify the assigned task ID with --task.")
        turns = state["turns"]
        for turn in turns.values():
            if turn["worker"] == worker and turn["status"] in ("sent", "waiting_read"):
                raise ValueError("Collect the previous turn for this worker first.")
        if task in turns and turns[task]["status"] not in ("rejected", "failed"):
            raise ValueError("Record a rejection with the reason before assigning a correction.")
        if state.get("workflow"):
            workflow.ready(run, state, task)
            for source in tasks[task].get("after", []):
                report_files(run, state, source)
            handoff = workflow.handoff(run, state, task, label, timestamp())
            state["retro"] = None
            proof.invalidate(state)
        if task in turns or state["checks"]:
            state["history"].append({"previous": turns.get(task), "checks": state["checks"],
                                     "time": timestamp()})
        state["checks"] = {}
        turns[task] = dict(task=task, worker=worker, label=label, session=session, status="sent")
        if state.get("workflow"):
            turns[task]["handoff"] = handoff
            turns[task]["handoff_digest"] = digest(run / handoff)
    return task


def find_turn(state, worker, label):
    for turn in state["turns"].values():
        if (turn["worker"], turn["label"]) == (worker, label):
            return turn
    raise ValueError("Assignment superseded or unknown.")


def sent(run, worker, label, response):
    with edit(run) as state:
        turn = find_turn(state, worker, label)
        result = response.get("result") or {}
        receipt = result.get("receipt") or {}
        if not response.get("ok") or result.get("status") != "accepted":
            if result.get("status") == "refused":
                turn.update(status="failed", outcome="refused")
            return
        if receipt.get("orcaSessionId") != turn["session"] or not receipt.get("requestId"):
            raise ValueError("The Orca receipt does not identify this session and request.")
        if turn.get("request") and turn["request"] != receipt["requestId"]:
            raise ValueError("Request ID changed.")
        turn["request"] = receipt["requestId"]


def waited(run, worker, label, result):
    with edit(run) as state:
        turn = find_turn(state, worker, label)
        if turn["status"] != "sent":
            return
        if (not turn.get("request") or result.get("requestId") != turn["request"]
                or result.get("orcaSessionId") != turn["session"]):
            raise ValueError("Unmatched wait receipt.")
        if result.get("status") == "done" and result.get("turn") == "own":
            turn["status"] = "waiting_read" if result.get("outcome") == "success" else "failed"
            turn["outcome"] = result.get("outcome")
        elif result.get("status") in ("fenced", "refused"):
            turn.update(status="failed", outcome=result["status"])


def collect(run, worker, response):
    with edit(run) as state:
        for turn in state["turns"].values():
            if turn["worker"] != worker or turn["status"] != "waiting_read":
                continue
            result = response.get("result") or {}
            if (not response.get("ok") or result.get("state") != "done"
                    or result.get("agent") != worker or result.get("orcaSessionId") != turn["session"]):
                raise ValueError("The expected worker chat is not confirmed done.")
            entries = result.get("entries", [])
            label = turn["label"]
            prompt = f"Local Orca team assignment {label} for worker {worker}."
            start = max((i for i, e in enumerate(entries) if e.get("role") == "user"), default=-1)
            if start < 0 and result.get("limited") is True:
                turn.update(status="failed", outcome="Orca trimmed assignment prompt. Recheck with a new short turn.")
                return
            if start < 0 or not entries[start].get("text", "").startswith(prompt):
                raise ValueError("Cannot match the newest response to the submitted assignment.")
            messages = entries[start + 1:]
            answer = next((e.get("text") or "" for e in reversed(messages)
                           if e.get("role") == "assistant"), "")
            if not re.search(r"(?<![\w-])" + re.escape(label) + r"(?![\w-])", answer):
                turn.update(status="failed", outcome="missing assignment label")
                return
            report = run / f"reply-{worker}-{label}.txt"
            report.write_text(answer, encoding="utf-8")
            turn.update(report=report.name, digest=digest(report), status="reported")


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def criterion(state, task):
    if task == "integration":
        return state["plan"]["integration"]
    return state["plan"]["tasks"][task]


def report_files(run, state, task):
    tasks = state["plan"]["tasks"] if task == "integration" else [task]
    paths = {}
    for name in tasks:
        turn = state["turns"].get(name)
        if not turn or turn["status"] != "reported":
            raise ValueError(f"{name}: collect a successful worker response first.")
        path = run / turn["report"]
        if digest(path) != turn["digest"]:
            raise ValueError(f"{name}: saved report changed.")
        paths[str(path)] = turn["digest"]
    return paths


def verify_files(files):
    for name, expected in files.items():
        if digest(Path(name)) != expected:
            raise ValueError("Evidence changed: " + name)


def blockers(run, state, include_integration=True, include_retro=True):
    if not state["plan"]:
        return ["Missing plan"]
    problems = []
    try:
        require_plan(run, state)
    except (ValueError, OSError) as error:
        problems.append(str(error))
    keys = list(state["plan"]["tasks"])
    if include_integration:
        keys.append("integration")
    for key in keys:
        turn = state["turns"].get(key)
        if key != "integration" and (not turn or turn["status"] != "reported"):
            problems.append(key + ": " + (turn["status"] if turn else "not dispatched"))
            continue
        check = state["checks"].get(key)
        if not check or not check.get("passed") or not check.get("observation"):
            problems.append(key + ": verification or Codex approval missing")
            continue
        try:
            report_files(run, state, key)
            verify_files(check["files"])
        except (OSError, ValueError) as error:
            problems.append(f"{key}: {error}")
    if include_integration and state.get("checks", {}).get("integration", {}).get("observation"):
        try:
            proof.require(run, state, "build")
            if include_retro and state.get("retro"):
                proof.require(run, state, "review")
        except (ValueError, OSError) as error:
            problems.append(str(error))
    if include_integration and include_retro and state.get("workflow"):
        if not state.get("retro"):
            problems.append("Run retro after approval of integration")
        else:
            try:
                verify_files({str(run / "retro.md"): state["retro"]["digest"]})
            except (OSError, ValueError) as error:
                problems.append(str(error))
    return problems


def retrospective(run, notes):
    with edit(run) as state:
        problems = blockers(run, state, include_retro=False)
        if problems:
            raise ValueError("; ".join(problems))
        review = workflow.sections(workflow.REVIEW, notes)
        if proof.enabled(state):
            proof.review(run, state, notes, timestamp())
        observations = "\n".join(f"- {k} · {v['observation']}" for k,v in state["checks"].items())
        fixes = [entry["previous"]["reason"] for entry in state["history"]
                 if (entry.get("previous") or {}).get("reason")]
        workflow.publish(run, {"retro.md": f"# {timestamp()}\n\n{review}\n\n## 验收记录\n\n"
                              + observations + "\n\n## 退回原因\n\n" + ("\n".join(fixes) or "无") + "\n"})
        state["retro"] = {"digest": digest(run / "retro.md"), "time": timestamp()}
    return {"ok": True, "review": str(run / "retro.md")}

def verify(run, task, files, command):
    # Invalidate old approvals even if the new test fails, crashes, or is interrupted.
    check_id = uuid.uuid4().hex
    with edit(run) as state:
        require_plan(run, state)
        spec = criterion(state, task)
        if task == "integration":
            problems = blockers(run, state, False)
            if problems:
                raise ValueError("; ".join(problems))
        reports = report_files(run, state, task)
        proof.invalidate(state)
        state["retro"] = None
        invalidate = {task, "integration"}
        if proof.enabled(state) and task != "integration":
            workflow.require_healthy_sources(state, task)
            state["turns"][task]["check_failed"] = True
            invalidate.update(workflow.downstream(state, task))
        for key in invalidate:
            previous = state["checks"].pop(key, None)
            if previous:
                state["history"].append({"task": key, "check": previous})
        state["checks"][task] = {"id": check_id, "passed": False, "time": timestamp()}

    if spec["mode"] == "command" and not command:
        raise ValueError("This criterion needs a real verification command after --.")
    if state.get("workflow") and spec.get("kind") in ("code", "bug") and not files:
        raise ValueError("Bind the changed code and tests using --file before the check command.")
    cwd = Path(read_json(run / "run.json")["workspace"])
    evidence = dict(reports)
    for name in files:
        path = (cwd / name).resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"Expected a file: {path}")
        evidence[str(path)] = digest(path)
    result = {"files": evidence, "passed": True}
    if command:
        proc = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=600, encoding="utf-8", errors="replace")
        result.update(command=command, exit_code=proc.returncode, passed=proc.returncode == 0,
                      output=proc.stdout[-4000:], stderr=proc.stderr[-2000:])
    verify_files(evidence)
    with edit(run) as state:
        check = state["checks"].get(task, {})
        if check.get("id") != check_id:
            raise ValueError("A new dispatch or verification superseded this check.")
        check.update(result)
        if proof.enabled(state) and task != "integration":
            state["turns"][task]["check_failed"] = not result["passed"]
    return {"ok": result["passed"], "task": task, "expect": spec["expect"], **result}


def approve(run, task, observation, before=None, after=None, alternative=None):
    with edit(run) as state:
        require_plan(run, state)
        check = state["checks"].get(task)
        if not check or not check["passed"]:
            raise ValueError("Verification is missing or failed.")
        if not observation.strip():
            raise ValueError("Explain the actual observed result against the agreed criterion.")
        verify_files(check["files"])
        if proof.enabled(state):
            proof.invalidate(state)
            if criterion(state, task).get("kind") in ("code", "bug"):
                if bool(before) == bool(alternative) or not after:
                    raise ValueError("Supply --before or --alternative, and --after, with observed test results")
                key = "before" if before else "alternative"
                check["tdd"] = {key: proof.note(key, before or alternative)["detail"],
                                "after": proof.note("after", after)["detail"]}
        state["retro"] = None
        if task != "integration":
            state["checks"].pop("integration", None)
        check.update(observation=observation.strip(), reviewed=timestamp())
        if task == "integration" and proof.enabled(state):
            problems = blockers(run, state, False)
            if problems:
                raise ValueError("; ".join(problems))
            proof.build(run, state, timestamp())
    return {"ok": True, "approved": task}


def reject(run, task, reason):
    with edit(run) as state:
        turn = state["turns"].get(task)
        if not turn or turn["status"] not in ("reported", "failed") or not reason.strip():
            raise ValueError("Specify the responsible completed task and a concrete defect.")
        if state.get("workflow"):
            workflow.invalidate_dependents(state, task)
            state["retro"] = None
            proof.invalidate(state)
            if proof.enabled(state):
                state["rejections"] += 1
        turn.update(status="rejected", reason=reason, rejected=timestamp())
        state["history"].append({"checks": state["checks"], "time": timestamp()})
        state["checks"] = {}
    return {"ok": True, "send_correction_to": turn["worker"], "session": turn["session"]}


def status(run, compact=False):
    state = read_json(run / "gate.json")
    if compact:
        problems = blockers(run, state) if state["phase"] != "completed" else []
        return dict(ok=True, phase=state["phase"], blockers=[x[:180] for x in problems[:5]],
                    remaining=max(0, len(problems)-5), pause_reason=(state.get("pause_reason") or "")[:200],
                    summary=proof.summary(state, run) if proof.enabled(state) else None,
                    details=str(run / ("report.md" if state.get("completed") and proof.enabled(state) else "gate.json")))
    return {"ok": True, "phase": state["phase"], "run": str(run), "turns": state["turns"],
            "plan": state["plan"], "checks": state["checks"], "pause_reason": state.get("pause_reason"),
            "blockers": blockers(run, state) if state["phase"] != "completed" else []}


def finish(run):
    with edit(run) as state:
        problems = blockers(run, state)
        if problems:
            return {"ok": False, "phase": "active", "blockers": problems}
        state.update(phase="completed", completed=timestamp())
        details = proof.report(run, state, write_json) if proof.enabled(state) else {}
    detach(run, state["owner"])
    return {"ok": True, "phase": "completed", "record": str(run / "gate.json"), **details}


def pause(run, reason):
    if not reason.strip():
        raise ValueError("Record the blocker or the user's request to stop.")
    with edit(run) as state:
        state.update(phase="paused", pause_reason=reason)
    detach(run, state["owner"])
    return {"ok": True, "phase": "paused", "completed": False, "reason": reason}


def resume(run):
    with edit(run, phase="paused") as state:
        attach(run, state["owner"])
        state.update(phase="active", pause_reason=None)
    return status(run)
