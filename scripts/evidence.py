"""Short per-skill records. Long outputs stay in the local run."""
import hashlib
import json
from pathlib import Path
import uuid

import workflow

GROUPS = {stage: tuple(dict.fromkeys(path.split("/")[1] for path in paths))
          for stage, paths in workflow.STAGES.items()}
OPTIONAL = {"grilling", "reframe", "improve-codebase-architecture", "correct", "no-prose", "tdd"}


def enabled(state):
    return state.get("workflow") == 2


def invalidate(state, stages=("build", "review")):
    if enabled(state):
        for stage in stages:
            for key in GROUPS[stage]:
                state["proofs"].pop(key, None)


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def note(key, text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{key}: missing evidence")
    text = text.strip()
    skip = text.lower().startswith("skip:")
    if skip:
        text = text[5:].strip()
    if (skip and (key not in OPTIONAL or len(text) < 6)) or text.casefold().startswith(
        ("failed:", "pending:", "skip:", "待处理", "未执行", "执行失败")
    ) or text.casefold() in {
        "", "ok", "n/a", "todo", "done", "passed", "skip", "已完成", "通过", "无", "不适用", "跳过",
        "失败", "failed", "pending", "未完成", "none", "null"
    }:
        raise ValueError(f"{key}: provide actual evidence or a specific allowed skip reason")
    return {"status": "skipped" if skip else "executed", "detail": text}


def save(run, state, stage, items, now):
    if set(items) != set(GROUPS[stage]):
        raise ValueError(f"{stage}: incomplete skill evidence")
    folder = Path("evidence") / uuid.uuid4().hex
    (run / folder).mkdir(parents=True)
    for key, (text, sources) in items.items():
        row = dict(note(key, text), skill=key, stage=stage, time=now, reviewed_by="codex",
                   sources=sources)
        path = folder / (key + ".json")
        (run / path).write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
        state["proofs"][key] = dict(path=path.as_posix(), digest=checksum(run / path),
                                    status=row["status"])


def require(run, state, *stages):
    if not enabled(state):
        return
    for stage in stages:
        for key in GROUPS[stage]:
            item = state["proofs"].get(key)
            if not item or not (run / item["path"]).is_file() or checksum(run / item["path"]) != item["digest"]:
                raise ValueError(f"{stage}/{key}: missing or changed evidence")
        if stage == "build":
            check_handoffs(run, state)


def check_handoffs(run, state):
    for key, turn in state["turns"].items():
        path = run / turn["handoff"]
        if not path.is_file() or checksum(path) != turn["handoff_digest"]:
            raise ValueError(f"handoff changed for {key}")


def design_inputs(design):
    if not isinstance(design, dict) or set(design) != {"spec", "verify", "analysis"}:
        raise ValueError("Include spec, verify and analysis in workflow.json")
    data = design["analysis"]
    if not isinstance(data, dict) or set(data) != {"grilling", "reframe"}:
        raise ValueError("Record grilling and reframe in analysis")
    for key in data:
        note(key, data[key])
    return {k: design[k] for k in ("spec", "verify")}


def design(run, state, files, now):
    data = state["design"]
    spec = data["spec"]
    tickets = [p for p in files if p.startswith("tickets/")]
    save(run, state, "design", {
        "in-your-own-words": (spec["goal"], ["spec.md"]),
        "grilling": (data["analysis"]["grilling"], ["workflow.json#analysis.grilling"]),
        "reframe": (data["analysis"]["reframe"], ["workflow.json#analysis.reframe"]),
        "sharpen": (spec["source"], ["spec.md"]),
        "to-spec": (spec["scope"], ["spec.md"]),
        "to-tickets": (", ".join(state["plan"]["tasks"]), tickets),
    }, now)


def build(run, state, now):
    check_handoffs(run, state)
    turns = state["turns"]
    tests = {}
    for name, task in state["plan"]["tasks"].items():
        if task["kind"] in ("code", "bug"):
            check = state["checks"][name]
            tests[name] = dict(check["tdd"], worker=task["worker"], report=turns[name]["report"],
                               verification=check["id"], exit_code=check["exit_code"])
    tdd = (json.dumps(tests, ensure_ascii=False) if tests else
           "skip:本轮任务均为非开发任务，没有代码变更或缺陷修复")
    save(run, state, "build", {
        "create-verification-skill": (state["design"]["verify"]["doctor"],
                                      ["verify-team/SKILL.md", "gate.json#checks.integration"]),
        "handoff": (", ".join(t["label"] for t in turns.values()), [t["handoff"] for t in turns.values()]),
        "tdd": (tdd, [turns[k]["report"] for k in tests] + ["gate.json#checks"]),
        "bro": (state["checks"]["integration"]["observation"], ["gate.json#checks.integration"]),
    }, now)


def review(run, state, notes, now):
    names = {"correct":"correct", "retro":"retro", "no_prose":"no-prose",
             "architecture":"improve-codebase-architecture"}
    save(run, state, "review", {name: (notes[key], ["retro.md"]) for key,name in names.items()}, now)


def summary(state, run=None):
    items = state["proofs"]
    if run:
        items = {key: item for key, item in items.items() if (run / item["path"]).is_file()
                 and checksum(run / item["path"]) == item["digest"]}
    total = sum(map(len, GROUPS.values()))
    skipped = sum(item["status"] == "skipped" for item in items.values())
    return dict(total=total, executed=len(items)-skipped, skipped=skipped,
                missing=total-len(items), rejections=state["rejections"])


def report(run, state, write_json):
    counts = summary(state)
    data = dict(run=run.name, phase=state["phase"], completed=state["completed"],
                skills=state["proofs"], summary=counts, checks={})
    lines = ["# 团队执行报告", "", state["design"]["spec"]["goal"], "",
             f"已完成 · 执行 {counts['executed']} 项 · 跳过 {counts['skipped']} 项 · "
             f"缺失 {counts['missing']} 项 · 退回 {counts['rejections']} 次", "",
             "## 独立验收", ""]
    for key, check in state["checks"].items():
        owner = state["turns"].get(key, {}).get("worker", "codex")
        data["checks"][key] = dict(owner=owner, observation=check["observation"], passed=check["passed"])
        lines.append(f"- {key} · {owner} · {check['observation']}")
    for stage, keys in GROUPS.items():
        lines += ["", "## " + {"design":"需求设计", "build":"计划实施", "review":"审核复盘"}[stage], ""]
        for key in keys:
            item = state["proofs"][key]
            row = json.loads((run / item["path"]).read_text(encoding="utf-8"))
            skipped = item["status"] == "skipped"
            label = "已审核跳过" if skipped else "已执行"
            lines.append(f"- [{key}]({item['path']}) · {label}" + (" · " + row["detail"] if skipped else ""))
    lines += ["", "[复盘与退回原因](retro.md)"]
    (run / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_json(run / "report.json", data)
    return {"report": str(run / "report.md"), "summary": counts}
