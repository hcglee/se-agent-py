"""20-errors 教程配套：错误摘要与恢复——失败 run 的结构化错误 / retryable 启发 / 重试。

运行：PYTHONPATH=项目根 python3 docs/examples/19_error_handling_demo.py
"""
import asyncio

from se_agent import (
    SEAgent, AgentConfig, create_model, ModelOptions,
    to_error_summary, create_siliconflow_model,
)
from _render import render_run


async def demo_structured_error() -> None:
    """指向不存在的端点 → run 失败，result.error 是结构化摘要（可分类展示）。"""
    bad_model = create_model(ModelOptions(
        base_url="http://127.0.0.1:1/v1",      # 必然连接失败
        api_key="sk-demo",
        model="whatever",
        timeout_ms=3000,
    ))
    agent = SEAgent(AgentConfig(
        name="fragile",
        system_prompt="你是助手。",
        model=bad_model,
        max_steps=2,
    ))
    run = agent.run("你好")
    try:
        await render_run(run, show_tools=False)
    except Exception:
        pass  # 失败事件也会流经 run；异常在 await 终值时收口
    result = await run
    assert result.status == "failed", f"应 failed，实际 {result.status}"
    assert result.output is None
    assert result.error, "失败 run 应携带错误摘要"

    summary = to_error_summary(Exception(result.error.get("message", "")) if isinstance(result.error, dict) else result.error)
    error = result.error if isinstance(result.error, dict) else summary
    print("== 结构化错误字段 ==")
    for k in ("name", "message", "status", "retryable"):
        if k in error:
            print(f"   {k}: {error[k]}")
    assert "name" in error and "message" in error
    # 业务侧按字段分类展示（不解析 message 文本）
    if error.get("retryable"):
        print("   → 判定可重试：稍后重试")
    elif error.get("status"):
        print("   → HTTP 错误：检查密钥/参数")
    else:
        print("   → 网络/连接错误：检查端点与网络")
    print()


async def demo_recover_with_retry() -> None:
    """同一业务先失败后恢复：换上可用模型重试即可（框架不吞错误，也不要求特殊恢复代码）。"""
    agent = SEAgent(AgentConfig(
        name="resilient",
        system_prompt="你是助手，一句话回答。",
        model=create_siliconflow_model(),
        max_steps=2,
    ))
    run = agent.run("用一句话说明什么是幂等性")
    await render_run(run, show_tools=False)
    result = await run
    assert result.status == "completed", result.error
    assert result.output.strip()
    print(f"== 换用可用模型重试 → status={result.status}，输出：{result.output.strip()[:36]}…")


async def main() -> None:
    await demo_structured_error()
    await demo_recover_with_retry()
    print("错误处理演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
