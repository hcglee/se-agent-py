# 06 · 审批（HITL — Human In The Loop）

> 危险操作必须经过人类审批。se-agent 提供三层审批机制。

## 三层审批模型

| 层 | 适用场景 | 实现 |
|---|---|---|
| **工具权限函数** | 静态策略（按 user、按参数） | `@tool(permission=...)` |
| **工具内 suspend** | 动态审批（要看上下文） | 工具内 `ctx.suspend()` |
| **Guardrail 中间件** | 全局输入/输出审查 | `GuardrailMiddleware` |

## 方式一：permission 函数（与工具定义在一起）

**权限跟工具走**：`@tool(permission=...)` 把权限绑定在工具定义上，权限函数只服务本工具——
按调用方、按参数做判断，**不需要也不应该用 `call.name` 字符串匹配来区分工具**（那是把
多个工具的权限塞进一个全局函数的反模式）。参数经 `call.args` 已经解析成 dict，**无需
手写 `json.loads`**：

```python
from se_agent import tool


# 场景 1：按调用方判断
async def only_admin(ctx, call):
    """ctx: RunContext；call: ToolCall（call.args 已解析参数）"""
    if ctx.run.user_id == "admin":
        return {"action": "approve"}
    return {"action": "deny", "reason": "仅管理员可删除用户"}


@tool(permission=only_admin)
async def delete_user(user_id: str) -> str:
    """删除用户。"""
    return f"已删除 {user_id}"


# 场景 2：按参数改写（modify）——直接读写 call.args
async def sanitize_query(ctx, call):
    query = call.args.get("query", "")
    if not query:
        return {"action": "deny", "reason": "缺少 query 参数"}
    if query.startswith("safe:"):
        return None  # None 等同 approve
    return {"action": "modify", "args": {**call.args, "query": "safe:" + query}}


@tool(permission=sanitize_query)
async def search(query: str) -> str:
    """搜索（调用方无需感知参数被改写）。"""
    return query
```

三种 action：

```python
{"action": "approve"}                          # 放行
{"action": "deny", "reason": "原因"}            # 拒绝（reason 进 ToolResult.content）
{"action": "modify", "args": {...}}            # 用新参数放行（整份参数，非增量）
```

工具权限函数返回 `None` 等同 approve。

> 需要跨工具的通用策略（审计、限流等）不要写成 name 匹配的全局权限——用中间件的
> `on_acting` 钩子批量拦截所有调用，工具归属仍由 registry 保证。

## 方式二：工具内 suspend

更动态的方式：工具执行过程中挂起等审批：

```python
from se_agent import ExternalInputRequiredEvent, tool


@tool
async def transfer(to: str, amount: float, ctx=None) -> str:
    """转账。

    Args:
        to: 收款人
        amount: 金额
    """
    decision = await ctx.suspend({"to": to, "amount": amount})
    if decision.get("approved"):
        return _do_transfer(to, amount)
    return "用户拒绝"
```

消费侧：

```python
run = agent.run("转账 100 给 bob")
async for ev in run:
    if isinstance(ev, ExternalInputRequiredEvent):
        # 弹窗/通知/IM 卡片 ...
        approved = await ask_user(ev.payload)
        run.resume(ev.id, {"approved": approved})

result = await run
```

## 方式三：Guardrail 中间件

全局输入/输出审查，对每次 run 的第一个 LLM 调用生效：

```python
from se_agent import GuardrailMiddleware


async def input_guard(text):
    if "自杀" in text or "危险" in text:
        return {"blocked": True, "reason": "违反内容政策"}
    return None  # 通过


async def output_guard(text):
    if "密码" in text:
        return {"blocked": True, "reason": "不得输出敏感信息"}
    return None


guardrail = GuardrailMiddleware({
    "input": input_guard,
    "output": output_guard,
    "refusal": lambda reason: f"抱歉，该请求被拦截：{reason}",
})

agent = SEAgent(AgentConfig(..., middleware=[guardrail]))
```

- 输入护栏拒绝 → 跳过 LLM 调用，直接产出拒绝消息
- 输出护栏拒绝 → 用拒绝消息替换模型响应

## 完整示例：银行转账 Agent

```python
import asyncio
from se_agent import (
    SEAgent, AgentConfig, RunOptions, tool, GuardrailMiddleware,
    ExternalInputRequiredEvent,
)


@tool
async def transfer(to: str, amount: float, ctx=None) -> str:
    """向指定账户转账。

    Args:
        to: 收款人账户
        amount: 转账金额（元）
    """
    decision = await ctx.suspend(
        {"to": to, "amount": amount, "currency": "CNY"},
        {"persist": False},
    )
    if decision.get("approved"):
        return f"已向 {to} 转账 ¥{amount}，回执号 TX-001"
    return "用户拒绝，未执行"


# 加全局输入护栏：单笔超 10 万直接拒绝
async def amount_guard(text):
    import re
    m = re.search(r"转账\s*(\d+)", text)
    if m and int(m.group(1)) > 100000:
        return {"blocked": True, "reason": "单笔限额 10 万"}
    return None


agent = SEAgent(AgentConfig(
    name="bank",
    system_prompt="你是银行助手，处理转账",
    model=model,
    tools=[transfer],
    middleware=[GuardrailMiddleware({"input": amount_guard})],
))


async def main():
    run = agent.run("给 bob 转账 5000")
    async for ev in run:
        if isinstance(ev, ExternalInputRequiredEvent):
            print(f"审批请求: {ev.payload}")
            # 模拟用户点确认
            run.resume(ev.id, {"approved": True})
    result = await run
    print(result.output)


asyncio.run(main())
```

## 审批与持久化挂起

生产环境审批可能需要数小时。`persist=True` 让 run 进入 `paused` 终态而非进程内等待：

```python
decision = await ctx.suspend(
    {"approval": "transfer"},
    {"id": "...", "persist": True},  # run 进入 paused，state.pending 记录
)
```

后续审批通过后：

```python
# 通过 store 找到原 run 的 state + pending
session = await store.load(session_id)
resume_run = agent.run(original_input, RunOptions(
    session_id=session_id,
    # 由业务层负责组装 resume init：state + resumeData
))
```

## 三种审批对比

| 维度 | permission 函数 | 工具内 suspend | Guardrail |
|---|---|---|---|
| 时机 | 工具执行前 | 工具执行中 | LLM 调用前/后 |
| 适用 | 静态权限 | 动态决策 | 内容审查 |
| 输出 | deny/approve/modify | 任意结构化 | 拒绝消息 |
| 可中断 | 否 | 是 | 否 |

下一篇：[07 · Memory](./07-memory.md)
