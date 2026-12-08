# 09 · Skills —— 技能

> 技能是**按需加载的专业知识包**。技能不直接拼进 system prompt（避免污染），而是通过 `load_skill` 工具让模型自取。

## 技能结构

```
skills/
├── python_coder/
│   ├── SKILL.md          # 必需：frontmatter + 指示
│   ├── ref/              # 可选：参考文档
│   └── templates/        # 可选：模板
└── data_analyst/
    └── SKILL.md
```

## SKILL.md 格式

```markdown
---
name: python_coder
description: 编写高质量 Python 代码，遵循 PEP 8，带类型注解
---

你是 Python 专家。完成任务时：
1. 先列计划（不超过 3 步）
2. 写代码：类型注解 + docstring + 单元测试
3. 自审：检查边界条件、异常处理

[附带文件]
- ref/pep8.md：风格速查
- templates/test_template.py：测试模板
```

frontmatter 字段：
- `name`：技能名（缺省用目录名）
- `description`：一句话描述（出现在系统提示的技能索引里）

正文是 `instructions`：模型加载技能后会读到的完整指示。

## 加载技能

```python
from se_agent import load_skills, SEAgent, AgentConfig, SkillMiddleware

skills = await load_skills("./skills")
# [Skill(name='python_coder', description='...', instructions='...', dir='...', files=['ref/pep8.md']), ...]

agent = SEAgent(AgentConfig(
    ...,
    middleware=[SkillMiddleware(skills)],   # "要加技能就是加一个中间件"（无 skills 糖）
))
```

挂载 `SkillMiddleware` 后：
- 自动注册 `load_skill` 工具
- 自动把 `skills_guide` 注入 system prompt

## load_skill 工具

模型可调用：

```json
{"name": "load_skill", "arguments": "{\"name\": \"python_coder\"}"}
```

返回：
```
[技能完整指示]

[附带文件] ref/pep8.md、templates/test_template.py
```

模型读完指示后继续按指示工作。

## skills_guide —— 注入系统提示

```python
from se_agent import skills_guide

guide = skills_guide(skills)
print(guide)
# [技能] 完成下列相关任务时，先用 load_skill 工具加载对应技能，再严格按其指示执行：
# - python_coder: 编写高质量 Python 代码...
# - data_analyst: 数据分析专家...
```

`SkillMiddleware` 每次 LLM 调用前自动注入这段。

## 完整示例

```python
import asyncio
import os
from se_agent import SEAgent, AgentConfig, RunOptions, load_skills


async def main():
    # 准备技能目录（实际项目中已存在）
    os.makedirs("/tmp/skills/python_coder", exist_ok=True)
    with open("/tmp/skills/python_coder/SKILL.md", "w") as f:
        f.write("""---
name: python_coder
description: Python 编码专家
---
写代码时遵循 PEP 8，必须有类型注解和 docstring。
""")

    skills = await load_skills("/tmp/skills")
    print(f"加载了 {len(skills)} 个技能: {[s.name for s in skills]}")

    agent = SEAgent(AgentConfig(
        name="coder",
        system_prompt="你是软件工程师",
        model=model,
        middleware=[SkillMiddleware(skills)],
    ))

    run = agent.run("帮我写一个二分查找")
    # 模型可能：1) 调用 load_skill("python_coder")  2) 按指示写代码
    result = await run
    print(result.output)


asyncio.run(main())
```

## 用 skill_tools 手动控制

不想自动注入系统提示？可以只取工具：

```python
from se_agent import create_skill_tools

tools = create_skill_tools(skills)   # 只有 load_skill 工具，不注入 system
agent = SEAgent(AgentConfig(..., tools=[*tools, other_tool]))
```

## 与 Middleware 的关系

技能就是中间件：`SkillMiddleware` 统一放进 `config.middleware` 显式挂载
（"要加技能就是加一个中间件"，AgentConfig 无 skills 糖）：

```python
from se_agent import SkillMiddleware

agent = SEAgent(AgentConfig(
    ...,
    middleware=[SkillMiddleware(skills)],
))
```

## 设计哲学

| 不用 Skills | 用 Skills |
|---|---|
| 所有知识塞进 system prompt | 按需加载 |
| prompt 越来越长，token 浪费 | 索引短小，正文按需拉取 |
| 模型不知道该用哪条规则 | 技能描述清晰，模型自取 |

下一篇：[10 · MCP](./10-mcp.md)
