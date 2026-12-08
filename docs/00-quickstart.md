# 00 · 快速开始

> 5 分钟跑通第一个 se-agent。示例直接调用硅基流动的真实 OpenAI 兼容接口，不使用模拟模型。

## 安装

se-agent Python 版以源码形式提供：

```bash
pip install pydantic httpx
```

将仓库根目录加入 `PYTHONPATH`（或把 `se_agent/` 包复制到项目里）：

```bash
export PYTHONPATH=/workspace:$PYTHONPATH
```

## 配置模型凭据

通过环境变量注入密钥和模型 ID，不要把 API Key 写进源码：

```bash
export SILICONFLOW_API_KEY="你的 API Key"
export SILICONFLOW_MODEL="支持 function calling 的模型 ID"
```

默认接口地址为 `https://api.siliconflow.cn/v1`。如需使用其他 OpenAI 兼容服务，可改用 `create_model(ModelOptions(...))`。

## 最小可运行示例

文件：[examples/00_hello.py](./examples/00_hello.py)

```python
import asyncio

from se_agent import (
    SEAgent, AgentConfig, RunOptions, tool,
    create_siliconflow_model,
    TextDeltaEvent, ToolCallStartedEvent,
    ToolCallCompletedEvent, RunCompletedEvent,
)


# 1) 定义工具：@tool 自动从签名、类型和 docstring 派生 JSON Schema
@tool
async def add(a: int, b: int) -> str:
    """计算两个整数的和。

    Args:
        a: 第一个加数
        b: 第二个加数
    """
    return str(a + b)


# 2) 创建真实模型：只从环境变量读取 API Key 和模型 ID
model = create_siliconflow_model()

# 3) 组装 Agent
agent = SEAgent(AgentConfig(
    name="calculator",
    system_prompt=(
        "你是计算器。遇到加法必须调用 add 工具，不要心算；"
        "拿到工具结果后，用一句中文给出最终答案。"
    ),
    model=model,
    tools=[add],
    max_steps=5,
))


# 4) 运行并按事件具体类型消费
async def main():
    run = agent.run("请计算 23 加 19。", RunOptions(session_id="demo-real-model"))

    async for ev in run:
        if isinstance(ev, TextDeltaEvent):
            print(ev.delta, end="", flush=True)
        elif isinstance(ev, ToolCallStartedEvent):
            print(f"\n[工具开始] {ev.call.name}: {ev.call.arguments}")
        elif isinstance(ev, ToolCallCompletedEvent):
            print(f"\n[工具完成] {ev.result}")
        elif isinstance(ev, RunCompletedEvent):
            print(f"\n完成，共 {ev.steps} 步")

    result = await run
    print(f"\n最终输出: {result.output}  状态: {result.status}")
    if result.status != "completed":
        raise RuntimeError(f"运行失败: {result.error}")


if __name__ == "__main__":
    asyncio.run(main())
```

运行：

```bash
python3 docs/examples/00_hello.py
```

## 事件判断使用 isinstance

不要依赖 `ev.type == "llm_text_delta"` 这类字符串分支。每个事件都有独立类，顶层已导出：

```python
from se_agent import TextDeltaEvent, ToolCallCompletedEvent

async for ev in run:
    if isinstance(ev, TextDeltaEvent):
        print(ev.delta)
    elif isinstance(ev, ToolCallCompletedEvent):
        print(ev.result)
```

`ev.type` 仍可用于日志、序列化和 EventBus 的字符串订阅；业务分支优先使用 `isinstance`，这样能获得明确的事件字段类型，也能识别事件子类。

## 关键概念速记

| 概念 | 一句话 |
|---|---|
| `Model` | LLM 抽象，协议层完成 `complete()` 或 `stream()` |
| `Tool` | 带 JSON Schema 的可调用函数；推荐用 `@tool` 装饰器定义 |
| `SEAgent` | 把 model + tools + 中间件组装成可运行的智能体 |
| `AgentRun` | `agent.run()` 返回的句柄，**既可 `async for` 消费事件，也可 `await` 等结果** |
| `SEEvent` | 20 类事件基类；使用 `isinstance` 判断具体事件 |
| `Memory` | 加载/追加/清空历史消息 |
| `Middleware` | 在 Run / LLMCall / Acting 三个阶段挂钩子 |
| `Strategy` | 编排策略，默认 ReAct，另有 PlanExecute |

下一篇：[01 · create_model —— 模型接入](./01-model.md)
