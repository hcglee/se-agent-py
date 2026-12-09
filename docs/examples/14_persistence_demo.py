"""12-persistence 教程配套：JsonFileStore 落盘 + ctx.suspend 挂起 / resume_run 恢复。

运行：PYTHONPATH=项目根 python3 docs/examples/14_persistence_demo.py
"""
import asyncio
import os
import shutil

from se_agent import (
    SEAgent, AgentConfig, ExternalInputRequiredEvent, ToolCallCompletedEvent,
    JsonFileStore, create_siliconflow_model, tool,
)
from _render import StreamRenderer

STORE_DIR = "/tmp/se-demo-persist"


class _ForceTool:
    """第一步强制模型调用指定工具（保证挂起路径被触发）。"""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    async def on_llm_call(self, scope, next):
        if scope.run.step == 0:
            scope.request.tool_choice = {
                "type": "function",
                "function": {"name": self.tool_name},
            }
        await next()


@tool
async def transfer(to: str, ctx=None) -> str:
    """转账并等待审批（挂起点：等业务侧裁决）。"""
    decision = await ctx.suspend({"ask": "approve-transfer", "to": to}, persist=True)
    return "转账已批准" if decision.get("approved") else "转账被拒绝"


async def demo_persist_and_resume() -> None:
    shutil.rmtree(STORE_DIR, ignore_errors=True)
    store = JsonFileStore(STORE_DIR)

    agent = SEAgent(AgentConfig(
        name="bank",
        system_prompt="你是银行助手。转账必须调用 transfer 工具完成，并简短回答审批结果。",
        model=create_siliconflow_model(),
        tools=[transfer],
        store=store,                    # 配置即持久化：run 结束（含 paused）落盘
        middleware=[_ForceTool("transfer")],
        max_steps=4,
    ))

    # 1) 发起转账 → 工具挂起等待审批 → run 终态 paused，状态已落盘
    run = agent.run("请给 bob 转账", {"session_id": "persist-demo"})
    external = []
    async for ev in run:
        if isinstance(ev, ExternalInputRequiredEvent):
            external.append(ev)
            assert ev.payload.get("ask") == "approve-transfer"
            assert ev.payload.get("to") == "bob"
    result = await run
    assert result.status == "paused", f"挂起后应为 paused，实际 {result.status}"
    assert len(external) == 1 and external[0].id

    sessions = await store.list()
    assert any(s.get("sessionId") == "persist-demo" for s in sessions), sessions
    assert os.path.exists(os.path.join(STORE_DIR, "persist-demo.json"))
    print("== 挂起已落盘：store.list() 含 persist-demo，JSON 文件存在")

    # 2) 恢复：resume_data 以挂起点 ID（工具场景即 call_id）为键注入裁决。
    #    进程重启后用同一 store 新建 Agent 同样可恢复（快照从 store 加载）。
    final = await agent.resume_run("persist-demo", {external[0].id: {"approved": True}})
    assert final.status == "completed", final.error
    assert "已批准" in final.output
    print(f"== resume_run 恢复完成 → {final.status}，输出：{final.output.strip()[:40]}…")


async def main() -> None:
    await demo_persist_and_resume()
    print("持久化与恢复演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
