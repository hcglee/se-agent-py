# 01 · create_model —— 模型接入

> `create_model` 是所有 LLM 能力的入口。它返回一个 `Model` 对象，供 `SEAgent` 消费。
> Python 版基于 `httpx` 手写 fetch + SSE 协议，零 LLM SDK 依赖。

## 快速上手

```python
from se_agent import create_model, ModelOptions

model = create_model(ModelOptions(
    base_url="https://api.openai.com/v1",   # 必填，OpenAI 兼容端点
    api_key="sk-...",                       # 选填，默认读 SE_API_KEY 环境变量
    model="gpt-4o-mini",                    # 选填，默认读 SE_MODEL
    timeout_ms=120_000,                     # 默认 120 秒
    headers={"X-Custom": "1"},              # 额外请求头
))
```

环境变量三件套（等价于上面）：

```bash
export SE_BASE_URL=https://api.openai.com/v1
export SE_API_KEY=sk-...
export SE_MODEL=gpt-4o-mini
```

```python
model = create_model()   # 从环境变量读
```

## 硅基流动（OpenAI 兼容）

项目提供 `create_siliconflow_model()`，统一从环境变量读取配置，不内置任何测试模型 ID：

```bash
export SILICONFLOW_API_KEY="你的 API Key"
export SILICONFLOW_MODEL="本次使用的模型 ID"
# 可选：SILICONFLOW_BASE_URL / SE_BASE_URL 覆盖端点（默认 https://api.siliconflow.cn/v1）
```

```python
from se_agent import create_siliconflow_model

model = create_siliconflow_model(timeout_ms=120_000)
```

默认 `base_url` 为 `https://api.siliconflow.cn/v1`，可被 `SILICONFLOW_BASE_URL` / `SE_BASE_URL` 环境变量或显式 `base_url` 参数覆盖；也可传入其他 `ModelOptions` 参数。模型是否支持流式、function calling 和强制 `tool_choice`，以服务商当前能力为准。

## ModelOptions 完整字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `base_url` | `str` | `SE_BASE_URL` | 协议端点，**不要**带 `/chat/completions`，协议层自动拼 |
| `api_key` | `str` | `SE_API_KEY` | Bearer Token |
| `model` | `str` | `SE_MODEL` | 默认模型名（可被 `LLMRequest.model` 覆盖） |
| `headers` | `dict[str, str]` | `{}` | 额外请求头（如企业网关标识） |
| `request_usage` | `bool` | `True` | 流式时是否请求 usage 统计（`stream_options.include_usage`） |
| `timeout_ms` | `int` | `120000` | 单请求超时（毫秒） |
| `name` | `str` | `model or "model"` | 模型对外名（事件中显示） |
| `provider_options` | `dict` | `None` | 厂商扩展参数（合并到请求体） |

## Model 协议（自定义模型）

`create_model` 返回的对象遵守 `Model` 抽象基类：

```python
from se_agent.core.types.llm import Model, LLMRequest, LLMResponse


class MyModel(Model):
    @property
    def name(self) -> str:
        return "my-model"

    @property
    def supports_stream(self):
        return True   # False 时 runner 自动降级 complete()

    async def complete(self, req: LLMRequest, opts=None) -> LLMResponse:
        ...

    def stream(self, req: LLMRequest, opts=None):
        # async generator：yield LLMStreamEvent
        ...
```

## 流式事件（6 种）

`model.stream()` 产出以下 6 种事件之一：

| type | 字段 | 说明 |
|---|---|---|
| `text_delta` | `delta: str` | 文本增量 |
| `reasoning_delta` | `delta: str` | 推理增量（思考链） |
| `tool_call_delta` | `index, id?, name?, args_delta` | 工具调用片段 |
| `content_part` | `part: ContentPart` | 多模态部件 |
| `finish` | `reason, usage?` | 完成（finish_reason） |
| `error` | `error` | 错误 |

Runner 会把流式事件聚合回一个完整 `LLMResponse`。

## 自定义请求参数（provider_options）

合并到请求体的最后一层，**优先级高于模型默认值**：

```python
model = create_model(ModelOptions(
    base_url="https://api.deepseek.com/v1",
    api_key="...",
    model="deepseek-chat",
    provider_options={
        "top_p": 0.9,
        "frequency_penalty": 0.1,
    },
))
```

单次运行也可以覆盖：

```python
agent.run("...", RunOptions(
    provider_options={"top_p": 0.5},   # run 级，覆盖 model 默认
    temperature=0.7,
    max_tokens=1024,
))
```

## 多模态输入

`ChatMessage.content` 接受 `str` 或 `list[ContentPart]`：

```python
from se_agent.core.types.content import TextPart, ImageUrlPart

run = agent.run([
    TextPart(text="这张图里有什么？"),
    ImageUrlPart(image_url={"url": "https://example.com/cat.jpg", "detail": "high"}),
])
```

## 完整示例：协议层独立使用

不通过 Agent，直接驱动协议：

```python
import asyncio
from se_agent import create_model, ModelOptions, TextDeltaStream
from se_agent.core.types.llm import LLMRequest, ChatMessage


async def main():
    model = create_model(ModelOptions(
        base_url="https://api.openai.com/v1",
        api_key="sk-...",
        model="gpt-4o-mini",
    ))

    req = LLMRequest(messages=[
        ChatMessage(role="system", content="You are helpful."),
        ChatMessage(role="user", content="讲个笑话"),
    ])

    async for ev in model.stream(req):
        if isinstance(ev, TextDeltaStream):
            print(ev.delta, end="", flush=True)


asyncio.run(main())
```

## 常见陷阱

| 现象 | 原因 |
|---|---|
| `ProtocolError: 缺少 baseURL` | 没传 `base_url` 也没设 `SE_BASE_URL` |
| 请求超时 | 默认 120s；长任务加 `timeout_ms` |
| `supports_stream=False` 时无法流式 | Runner 自动降级到 `complete()`，无文本增量事件 |
| `stream_options.include_usage` 不被识别 | 设 `request_usage=False`（部分私有网关不支持） |

下一篇：[02 · create_tool / @tool —— 工具定义](./02-tool.md)
