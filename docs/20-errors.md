# 20 · 错误体系

> se-agent 定义了 5 种错误类型，覆盖运行生命周期的所有异常场景。

## 错误继承树

```
Exception
└── SEError                       # 基类
    ├── CancelledError            # 运行被取消
    ├── MaxStepsError             # 超过最大步数
    ├── ProtocolError             # LLM 协议层错误
    └── PauseSignal               # 持久化挂起信号（内部使用）
```

## SEError —— 基类

```python
from se_agent import SEError

try:
    ...
except SEError as e:
    print(e.name)       # 错误类型名
    print(e.message)    # 错误消息
    print(str(e))       # 同 message
```

## CancelledError —— 取消

外部 abort 触发：

```python
from se_agent import CancelledError

run = agent.run("长任务")
run.abort("用户取消")
result = await run

assert result.status == "cancelled"
assert isinstance(result.error, CancelledError)
```

## MaxStepsError —— 步数超限

超过 `max_steps` 仍未产出最终答复：

```python
from se_agent import MaxStepsError

agent = SEAgent(AgentConfig(..., max_steps=5, on_max_steps="fail"))

result = await agent.run("无限循环任务")
if result.status == "max_steps":
    print(result.error)         # MaxStepsError
    print(result.error.max_steps)  # 5
```

避免：调整 `max_steps` 或改用 `on_max_steps="force_answer"`（达上限时强制给答复）。

## ProtocolError —— 协议层错误

LLM 调用过程中发生网络/协议错误：

```python
from se_agent import ProtocolError

try:
    result = await agent.run("...")
except ProtocolError as e:
    print(e.status)   # HTTP 状态码（如 401 / 500）
    print(e.body)     # 响应体（截断到 500 字符）
```

常见场景：
- `缺少 baseURL`：未配置模型端点
- `服务返回 401`：API key 错
- `服务返回 429`：限流
- `请求超时`：超过 timeout_ms

## PauseSignal —— 内部挂起信号

`ctx.suspend(payload, {"persist": True})` 时抛出，由 ToolExecutor 捕获转为挂起批次。**业务代码不应主动捕获**。

```python
from se_agent import PauseSignal

# 内部使用，业务代码不会直接看到
```

## is_abort_like —— 工具函数

判断异常是否为取消/超时类：

```python
from se_agent import is_abort_like

try:
    ...
except Exception as e:
    if is_abort_like(e):
        # 用户取消或超时
        ...
```

## 错误处理最佳实践

### 1. 按 result.status 分支（推荐）

```python
result = await run

if result.status == "completed":
    print(result.output)
elif result.status == "cancelled":
    print(f"已取消: {result.error}")
elif result.status == "max_steps":
    print(f"步数超限，可继续追问")
elif result.status == "paused":
    print(f"已挂起，等待外部输入")
elif result.status == "failed":
    print(f"失败: {result.error}")
```

### 2. 兜底捕获

```python
try:
    result = await run
except SEError as e:
    # se-agent 业务错误
    ...
except Exception as e:
    # 其他未知异常
    ...
```

### 3. 中间件捕获

在中间件里捕获并加工错误：

```python
class ErrorReporter:
    async def on_run(self, scope, next):
        try:
            await next()
        except Exception as e:
            report_to_sentry(e, scope.run)
            raise  # 继续抛出
```

## 错误码速查

| 错误 | 触发 | 应对 |
|---|---|---|
| `CancelledError` | 用户 abort | 正常流程 |
| `MaxStepsError` | 步数达上限 | 提高 max_steps 或优化 prompt |
| `ProtocolError(401)` | API key 错 | 检查 SE_API_KEY |
| `ProtocolError(429)` | 限流 | 重试中间件 + 指数退避 |
| `ProtocolError(超时)` | 网络慢 | 提高 timeout_ms |
| `PauseSignal` | 工具 suspend persist | 框架内部消化，业务层无需处理 |

## 调试技巧

启用 debug 日志：

```python
import os
os.environ["AGENT_LOG_LEVEL"] = "debug"

from se_agent import ConsoleLogger
logger = ConsoleLogger()   # 自动读环境变量
```

或用 TraceRecorder 收集完整轨迹：

```python
from se_agent import EventBusImpl, TraceRecorder

bus = EventBusImpl()
recorder = TraceRecorder()
recorder.attach(bus)

agent = SEAgent(AgentConfig(..., event_bus=bus))

result = await agent.run("...")
if result.status == "failed":
    recorder.dump("/tmp/failed-trace.json")
    # 用 dump 出来的事件序列回放整个失败过程
```

下一篇：[21 · FAQ 与最佳实践](./21-faq.md)
