"""21 · 委派协作增强：会话延续 / 后台执行 / 文件透传（15-agent-tool 教程配套）。

用真实模型验证 create_agent_tool 的三项协作能力：
1. 会话延续（persistent + session）：同名会话跨调用携带协作历史，
   子 Agent 记忆独立于主 Agent——第二次委派能准确复述第一次定稿的内容
2. 后台执行（background）：委派立即返回 ticketId（主 Agent 并行做别的真实任务），
   随后 wait 收取子任务结论
3. 文件透传：机制（文件提取 / 子输入组装 / files=false）由离线测试覆盖；
   图片腿需要视觉模型——设置 SE_VL_MODEL=<视觉模型 ID> 启用
   （纯文本模型如 GLM-5.3-Flash 会跳过该腿）

运行：PYTHONPATH=项目根 python3 docs/examples/21_delegation_collab.py
"""
import asyncio
import base64
import os
import struct
import uuid
import zlib
from types import SimpleNamespace

from se_agent import (
    SEAgent, AgentConfig, ToolCallCompletedEvent, tool,
    create_siliconflow_model, create_agent_tool,
)


class _ForceTool:
    """第一步强制模型调用指定工具（保证演示路径确定）。"""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    async def on_llm_call(self, scope, next):
        if scope.run.step == 0:
            scope.request.tool_choice = {"type": "function", "function": {"name": self.tool_name}}
        await next()


def _ctx(input=None, call_id: str = "c1"):
    """构造 delegate 工具所需的运行上下文（模拟主 Agent 的工具调用现场）。"""
    run = SimpleNamespace(depth=0, session_id="main-1", run_id="r-main", input=input)
    return SimpleNamespace(run=run, call_id=call_id, signal=None)


# ---------- 1. 会话延续：同名会话跨调用携带协作历史 ----------

async def demo_persistent_session() -> None:
    dev = SEAgent(AgentConfig(
        name="developer",
        system_prompt="你是开发。回答必须精确引用会话历史中已确认的内容，不要编造。",
        model=create_siliconflow_model(),
        max_steps=2,
    ))
    delegate = create_agent_tool(agent=dev, name="delegate_to_developer", persistent=True)

    # 第 1 次委派：定稿方案编号（call_id=c1）
    out1 = await delegate.execute(
        {"task": "请只输出一句：方案编号 S-77 已定稿", "session": "arch"},
        _ctx(call_id="c1"),
    )
    assert "S-77" in out1, f"第 1 次委派应定稿 S-77，实际：{out1!r}"
    print(f"== 第 1 次委派（定稿）：{out1.strip()[:50]}…")

    # 第 2 次委派：call_id 已变化，但同名会话自动携带第 1 次的任务与结论
    out2 = await delegate.execute(
        {"task": "不要编造：只回答此前会话中定稿的方案编号是什么（格式 S-XX）", "session": "arch"},
        _ctx(call_id="c2"),
    )
    assert "S-77" in out2, f"会话延续应让子 Agent 记得 S-77，实际：{out2!r}"
    print(f"== 第 2 次委派（延续会话）：{out2.strip()[:50]}…")

    # 未命名会话：全新会话，不携带历史
    out3 = await delegate.execute({"task": "只回答：你此前会话中有什么定稿编号？没有就说没有"}, _ctx(call_id="c3"))
    assert "S-77" not in out3, f"未命名会话不应携带历史，实际：{out3!r}"
    print("== 未命名会话：无历史（与延续会话隔离）✓")
    print("会话延续演示通过。\n")


# ---------- 2. 后台执行：提交立即返回 ticketId，主 Agent 并行做别的 ----------

@tool
async def slow_probe() -> str:
    """耗时探测：等待 2 秒后返回固定标记。"""
    await asyncio.sleep(2)
    return "后台探测完成：OK-42"


async def demo_background() -> None:
    worker = SEAgent(AgentConfig(
        name="worker",
        system_prompt="收到任务后调用 slow_probe 工具，并把工具结果原文汇报。",
        model=create_siliconflow_model(),
        tools=[slow_probe],
        middleware=[_ForceTool("slow_probe")],
        max_steps=3,
    ))
    delegate = create_agent_tool(agent=worker, name="delegate_to_worker", background=True)

    # 提交后台任务：立即返回（不等子 Agent 跑完）
    first = await delegate.execute({"task": "执行耗时探测并汇报结果原文"}, _ctx())
    assert "ticketId=" in first, f"应立即返回 ticketId，实际：{first!r}"
    assert "OK-42" not in first
    tid = first.split("ticketId=")[1].split("\n")[0].strip()
    print(f"== 后台任务已提交：{tid}（立即返回，未阻塞）")

    # 主 Agent 期间可以先做别的任务：并行跑一个真实模型问答
    echo = SEAgent(AgentConfig(
        name="echo", system_prompt="直接一句话回答。", model=create_siliconflow_model(),
    ))
    other = echo.run("用一句话介绍什么是 AI Agent 框架")
    async for _ in other:
        pass
    other_result = await other
    assert other_result.status == "completed" and other_result.output.strip()
    print(f"== 期间主 Agent 并行完成了另一任务：{other_result.output.strip()[:40]}…")

    # 收取后台结论
    out = await delegate.execute({"wait": tid, "timeout_sec": 60}, _ctx())
    assert "OK-42" in out, f"收取结果应包含子任务结论，实际：{out!r}"
    print(f"== 收取后台结论：{out.strip()[:50]}…")

    missing = await delegate.execute({"wait": "t-nope"}, _ctx())
    assert "未知 ticketId" in missing
    print("后台执行演示通过。\n")


# ---------- 3. 文件透传（需要视觉模型：SE_VL_MODEL） ----------

def _png_data_url() -> str:
    def chunk(t: bytes, d: bytes) -> bytes:
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    png = chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    return f"data:image/png;base64,{base64.b64encode(png).decode()}"


async def demo_files_passthrough() -> None:
    vl_model = os.environ.get("SE_VL_MODEL")
    if not vl_model:
        print("== 文件透传（图片腿）：当前 SE_MODEL 为纯文本模型，跳过。")
        print("   机制（文件提取/子输入组装/files=false）已由离线测试覆盖；")
        print("   设置 SE_VL_MODEL=<视觉模型 ID> 可启用本腿。\n")
        return

    model = create_siliconflow_model(model=vl_model)
    reviewer = SEAgent(AgentConfig(
        name="reviewer", system_prompt="直接回答。", model=model, max_steps=2,
    ))
    delegate = create_agent_tool(agent=reviewer, name="delegate_to_reviewer")

    image = {"type": "image_url", "image_url": {"url": _png_data_url()}}
    ctx = _ctx(input=[{"type": "text", "text": "请评审这张图"}, image])
    out = await delegate.execute({"task": "你是否收到了一张图片？只回答收到或没收到。"}, ctx)
    assert "收到" in out, f"子 Agent 应收到透传的图片，实际：{out!r}"
    print(f"== 文件透传：子 Agent 回复「{out.strip()[:30]}…」")
    print("文件透传演示通过。\n")


async def main() -> None:
    await demo_persistent_session()
    await demo_background()
    await demo_files_passthrough()
    print("委派协作增强演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
