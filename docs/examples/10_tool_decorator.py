"""10 · @tool 装饰器：自动派生 schema + 真实模型工具调用。"""
import asyncio
import json
from typing import Optional

from pydantic import BaseModel, Field

from _render import StreamRenderer
from se_agent import (
    AgentConfig,
    SEAgent,
    ToolCallCompletedEvent,
    create_siliconflow_model,
    tool,
)


@tool
async def add(a: int, b: int) -> str:
    """计算两个整数的和。

    Args:
        a: 第一个加数
        b: 第二个加数
    """
    return str(a + b)


@tool
async def search(query: str, limit: int = 5, lang: Optional[str] = None) -> str:
    """搜索本地教学资料。

    Args:
        query: 搜索关键词
        limit: 返回数量上限
        lang: 语言代码（zh/en）
    """
    return f"搜索 '{query}' (limit={limit}, lang={lang or 'auto'})"


class TransferInput(BaseModel):
    to: str = Field(description="收款人")
    amount: float = Field(description="金额", gt=0)
    memo: Optional[str] = Field(default=None, description="备注")


@tool
async def transfer(args: TransferInput) -> str:
    """转账。"""
    return f"已向 {args.to} 转账 ¥{args.amount}"


@tool(name="delete_user", description="删除用户（危险操作）", permission="deny")
async def _delete(user_id: str) -> str:
    return f"已删除 {user_id}"


async def main():
    print("=== add 工具的 schema ===")
    print(json.dumps(add.parameters, ensure_ascii=False, indent=2))
    print("\n=== search 工具的 schema ===")
    print(json.dumps(search.parameters, ensure_ascii=False, indent=2))
    print("\n=== transfer 工具的 schema（来自 Pydantic）===")
    print(json.dumps(transfer.parameters, ensure_ascii=False, indent=2))

    agent = SEAgent(AgentConfig(
        name="decorator-demo",
        system_prompt="你是计算器。必须调用 add 完成加法，再根据工具结果回答。",
        model=create_siliconflow_model(),
        tools=[add, search, transfer],
        max_steps=5,
    ))
    run = agent.run("请计算 17 加 25。")
    renderer = StreamRenderer()
    tool_results = []
    async for ev in run:
        renderer.feed(ev)
        if isinstance(ev, ToolCallCompletedEvent):
            tool_results.append(ev.result)
    renderer.close()

    result = await run
    print("\n=== 运行结果 ===")
    if result.status != "completed":
        raise RuntimeError(f"运行失败: {result.error}")
    if not any(r.get("name") == "add" and r.get("content") == "42" for r in tool_results):
        raise AssertionError("真实模型未按预期调用 add(a=17,b=25)")


if __name__ == "__main__":
    asyncio.run(main())
