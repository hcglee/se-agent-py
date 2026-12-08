"""06 · 真实模型结构化输出：RunOptions.schema + 强制结构化工具。"""
import asyncio
import json

from _render import render_run
from se_agent import AgentConfig, RunOptions, SEAgent, create_siliconflow_model


async def main():
    schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "age": {"type": "integer"},
            "hobbies": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["name", "age", "hobbies"],
    }

    agent = SEAgent(AgentConfig(
        name="extractor",
        system_prompt="你是信息抽取器，只根据用户提供的信息生成结构化结果。",
        model=create_siliconflow_model(),
    ))

    run = agent.run(
        "张三，30 岁，喜欢爬山和读书。",
        RunOptions(schema=schema),
    )
    await render_run(run)               # 结构化模式下模型强制调用虚拟工具，可见 ▶/✓ 工具行
    result = await run
    print(f"状态: {result.status}")
    if result.status != "completed":
        raise RuntimeError(f"结构化输出失败: {result.error}")
    print(f"结构化输出: {json.dumps(result.structured_output, ensure_ascii=False, indent=2)}")

    parsed = result.structured_output
    assert parsed["name"] == "张三"
    assert parsed["age"] == 30
    assert set(parsed["hobbies"]) == {"爬山", "读书"}


if __name__ == "__main__":
    asyncio.run(main())
