# 02 · create_tool 与 @tool —— 工具定义

> 工具是 Agent 与外界交互的唯一通道。
> se-agent 提供两种定义方式：**`@tool` 装饰器**（推荐，自动派生 schema）和 **`create_tool`**（手写 schema，更精细控制）。

## 方式一：@tool 装饰器（推荐）

直接从函数签名 + 类型注解 + docstring 自动派生 JSON Schema：

```python
from se_agent import tool


@tool
async def add(a: float, b: float) -> str:
    """计算两个数的和。

    Args:
        a: 第一个加数
        b: 第二个加数
    """
    return str(a + b)


agent = SEAgent(AgentConfig(name="calculator", model=model, tools=[add]))
```

**自动派生的 schema**（与你之前手写的完全一致）：

```json
{
  "type": "object",
  "properties": {
    "a": {"type": "number", "description": "第一个加数"},
    "b": {"type": "number", "description": "第二个加数"}
  },
  "required": ["a", "b"]
}
```

### 支持的类型映射

| Python 类型 | JSON Schema |
|---|---|
| `str` | `{"type": "string"}` |
| `int` | `{"type": "integer"}` |
| `float` | `{"type": "number"}` |
| `bool` | `{"type": "boolean"}` |
| `list[X]` | `{"type": "array", "items": schema(X)}` |
| `dict[K, V]` | `{"type": "object"}` |
| `Optional[X]` | 同 X，且不进 `required` |
| `Literal["a", "b"]` | `{"enum": ["a", "b"]}` |
| `BaseModel` 子类 | `model.model_json_schema()` |

### 默认值 / Optional → 非必填

```python
@tool
async def search(query: str, limit: int = 5, lang: Optional[str] = None) -> str:
    """搜索互联网。"""
    return "..."
```

派生 schema：
- `required: ["query"]`（只有 query 必填）
- `limit` / `lang` 都可选

### Pydantic 模型作为参数

参数较多或需要复杂校验时，用 BaseModel：

```python
from pydantic import BaseModel, Field


class AddInput(BaseModel):
    a: float = Field(description="第一个加数")
    b: float = Field(description="第二个加数", gt=0)  # 必须 > 0


@tool
async def add(args: AddInput) -> str:
    """计算两个数的和。"""
    return str(args.a + args.b)
```

`AddInput.model_json_schema()` 直接作为工具 schema（含 `gt: 0` 等约束）。

### docstring 提取描述

```python
@tool
async def search(query: str, limit: int = 5) -> str:
    """搜索互联网，返回相关结果。

    Args:
        query: 搜索关键词
        limit: 返回结果数量上限
    """
    ...
```

- 工具描述 = docstring 首段
- 参数描述 = `Args:` 段对应条目

### 装饰器参数（覆盖自动派生）

```python
@tool(
    name="custom_add",          # 覆盖函数名
    description="自定义加法",   # 覆盖 docstring 描述
    parallel=False,             # 不可并行
    permission="deny",          # 禁用
    background=True,            # 后台竞速
    terminates=False,           # 是否终止 run
)
async def add(a: float, b: float) -> str:
    return str(a + b)
```

### ctx 注入

需要 ToolContext 时，函数签名加 `ctx` 参数：

```python
@tool
async def long_task(steps: int, ctx=None) -> str:
    for i in range(steps):
        if ctx.signal.cancelled:
            return "已取消"
        ctx.run.emit("progress", {"step": i})
    return "完成"
```

## 方式二：create_tool（手写 schema）

需要精确控制 schema 时用：

```python
from se_agent import create_tool


async def search_execute(args, ctx):
    q = args["query"]
    return f"[mock] 搜索 {q} 的结果..."


search = create_tool(
    name="search",
    description="搜索互联网，返回相关结果",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
        },
        "required": ["query"],
    },
    execute=search_execute,
)
```

## 两种方式对比

| 维度 | @tool | create_tool |
|---|---|---|
| schema | 自动派生 | 手写 |
| 描述 | docstring | 显式 |
| 参数校验 | 类型注解 / Pydantic | 自行处理 |
| 适合 | 大多数场景 | 需要精细控制 schema |

## 方法标注风格：collect_tools

把一个类的一组方法批量定义为工具（对齐 TS @tool/collectTools）：

```python
from se_agent import tool, collect_tools


class Calc:
    @tool({"name": "add", "description": "加法"})
    async def add(self, args, ctx=None):
        return str(args["a"] + args["b"])

    @tool({"name": "mul", "description": "乘法", "parallel": False})
    async def mul(self, args, ctx=None):
        return str(args["a"] * args["b"])


tools = collect_tools(Calc())
agent = SEAgent(AgentConfig(..., tools=tools))
```

- schema 缺省 = 从方法签名派生（与函数式 @tool 单一事实源一致）；`"schema"` 显式声明优先
- 方法第一个参数收 args dict，第二个参数可选收 ctx
- 方法可返回 str（自动包成 `{"content": ...}`）或完整 dict

把它传给 `SEAgent(AgentConfig(tools=[search]))` 即可被模型调用。

## 参数详解

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `name` | `str` | — | 工具名（注册到 registry 的 key） |
| `description` | `str` | — | 给模型看的描述 |
| `parameters` | `dict` | — | JSON Schema（`type=object`） |
| `execute` | `async (args, ctx) -> str \| dict` | — | 执行体 |
| `parallel` | `bool` | `True` | 是否可与其他工具并行执行 |
| `permission` | `"deny" \| callable` | `None` | 权限决策（见审批篇） |
| `background` | `bool` | `False` | 是否启用后台竞速 |
| `terminates` | `bool` | `False` | 执行后立即结束 run（如 `generate_structured_response`） |

## execute 签名

```python
async def execute(args: dict, ctx: ToolContext) -> str | dict | AsyncIterator:
    """
    args: 已 JSON 解析的参数字典
    ctx:  ToolContext，含 run / call_id / signal / suspend
    """
```

### 返回值约定

| 返回 | 含义 |
|---|---|
| `str` | 工具最终产出（进入 tool 消息） |
| `{"content": str, "data": any}` | 文本产出 + 结构化数据（`data` 会被存入 `ToolResult.data`） |
| `AsyncIterator[str \| dict]` | 流式产出，逐块消费（见下） |

## ToolContext

```python
ctx.run          # RunContext：run_id / session_id / agent_name / depth / vars ...
ctx.call_id      # 本次 tool_call 的 id（模型生成）
ctx.signal       # 取消信号（.cancelled / .is_set()）
ctx.suspend(payload=None, opts=None)  # 任意点挂起（见 05-control）
```

## 并行控制

**默认所有工具都可并行**。当模型一次返回多个 tool_calls 时，Runner 会把可并行的相邻段并行调度：

```python
# 危险工具串行
@tool(parallel=False)
async def delete_user(user_id: str) -> str:
    """删除用户。"""
    return f"已删除 {user_id}"
```

## 权限决策

工具可以声明权限函数，在执行前拦截。**权限与工具定义在一起**（`@tool(permission=...)`），
权限函数只服务本工具——按调用方、按参数判断，不需要用 `call.name` 字符串匹配区分工具；
参数经 `call.args` 已解析成 dict，无需手写 `json.loads`：

```python
async def permission(ctx, call):
    # ctx 是 RunContext；call 是 ToolCall，call.args 为已解析参数 dict
    if ctx.run.user_id == "admin":
        return {"action": "approve"}
    if call.args.get("query"):
        return {"action": "modify", "args": {**call.args, "query": "safe:" + call.args["query"]}}
    return None


@tool(permission=permission)
async def do_x(query: str) -> str:
    """执行受限操作。"""
    return query


# 或直接禁用
@tool(permission="deny")
async def y() -> str:
    """已禁用的工具。"""
    return ""
```

返回决策的三种 action：
- `approve`：放行
- `deny`：拒绝，`reason` 会作为 `ToolResult.content` 回传给模型
- `modify`：用 `args` 字段改写参数后继续执行

## 后台竞速

长任务工具可声明 `background=True`，超过阈值未完成就转入后台：

```python
slow = create_tool(
    name="slow_train",
    description="训练模型（可能耗时数分钟）",
    background=True,
    parameters={...},
    execute=lambda args, ctx: _slow_job(args),
)

agent = SEAgent(AgentConfig(
    ...,
    tools=[slow],
    middleware=[BackgroundTaskMiddleware(threshold_ms=2000)],  # "要加后台任务就是加一个中间件"
))
```

挂载 `BackgroundTaskMiddleware` 后：
- Agent 装配期自动发现该中间件实例并接线（未挂载 = 能力关闭，`background` 声明被无视、一律同步执行）
- 自动注入 `task_status(taskId)` / `task_wait(taskId, timeoutSec)` 工具
- 后台任务指南自动追加进 system（工具用法双保险）

执行流程：
1. Runner 启动执行，开启 2000ms 竞速
2. 2000ms 内完成 → 正常返回
3. 超时未完成 → 立刻返回占位 `taskId=bg-xxx`，工具转入后台
4. 模型后续可调用 `task_status(taskId)` / `task_wait(taskId, timeoutSec)` 查询/等待

## 流式工具

工具可以返回 async generator，逐块产生增量：

```python
async def stream_execute(args, ctx):
    async def gen():
        for i in range(10):
            yield f"step {i}\n"           # 文本增量
        yield {"data": {"total": 10}}     # 终值（结构化）
    return gen()


streaming = create_tool(
    name="progress",
    parameters={...},
    execute=stream_execute,
)
```

Runner 会把每个字符串增量通过 `tool_result_delta` 事件转发出来。

## 注册到 Agent

两种方式：

```python
# 1) 配置期
agent = SEAgent(AgentConfig(..., tools=[t1, t2]))

# 2) 运行期
agent.register_tool(t3)
```

## 完整示例：天气查询工具（@tool 装饰器）

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions, tool


@tool
async def get_weather(city: str, unit: str = "celsius") -> str:
    """查询指定城市的实时天气。

    Args:
        city: 城市名，如 "北京"、"上海"
        unit: 温度单位，celsius 或 fahrenheit
    """
    return f"{city} 当前温度 22°C，晴"


# agent = SEAgent(AgentConfig(..., tools=[get_weather]))
```

## 完整示例：天气查询工具（create_tool 手写）

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions, create_tool


async def weather_execute(args, ctx):
    city = args["city"]
    return f"{city} 当前温度 22°C，晴"


weather = create_tool(
    name="get_weather",
    description="查询指定城市的实时天气",
    parameters={
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    },
    execute=weather_execute,
)

# agent = SEAgent(AgentConfig(..., tools=[weather]))
```

下一篇：[03 · SEAgent —— Agent 主入口](./03-agent.md)
