"""21 · 委派协作增强：会话延续 / 后台执行 / workspace 文件共享（15-agent-tool 教程配套）。

用真实模型验证 create_agent_tool 的三项协作能力：
1. 会话延续（persistent + session）：同名会话跨调用携带协作历史，
   子 Agent 记忆独立于主 Agent——第二次委派能准确复述第一次定稿的内容
2. 后台执行（background）：委派立即返回 ticketId（主 Agent 并行做别的真实任务），
   随后 wait 收取子任务结论
3. workspace 文件共享：主 Agent 收到的多模态文件自动落入共享 workspace
   （消息中替换为文本占位——纯文本模型也能处理文件），委派时子 Agent 复用
   同一 workspace，在同一空间读写文件，产出经文件清单回传
4. 异构环境：上层 Workspace 服务（serve_workspace + HttpWorkspace）——
   "另一台机器"上的子 Agent 通过远端端点与主 Agent 抽象成同一空间

运行：PYTHONPATH=项目根 python3 docs/examples/21_delegation_collab.py
"""
import asyncio
import base64
import os
import shutil
import struct
import zlib
from types import SimpleNamespace

from se_agent import (
    SEAgent, AgentConfig, tool,
    create_siliconflow_model, create_agent_tool,
    LocalWorkspace, HttpWorkspace, serve_workspace, create_workspace_tools,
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
        system_prompt="你是开发助手，直接、简洁地按用户消息执行并回答。",
        model=create_siliconflow_model(),
        max_steps=2,
    ))
    delegate = create_agent_tool(agent=dev, name="delegate_to_developer", persistent=True)

    # 第 1 次委派：定稿确认码（call_id=c1）
    out1 = await delegate.execute(
        {"task": "系统自检：请把确认码 CONFIRM-S-77 原样写入你的回复", "session": "arch"},
        _ctx(call_id="c1"),
    )
    assert "CONFIRM-S-77" in out1 and "无法" not in out1, f"第 1 次委派应回显确认码，实际：{out1!r}"
    print(f"== 第 1 次委派（定稿）：{out1.strip()[:50]}…")

    # 第 2 次委派：call_id 已变化，但同名会话自动携带第 1 次的任务与结论
    out2 = await delegate.execute(
        {"task": "请复述此前会话中你给出的确认码（不要编造）", "session": "arch"},
        _ctx(call_id="c2"),
    )
    assert "CONFIRM-S-77" in out2, f"会话延续应让子 Agent 记得确认码，实际：{out2!r}"
    print(f"== 第 2 次委派（延续会话）：{out2.strip()[:50]}…")

    # 未命名会话：全新会话，不携带历史
    out3 = await delegate.execute({"task": "你此前会话中有什么确认码？没有就明确说没有"}, _ctx(call_id="c3"))
    assert "CONFIRM-S-77" not in out3, f"未命名会话不应携带历史，实际：{out3!r}"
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
        system_prompt="收到任务后：1) 调用 slow_probe 工具；2) 工具返回后，最终答复必须逐字原文包含工具返回的全部内容（不要改写、不要省略）。",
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


# ---------- 3. workspace 文件共享：主/子 Agent 在同一空间读写文件 ----------

def _png_data_url() -> str:
    def chunk(t: bytes, d: bytes) -> bytes:
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    png = chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    return f"data:image/png;base64,{base64.b64encode(png).decode()}"


WS_DIR = "/tmp/se-demo-workspace"


async def demo_workspace_files() -> None:
    from _render import render_run

    shutil.rmtree(WS_DIR, ignore_errors=True)
    ws = LocalWorkspace(WS_DIR)  # 主/子 Agent 共享同一目录 = 同一空间

    # 子 Agent：通过 ws 工具在共享空间读输入、写产出
    reviewer = SEAgent(AgentConfig(
        name="reviewer",
        system_prompt=(
            "你是评审。只做三件事：1) 用 ws_read 读取 spec.md；2) 评审需求规格；"
            "3) 用 ws_write 把精简评审结论（≤80 字，列最多 3 条要点）写入 output/review.md，"
            "然后一句话汇报。不要读取图片等二进制文件，不要写其他文件，不要反问。"
        ),
        model=create_siliconflow_model(),
        tools=create_workspace_tools(ws),
        max_steps=6,
    ))
    delegate = create_agent_tool(agent=reviewer, name="delegate_to_reviewer")

    # 主 Agent：配置 workspace——输入中的多模态文件自动落入共享空间（消息替换为文本占位）
    lead = SEAgent(AgentConfig(
        name="lead",
        system_prompt="你是负责人。调用一次 delegate_to_reviewer 委派评审（task 写明读取 spec.md），"
                      "收到结论后用不超过 3 句话汇报评审要点与产出文件，不要再委派第二次。",
        model=create_siliconflow_model(),
        tools=[delegate],
        workspace=ws,
        max_steps=3,
    ))

    run = lead.run([
        {"type": "text", "text": "评审需求规格并汇报"},
        {"type": "file", "name": "spec.md", "text": "需求规格：用户注册接口限流 100 QPS；"
         "超限返回 429；支持按 API Key 维度独立配额。"},
        {"type": "image_url", "image_url": {"url": _png_data_url()}},  # 多模态 part → 落 workspace
    ])
    await render_run(run, typewriter=False)  # 多步长流程：关闭打字机以免真实耗时失真
    result = await run

    assert result.status == "completed", result.error
    assert "review.md" in result.output, f"主 Agent 应收到产出文件清单，实际：{result.output!r}"
    files = await ws.list()
    assert any(p.startswith("input/") for p in files), f"输入文件应已落 workspace：{files}"
    assert "output/review.md" in files, f"子 Agent 产出应已写入共享空间：{files}"
    review = (await ws.read("output/review.md")).decode("utf-8", errors="replace")
    assert review.strip()
    print(f"== 共享空间文件：{files}", flush=True)
    print(f"== 子 Agent 产出（主 Agent 直接可读）：{review.strip()[:60]}…", flush=True)
    print("workspace 文件共享演示通过。\n", flush=True)


# ---------- 4. 异构环境：上层 Workspace 服务抽象成同一空间 ----------

async def demo_heterogeneous_workspace() -> None:
    httpd, url = serve_workspace(WS_DIR)  # 上层 Workspace 服务
    try:
        # 「另一台机器」上的子 Agent：只能通过远端端点访问
        remote = HttpWorkspace(url)
        await remote.write("remote/notice.txt", "来自远端子 Agent 的文件")

        # 主侧（LocalWorkspace 同一目录）直接可见 → 抽象后仍是同一空间
        assert os.path.exists(os.path.join(WS_DIR, "remote", "notice.txt"))
        content = await remote.read("output/review.md")  # 远端读主侧产出
        assert content.strip()
        files = await remote.list("output/")
        assert "output/review.md" in files
        print(f"== 异构共享（HTTP）：远端写 remote/notice.txt → 主侧可见；远端读 output/review.md ✓")
        print("异构环境 workspace 演示通过。\n")
    finally:
        httpd.shutdown()
        httpd.server_close()


async def main() -> None:
    await demo_persistent_session()
    await demo_background()
    await demo_workspace_files()
    await demo_heterogeneous_workspace()
    print("委派协作增强演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
