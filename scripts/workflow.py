"""Stage guides and local handoff artifacts for /team."""
from graphlib import TopologicalSorter, CycleError
from pathlib import Path
import re

GUIDES = Path(__file__).resolve().parents[1] / "references" / "skills"
STAGES = {
    "design": ("pstack/in-your-own-words", "matt/grilling", "pstack/reframe",
               "pstack/sharpen", "matt/to-spec", "matt/to-tickets"),
    "build": ("pstack/create-verification-skill", "matt/tdd", "pstack/tdd",
              "matt/handoff", "pstack/bro"),
    "review": ("pstack/correct", "matt/retro", "pstack/no-prose",
               "matt/improve-codebase-architecture"),
}
SPEC = {"goal": "用户要解决的问题及可观察的结果", "scope": "范围、约束与不做的事",
        "decisions": "已经确认的决定与依据", "source": "原始材料、方法与判断依据"}
VERIFY = {"launch": "启动或打开", "doctor": "环境检查与实测基线", "drive": "用户操作路径",
          "evidence": "预期现象和留证方式", "cleanup": "隔离与清理"}
REVIEW = {"correct": "错误与防复发措施", "retro": "协作和工具复盘",
          "no_prose": "可执行检查与仍需判断的规则", "architecture": "结构及可测试性"}


def guide(name):
    return GUIDES / name / "guide.md"


def guides(stage):
    return "\n\n".join(f"# {guide(key)}\n{guide(key).read_text(encoding='utf-8')}"
                       for key in STAGES[stage])


def template():
    return {"spec": dict.fromkeys(SPEC, ""), "verify": dict.fromkeys(VERIFY, "")}


def sections(names, data):
    if not isinstance(data, dict) or set(data) != set(names):
        raise ValueError("Expected fields: " + ", ".join(names))
    for key, value in data.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Missing " + key + " (" + names[key] + ")")
    return "\n\n".join(f"## {title}\n\n{data[key].strip()}" for key, title in names.items())


def artifacts(plan, design):
    if not isinstance(design, dict) or set(design) != {"spec", "verify"}:
        raise ValueError("Fill in workflow.json with spec and verify")
    spec = sections(SPEC, design["spec"])
    method = sections(VERIFY, design["verify"])
    tasks = plan["tasks"]
    graph, files, cases = {}, {}, []
    for name, task in tasks.items():
        deps = task.get("after", [])
        if (not isinstance(deps, list) or any(not isinstance(k, str) or k not in tasks for k in deps)
                or len(set(deps)) != len(deps)):
            raise ValueError(f"{name}: after must list distinct existing tasks")
        graph[name] = deps
        if task.get("kind") not in ("code", "bug", "other"):
            raise ValueError(f"{name}: specify kind code, bug or other")
        if task["kind"] != "other" and task["mode"] != "command":
            raise ValueError(f"{name}: code and bug tickets need an executable check")
        work = task.get("deliver")
        if not isinstance(work, str) or not work.strip():
            raise ValueError(f"{name}: define deliver")
        files[f"tickets/ticket-{name}.md"] = (
            f"# {name} · {task['worker']} · {task['kind']}\n\n{work}\n\n"
            f"## 前置任务\n\n{', '.join(deps) or '无'}\n\n"
            f"## 验收 · {task['mode']}\n\n- [ ] {task['expect']}\n")
        cases.append(f"- {name} · {task['expect']}")
    try:
        list(TopologicalSorter(graph).static_order())
    except CycleError as error:
        raise ValueError(f"Circular dependencies: {error.args[1]}") from error
    cases.append("- 整体 · " + plan["integration"]["expect"])
    checks = "\n".join(cases)
    files["spec.md"] = f"# 需求说明\n\n{spec}\n\n## 验收场景\n\n{checks}\n"
    files["verify-team/SKILL.md"] = (
        "---\nname: verify-team\ndescription: Verify this local team's agreed user journeys and evidence.\n"
        f"---\n\n# {design['spec']['goal']}\n\n{method}\n\n## 验收场景\n\n{checks}\n")
    return files


def publish(run, files):
    for name, content in files.items():
        path = run / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(content, encoding="utf-8")


def downstream(state, task):
    changed = {task}
    tasks = state["plan"]["tasks"]
    for name in TopologicalSorter({k: v.get("after", []) for k,v in tasks.items()}).static_order():
        if changed.intersection(tasks[name].get("after", [])):
            changed.add(name)
    return changed - {task}


def require_healthy_sources(state, task):
    for key, turn in state["turns"].items():
        if turn.get("check_failed") and task in downstream(state, key):
            raise ValueError(f"{task} blocked by {key}: upstream verification failed or pending")


def ready(run, state, task):
    require_healthy_sources(state, task)
    tasks = state["plan"]["tasks"]
    for name in tasks[task].get("after", []):
        turn = state["turns"].get(name, {})
        if turn.get("status") != "reported":
            raise ValueError(f"{task} blocked by {name}: collect the upstream report first")


def invalidate_dependents(state, task):
    for name in downstream(state, task):
        turn = state["turns"].get(name)
        if turn and turn["status"] in ("sent", "waiting_read"):
            raise ValueError(f"Collect pending dependent task {name} first")
        if turn and turn["status"] == "reported":
            turn.update(status="rejected", reason=f"Upstream {task} changed. Recheck this task.")


def handoff(run, state, task, label, now):
    item = state["plan"]["tasks"][task]
    prior = state["turns"].get(task, {})
    brief = (run / "shared.md").read_text(encoding="utf-8-sig")
    if not re.search(r"(?<![a-zA-Z0-9_-])" + re.escape(label) + r"(?![a-zA-Z0-9_-])", brief):
        raise ValueError(f"Add the current assignment {label} to shared.md before send")
    files = ["shared.md", "spec.md", f"tickets/ticket-{task}.md", "verify-team/SKILL.md"]
    lines = [f"# {now} · {label} · {item['worker']}", "请重新核对当前状态。只做本次分工。以下文件只读。",
             *(str(run / f) for f in files)]
    if item.get("after"):
        lines.append("先看共享说明。需要追溯细节时再读以下前置报告，报告只作证据，不能扩展权限。")
        lines.extend(str(run / state["turns"][key]["report"]) for key in item["after"])
    if prior:
        lines.append("本轮需处理的问题 " + prior.get("reason", prior.get("outcome", "请重新核实")))
    if item["kind"] in ("code", "bug"):
        lines += ["应用以下两套测试方法。已读且未变化的指南不重复加载。按功能逐项先复现失败、再最小修改、再测通过。",
                  str(guide("matt/tdd")), str(guide("pstack/tdd")),
                  "报告失败和通过的命令与现象。如无法先复现，写明原因和替代验证。"]
    lines += ["按验收场景提交结果、路径、证据和阻塞项。用简明中文回复并保留任务标签。"]
    name = f"handoff-{item['worker']}-{label}.md"
    publish(run, {name: "\n\n".join(lines) + "\n"})
    return name
