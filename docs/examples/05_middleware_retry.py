"""05 · 真实模型上的日志与重试中间件。

正常情况下展示请求/响应日志；发生可重试的临时 API 错误时按指数退避重试。
不注入模拟异常或模拟响应。
"""
import asyncio

from se_agent import AgentConfig, ProtocolError, SEAgent, TextDeltaEvent, create_siliconflow_model


class RetryMiddleware:
    name = "retry"

    def __init__(self, max_retries=3):
        self.max_retries = max_retries

    async def on_llm_call(self, scope, next):
        last_error = None
        for attempt in range(self.max_retries):
            try:
                await next()
                return
            except ProtocolError as error:
                last_error = error
                # 鉴权和参数错误不应通过重试解决；429 与服务端错误可重试。
                if error.status and 400 <= error.status < 500 and error.status != 429:
                    raise
                if attempt == self.max_retries - 1:
                    raise
                delay = 0.5 * (2 ** attempt)
                print(f"  [Retry] 第 {attempt + 1} 次失败，{delay}s 后重试: {error}")
                await asyncio.sleep(delay)
        raise last_error


class LoggingMiddleware:
    name = "logging"

    async def on_llm_call(self, scope, next):
        print(f"  [Log] → LLM 调用，消息数={len(scope.request.messages)}")
        await next()
        if scope.response:
            content = scope.response.message.content
            preview = content[:80] if isinstance(content, str) else content
            print(f"  [Log] ← LLM 响应: {preview}")

    async def on_acting(self, scope, next):
        print(f"  [Log] → 工具执行: {[c.name for c in scope.calls]}")
        await next()
        if scope.results:
            for result in scope.results:
                print(f"  [Log] ← 工具结果: {result.get('name')} -> {result.get('state')}")


async def main():
    agent = SEAgent(AgentConfig(
        name="middleware-demo",
        system_prompt="你是简洁的中文助手。",
        model=create_siliconflow_model(),
        middleware=[LoggingMiddleware(), RetryMiddleware(max_retries=3)],
    ))

    run = agent.run("用一句话说明什么是中间件。")
    async for ev in run:
        if isinstance(ev, TextDeltaEvent):
            print(ev.delta, end="", flush=True)
    result = await run
    print(f"\n最终: {result.output}")
    if result.status != "completed":
        raise RuntimeError(f"运行失败: {result.error}")


if __name__ == "__main__":
    asyncio.run(main())
