"""skills 实现（对齐 TS src/skills/skill.ts）。"""
from __future__ import annotations

import os
from typing import List


LOAD_SKILL_TOOL = "load_skill"


def skills_guide(skills: list) -> str:
    if not skills:
        return ""
    return (
        "\n\n[技能] 完成下列相关任务时，先用 load_skill 工具加载对应技能，再严格按其指示执行：\n"
        + "\n".join(f"- {s.name}: {s.description}" for s in skills)
    )


def create_skill_tools(skills: list) -> list:
    if not skills:
        return []

    async def execute(args: dict, ctx: Any = None) -> str:
        name = str(args.get("name") or "").strip()
        hit = next((s for s in skills if s.name == name), None)
        if not hit:
            return f"未找到技能「{name}」。可用技能：{'、'.join(s.name for s in skills)}"
        body = (getattr(hit, "instructions", "") or "").strip() or "（该技能无正文指示）"
        files = getattr(hit, "files", [])
        return body + (f"\n\n[附带文件] {'、'.join(files)}" if files else "")

    return [{
        "name": LOAD_SKILL_TOOL,
        "description": "加载指定技能的完整指示（SKILL.md 正文）。先加载，再严格按其指示完成任务。",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "技能名（见系统提示中的技能索引）"}
            },
            "required": ["name"],
        },
        "parallel": True,
        "execute": execute,
    }]


async def load_skills(dir: str) -> list:
    if not os.path.isdir(dir):
        raise FileNotFoundError(f"技能目录不可读：{dir}")
    skills = []
    for name in sorted(os.listdir(dir)):
        sub = os.path.join(dir, name)
        if not os.path.isdir(sub):
            continue
        skill_md = os.path.join(sub, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        with open(skill_md, encoding="utf-8") as f:
            raw = f.read().lstrip("\ufeff")
        frontmatter = {}
        instructions = raw
        if raw.startswith("---"):
            nl = raw.find("\n---", 3)
            if nl > 0:
                fm_text = raw[3:nl]
                for line in fm_text.split("\n"):
                    if ":" not in line:
                        continue
                    k, v = line.split(":", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k:
                        frontmatter[k] = v
                instructions = raw[nl + 4:].strip()
        skill_name = (frontmatter.get("name") or "").strip() or name
        description = (frontmatter.get("description") or "").strip()

        # 递归列附带文件
        files = []
        for root, dirs, fnames in os.walk(sub):
            for fn in fnames:
                if fn == "SKILL.md":
                    continue
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, sub)
                files.append(rel)
        files.sort()

        class _Skill:
            pass

        s = _Skill()
        s.name = skill_name
        s.description = description
        s.instructions = instructions
        s.dir = sub
        s.files = files
        skills.append(s)
    return skills
