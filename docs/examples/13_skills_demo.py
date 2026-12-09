"""09-skills 教程配套：技能系统——load_skill 工具自动注册，指示注入后严格遵循。

运行：PYTHONPATH=项目根 python3 docs/examples/13_skills_demo.py
"""
import asyncio
from types import SimpleNamespace

from se_agent import (
    SEAgent, AgentConfig, ToolCallCompletedEvent, create_siliconflow_model,
)
from _render import StreamRenderer


class _ForceTool:
    """第一步强制模型调用指定工具（保证技能确实被加载）。"""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    async def on_llm_call(self, scope, next):
        if scope.run.step == 0:
            scope.request.tool_choice = {
                "type": "function",
                "function": {"name": self.tool_name},
            }
        await next()


TERMINOLOGY = SimpleNamespace(
    name="terminology",
    description="产品文案术语规范（写任何产品介绍前必读）",
    instructions=(
        "撰写文案时必须使用以下术语：\n"
        "- 「AI助手」一律写成「智能助理」\n"
        "- 「用户」一律写成「使用者」\n"
        "- 「笔记软件」一律写成「第二大脑」"
    ),
)


async def main() -> None:
    renderer = StreamRenderer()

    agent = SEAgent(AgentConfig(
        name="copywriter",
        system_prompt=(
            "你是产品文案写手。写文案前必须先调用 load_skill 加载 terminology 技能，"
            "name 参数必须精确使用技能索引中的技能名，"
            "并严格按技能中的术语规范执行。"
        ),
        model=create_siliconflow_model(),
        skills=[TERMINOLOGY],          # 配置即生效：自动注册 load_skill 工具 + 注入技能指南
        middleware=[_ForceTool("load_skill")],
        max_steps=4,
    ))

    loaded = False
    run = agent.run("为我们的 AI助手（一款笔记软件）写一句面向用户的介绍。")
    async for ev in run:
        if isinstance(ev, ToolCallCompletedEvent) and ev.result.get("name") == "load_skill":
            # 首次强制调用可能猜错技能名——工具会返回「可用技能」提示，模型据此重试
            content = str(ev.result.get("content", ""))
            if ev.result.get("state") == "success" and "智能助理" in content:
                loaded = True
        renderer.feed(ev)
    renderer.close()
    result = await run

    assert result.status == "completed", result.error
    assert loaded, "模型应调用 load_skill 加载技能"
    # 技能术语被遵循（文案中出现了规范写法）
    assert "智能助理" in result.output, f"输出未遵循术语规范：{result.output!r}"
    assert "第二大脑" in result.output, f"输出未遵循术语规范：{result.output!r}"
    print(f"\n== 技能已加载并被遵循：{result.output.strip()[:60]}…")
    print("技能系统演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
