# 11 · 结构化输出

> 让模型输出严格符合 JSON Schema 的结构化数据。se-agent 通过**虚拟工具 + tool_choice 强制**实现，无需依赖厂商的 `response_format`。

## 快速上手

```python
from se_agent import SEAgent, AgentConfig, RunOptions

schema = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "age": {"type": "integer"},
        "hobbies": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "age"],
}

agent = SEAgent(AgentConfig(name="extractor", system_prompt="提取信息", model=model))

run = agent.run("张三，30 岁，喜欢爬山和读书", RunOptions(schema=schema))
result = await run

print(result.structured_output)
# {"name": "张三", "age": 30, "hobbies": ["爬山", "读书"]}
```

## 工作原理

设置 `RunOptions.schema` 后，Runner 自动注入 `StructuredOutputMiddleware`：

1. **工具注入**：注册一个虚拟工具 `generate_structured_response`，参数就是你的 schema
2. **tool_choice 强制**：请求带 `tool_choice = {"type": "function", "function": {"name": "generate_structured_response"}}`，强制模型必须调这个工具
3. **解析**：模型的工具调用参数即为结构化数据
4. **结果回填**：`AgentRunResult.structured_output` 自动填充

这个工具标记了 `terminates=True`，调用后立即结束 run。

## 为什么用 tool_choice 而非 response_format？

| 方式 | 兼容性 |
|---|---|
| `response_format={"type": "json_schema"}` | 仅 OpenAI 新版本 + 部分私有部署支持 |
| **tool_choice 强制** | 几乎所有支持 function calling 的服务商都支持 |

## 中间件形式

`RunOptions.schema` 是语法糖。如果想显式控制：

```python
from se_agent import StructuredOutputMiddleware

mw = StructuredOutputMiddleware(schema)
agent = SEAgent(AgentConfig(..., middleware=[mw]))

# 不需要再传 RunOptions.schema
run = agent.run("...")
result = await run
print(result.structured_output)
```

## 完整示例：简历解析

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions


RESUME_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "email": {"type": "string", "format": "email"},
        "years_of_experience": {"type": "integer"},
        "skills": {
            "type": "array",
            "items": {"type": "string"},
        },
        "education": {
            "type": "object",
            "properties": {
                "school": {"type": "string"},
                "degree": {"type": "string"},
            },
        },
    },
    "required": ["name", "email", "years_of_experience"],
}


async def main():
    agent = SEAgent(AgentConfig(
        name="resume-parser",
        system_prompt="解析简历文本，提取结构化信息",
        model=model,
    ))

    resume_text = """
    李雷，邮箱 lilei@example.com，10 年工作经验。
    技能：Python, Go, K8s, PostgreSQL。
    毕业于清华大学，计算机科学学士。
    """

    run = agent.run(resume_text, RunOptions(schema=RESUME_SCHEMA))
    result = await run
    print(result.structured_output)
    # {
    #   "name": "李雷",
    #   "email": "lilei@example.com",
    #   "years_of_experience": 10,
    #   "skills": ["Python", "Go", "K8s", "PostgreSQL"],
    #   "education": {"school": "清华大学", "degree": "学士"}
    # }


asyncio.run(main())
```

## 错误处理

模型不调用工具 / 参数不合法时：

```python
from se_agent import SEError

run = agent.run("...", RunOptions(schema=schema))
result = await run
if result.status == "failed":
    # 可能：模型未调用 generate_structured_response
    # 或：参数不是合法 JSON
    print(result.error)
```

校验规则（`_parse_structured`）：
- 必须是合法 JSON
- `schema.type == "object"` 时必须是 dict
- 不做完整 JSON Schema 验证（如需完整校验，自己接 `jsonschema` 库）

## 嵌套 schema 示例

```python
schema = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sku": {"type": "string"},
                    "qty": {"type": "integer"},
                },
                "required": ["sku", "qty"],
            },
        },
        "total": {"type": "number"},
    },
    "required": ["items", "total"],
}
```

## 与普通文本输出的区别

| 场景 | 用 `RunOptions.schema` | 用普通文本 |
|---|---|---|
| 需要解析为 Python 对象 | ✅ | ❌（要自己解析） |
| 字段类型有强约束 | ✅ | ❌ |
| 开放性回答 | ❌ | ✅ |
| 写作、对话 | ❌ | ✅ |

## 服务商兼容性

| 服务商 | tool_choice 强制 |
|---|---|
| OpenAI | ✅ |
| DeepSeek | ✅ |
| Anthropic（通过 OpenAI 兼容代理） | ✅ |
| 私有部署（vLLM/Ollama） | 视具体实现，建议先测 |

不支持时报错：`SEError: 模型未返回结构化输出...`

下一篇：[12 · 持久化](./12-persistence.md)
