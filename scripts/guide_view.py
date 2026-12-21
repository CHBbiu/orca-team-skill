"""Compact stage guide view for /team.

Answer from a local Chinese SUMMARY table. The default view never reads a
guide file, and the skill and full branches keep using the existing workflow
module unchanged.
"""
import workflow

COMPACT_LIMIT = 500
SUMMARY = {
    "in-your-own-words": "复述要解决的问题和成功后的使用体验",
    "grilling": "只问未确认的关键选择，记录问答",
    "reframe": "结合真实材料辨别不同理解",
    "sharpen": "找出遗漏、原始材料和独立验证方法",
    "to-spec": "整理用户目标、决定与范围",
    "to-tickets": "按可验收的行为拆单，明确负责人和依赖",
    "create-verification-skill": "检查真实入口、记录基线与操作步骤",
    "tdd": "先复现失败，再最小修改并复测，保留前后结果",
    "handoff": "同步最新决定、交付物、前序结果和待办",
    "bro": "把整体验收结果写成用户能看懂的短句",
    "correct": "根据错误找出防止复发的办法",
    "retro": "从实际记录查找协作中的遗漏和重复",
    "no-prose": "识别能交给程序检查的规则并核验证据",
    "improve-codebase-architecture": "检查难以测试和频繁修改的代码，给出建议",
}


def _names(stage):
    if stage not in workflow.STAGES:
        raise ValueError(f"Unknown stage: {stage}. Choose one of {', '.join(workflow.STAGES)}")
    return list(dict.fromkeys(key.split("/")[1] for key in workflow.STAGES[stage]))


def _skills(stage, skill):
    keys = [key for key in workflow.STAGES[stage] if key.split("/")[1] == skill]
    if not keys:
        raise ValueError(f"Skill {skill} is not in stage {stage}")
    return keys


def _guide(keys):
    return "\n\n".join(f"# {workflow.guide(key)}\n{workflow.guide(key).read_text('utf-8')}"
                       for key in keys)


def render(stage, skill=None, full=False):
    """Return the compact stage index, one skill's full guide, or the full guides."""
    if full:
        if stage not in workflow.STAGES:
            raise ValueError(
                f"Unknown stage: {stage}. Choose one of {', '.join(workflow.STAGES)}")
        return workflow.guides(stage)
    if skill is None:
        names = _names(stage)
        header = f"## {stage} · {len(names)} 技能"
        rows = [f"- {name} · {SUMMARY[name]}" for name in names]
        text = "\n".join([header, *rows])
        if len(text) > COMPACT_LIMIT:
            raise ValueError(f"Stage {stage} index exceeds {COMPACT_LIMIT} characters")
        return text
    return _guide(_skills(stage, skill))
