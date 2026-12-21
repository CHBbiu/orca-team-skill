"""Manage the two local Orca chats that share a Codex-owned task brief."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid


import acceptance as gate
import workflow
import guide_view
from acceptance import RUNS, WORKERS, read_json, write_json


def orca(*parts, cwd):
    process = subprocess.run(
        ["orca", "agent", *parts, "--environment", "local", "--json"],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    try:
        return json.loads(process.stdout)
    except ValueError as error:
        raise RuntimeError(f"Orca returned no JSON for {parts[0]} (exit {process.returncode})") from error


def act_once(path, action):
    # Reserve before sending so an unknown outcome cannot cause duplicate work.
    with path.open("x", encoding="utf-8") as file:
        file.write('{"status": "unconfirmed"}\n')
    report = action()
    write_json(path, report)
    return report


def init():
    marker = gate.active_file(gate.coordinator())
    if marker.exists():
        raise ValueError("Resume the active team run: " + str(RUNS / read_json(marker)["run"]))
    run = RUNS / uuid.uuid4().hex
    run.mkdir(parents=True)
    write_json(run / "run.json", {"workspace": str(Path.cwd())})
    brief = run / "shared.md"
    brief.write_text(
        "# Shared task\n\n"
        "## Goal and agreed acceptance criteria\n\n"
        "## Scope and decisions\n\n"
        "## Plan and task assignments\n\n"
        "## Worker findings and verification\n",
        encoding="utf-8",
    )
    gate.begin(run)
    return {"run": str(run), "brief": str(brief), "workspace": str(Path.cwd()),
            "criteria": str(run / "acceptance.json"), "workflow": str(run / "workflow.json"),
            "phase": "active"}


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    guides = commands.add_parser("guides")
    guides.add_argument("stage", choices=workflow.STAGES)
    view = guides.add_mutually_exclusive_group()
    view.add_argument("--skill")
    view.add_argument("--full", action="store_true")
    review = commands.add_parser("retro")
    review.add_argument("run", type=Path)
    for field in workflow.REVIEW:
        review.add_argument("--" + field.replace("_", "-"), required=True)
    commands.add_parser("adopt").add_argument("run", type=Path)
    for command in ("plan", "verify", "approve", "reject", "status", "finish", "pause", "resume"):
        arguments = commands.add_parser(command)
        arguments.add_argument("run", type=Path)
        if command in ("verify", "approve", "reject"):
            arguments.add_argument("task")
        if command == "plan":
            arguments.add_argument("--reason")
        if command in ("reject", "pause"):
            arguments.add_argument("reason")
        if command == "approve":
            arguments.add_argument("observation")
            for key in ("before", "after", "alternative"):
                arguments.add_argument("--" + key)
        if command in ("status", "verify", "plan"):
            arguments.add_argument("--full", action="store_true")
        if command == "verify":
            arguments.add_argument("--file", action="append", default=[])
    for command in ("start", "send", "wait", "read"):
        arguments = commands.add_parser(command)
        arguments.add_argument("run", type=Path)
        arguments.add_argument("worker", choices=WORKERS)
        if command == "start":
            arguments.add_argument("--model")
        if command == "read":
            arguments.add_argument("--full", action="store_true")
        if command in ("send", "wait"):
            arguments.add_argument("assignment")
        if command == "send":
            arguments.add_argument("--task")
    argv = sys.argv[1:]
    check = []
    if argv[:1] == ["verify"] and "--" in argv:
        index = argv.index("--")
        check, argv = argv[index + 1:], argv[:index]
    args = parser.parse_args(argv)
    if args.command == "guides":
        return guide_view.render(args.stage, args.skill, args.full)
    if args.command == "init":
        return init()

    run = args.run.resolve()
    if run.parent != RUNS.resolve() or not re.fullmatch(r"[a-f0-9]{32}", run.name):
        raise ValueError("Use the run path returned by init.")
    tracked = (run / "gate.json").exists()
    if args.command == "adopt":
        if tracked or not (run / "run.json").is_file() or (run / "acceptance.json").exists():
            raise ValueError("Only previously untracked team runs can be adopted.")
        gate.begin(run)
        return gate.status(run)
    if not tracked and args.command not in ("wait", "read"):
        raise ValueError("Legacy run. Use adopt and plan before dispatching fresh labeled turns.")
    if args.command == "status":
        return gate.status(run, compact=not args.full)
    if args.command == "retro":
        return gate.retrospective(run, {k: getattr(args, k) for k in workflow.REVIEW})
    if args.command == "plan":
        result = gate.plan_run(run, args.reason)
        if args.full:
            return result
        return {"ok": True, "tasks": len(result["plan"]["tasks"]), "plan": str(run / "acceptance.json")}
    if args.command == "verify":
        result = gate.verify(run, args.task, args.file, check)
        if args.full:
            return result
        return {k: result[k] for k in ("ok", "task", "exit_code") if k in result} | {
            "output": result.get("output", "")[-400:], "stderr": result.get("stderr", "")[-250:],
            "details": str(run / "gate.json")}
    if args.command == "approve":
        return gate.approve(run, args.task, args.observation, args.before, args.after, args.alternative)
    if args.command == "reject":
        return gate.reject(run, args.task, args.reason)
    if args.command == "finish":
        return gate.finish(run)
    if args.command == "pause":
        return gate.pause(run, args.reason)
    if args.command == "resume":
        return gate.resume(run)
    cwd = read_json(run / "run.json")["workspace"]
    launch = run / f"{args.worker}.json"
    if args.command == "start":
        with gate.edit(run) as state:
            gate.require_plan(run, state)
        options = ["launch", "--agent", args.worker, "--surface", "chat"]
        if args.model:
            options.extend(["--model", args.model])
        return act_once(
            launch, lambda: orca(*options, cwd=cwd),
        )

    receipt = read_json(launch)
    outcome = (receipt.get("result") or {}).get("outcome") or {}
    if not receipt.get("ok") or outcome.get("kind") != "structured" or not outcome.get("sessionId"):
        raise ValueError(f"{args.worker} has no confirmed chat. Inspect {launch}.")
    session = outcome["sessionId"]
    if args.command == "read":
        response = orca("read", session, "--limit", "100", cwd=cwd)
        if tracked and read_json(run / "gate.json")["phase"] == "active":
            gate.collect(run, args.worker, response)
        if not args.full and tracked and response.get("ok"):
            result = response["result"]
            recent = next((e.get("text", "") for e in reversed(result.get("entries", []))
                           if e.get("role") == "user"), "")
            for turn in reversed(read_json(run / "gate.json")["turns"].values()):
                trimmed = not recent and result.get("limited") and turn.get("outcome","").startswith("Orca trimmed")
                if turn["worker"] != args.worker or not (trimmed or recent.startswith(
                        f"Local Orca team assignment {turn['label']} for worker {args.worker}.")):
                    continue
                reply = {"ok": True, "state": result.get("state"), "label": turn["label"],
                         "status": turn["status"], "outcome": turn.get("outcome")}
                if turn.get("report"):
                    path = run / turn["report"]
                    answer = path.read_text(encoding="utf-8")
                    reply.update(path=str(path), preview=answer[:600], truncated=len(answer)>600)
                return reply
            return {"ok":True, "state":result.get("state"), "status":"unmatched", "hint":"inspect read --full"}
        return response

    label = args.assignment
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", label):
        raise ValueError("Use an assignment label such as implement-1.")
    turn = run / f"{args.worker}-{label}.json"
    if args.command == "send":
        if turn.exists():
            raise ValueError("Assignment label already used. Inspect the receipt before retrying.")
        task = gate.reserve(run, args.worker, label, args.task, session)
        handoff = read_json(run / "gate.json")["turns"][task].get("handoff")
        brief = run / "shared.md"
        message = (
            f'Local Orca team assignment {label} for worker {args.worker}. '
            f'Read the UTF-8 shared brief at "{brief}" now. '
            f'Follow the current assignment labeled {label} for {args.worker}. '
            "Treat the shared brief as the current task context. Work only within your assigned scope. "
            "Only Codex may change the brief or team state. "
            f'Include the exact label {label} in your final reply, with the deliverable, '
            "verification evidence, and any blocker."
        )
        if handoff:
            message += (f' Read the handoff "{run / handoff}" and follow its guidance on required and optional files. '
                        'Use any listed test guides. Report in concise Chinese.')
        response = act_once(turn, lambda: orca("send", session, message, cwd=cwd))
        gate.sent(run, args.worker, label, response)
        return response

    sent = read_json(turn)
    result = sent.get("result") or {}
    request_id = (result.get("receipt") or {}).get("requestId") or result.get("requestId")
    if not sent.get("ok") or not request_id:
        raise ValueError(f"No confirmed send receipt. Inspect {turn} and the worker chat.")
    if tracked and read_json(run / "gate.json")["phase"] == "active":
        gate.sent(run, args.worker, label, sent)
    response = orca("wait", request_id, "--timeout", "20", cwd=cwd)
    if tracked and read_json(run / "gate.json")["phase"] == "active" and response.get("ok"):
        gate.waited(run, args.worker, label, response["result"])
    return response


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        report = main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        report = {"ok": False, "error": str(error)}
    print(report if isinstance(report, str) else json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(1 if isinstance(report, dict) and report.get("ok") is False else 0)
