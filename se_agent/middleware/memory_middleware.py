"""MemoryMiddleware（一切皆中间件终态，对齐 TS src/middleware/memory-middleware.ts）：
对话记忆、会话分桶、store 背书、压缩全部内聚于此——Runner 不再感知 memory，框架也没有
独立的记忆组件层。语义取舍（LangGraph summarization 同款）：记忆进"请求层"而非状态层——
state.messages 只含本次 run（持久化/策略视图不受影响），历史由中间件在每次请求注入到
user 消息之前。

- load：run 开始（on_run 前段）取本会话历史（store 背书时以落盘历史为准，跨进程），
  超过压缩阈值先压缩再注入；恢复重放 run（ctx.resumed）state 已含历史，跳过
- 注入：每次 LLM 调用都把历史垫在本次消息之前（state 不含历史，注入须逐步进行）
- append：run 结束（on_run 后段）用 scope.messages（内核填充的本次增量）并入会话桶；
  store 背书时整体落盘；失败只告警不阻断 run（错误不中断循环原则）
- 压缩：MemoryCompressor 端口（内置 Truncate/Summarize 参考实现，应用可整体替换），
  tool_call/tool_result 配对不拆散由压缩器负责；每次压缩发 memory_compacted 事件

并发安全（双层隔离）：历史视图按 run_id 隔离（同一 Agent 实例并发多会话互不串扰）；
会话桶按 session_id 严格隔离。

自定义记忆 = 写一个中间件（教程 09 章配方）：on_run 前段注入历史、on_llm_call 用
inject_after_system 垫进请求、on_run 后段用 scope.messages 落账（失败推 scope.warnings
+ 发 memory_warning）、finally 清理——本类即该配方的内置参考实现。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..core.types.content import text_content_of  # noqa: F401  (re-export 兼容)
from ..core.types.llm import ChatMessage
from ..memory.compressors import SummarizeCompressor, TruncateCompressor
from .inject import inject_after_system

DEFAULT_MAX_MESSAGES = 40
DEFAULT_KEEP_RECENT = 4


class MemoryMiddleware:
    """对话记忆中间件：会话分桶 + store 背书 + 压缩（MemoryCompressor 端口）。"""

    name = "memory"
    tools = None

    def __init__(self, options: Optional[Dict[str, Any]] = None) -> None:
        options = options or {}
        self._store = options.get("store")
        comp = options.get("compression") or {}
        self._max_messages = comp.get("maxMessages", DEFAULT_MAX_MESSAGES)
        self._keep_recent = comp.get("keepRecent", DEFAULT_KEEP_RECENT)
        self._summary_model = comp.get("model")
        self._strategy = comp.get("strategy") or ("summarize" if self._summary_model else "truncate")
        # 压缩器端口：显式配置优先，否则按策略取内置参考实现（none 时不会被调用）
        self._compressor = comp.get("compressor") or (
            SummarizeCompressor(self._summary_model, self._keep_recent)
            if self._strategy == "summarize" and self._summary_model
            else TruncateCompressor(self._keep_recent)
        )
        # 运行中 run 的历史视图（run_id → 该 run 注入的会话历史活引用）；run 收场即清理
        self._histories: Dict[str, List[Any]] = {}
        # 会话分桶：同一实例服务多会话时历史按 sessionId 严格隔离
        self._sessions: Dict[str, List[Any]] = {}

    async def clear(self, session_id: str) -> None:
        """清空指定会话的历史（内存桶 + store 落盘）：退出登录、重置会话等场景使用。"""
        self._sessions.pop(session_id, None)
        if self._store:
            await self._store.delete(session_id)

    def _bucket_of(self, session_id: str) -> List[Any]:
        bucket = self._sessions.get(session_id)
        if bucket is None:
            bucket = []
            self._sessions[session_id] = bucket
        return bucket

    async def _compress(self, ctx: Any, bucket: List[Any]) -> None:
        before = len(bucket)
        outcome = await _maybe_await(self._compressor.compress(bucket, ctx))
        if outcome.get("messages") is bucket:
            return  # 压缩器判定无可压缩（返回原数组）：不发声不落盘
        bucket.clear()
        bucket.extend(outcome.get("messages", []))
        ctx.emit({
            "type": "memory_compacted",
            "before": before,
            "after": len(bucket),
            "removed": before - len(bucket),
            "summarized": bool(outcome.get("summarized", False)),
        })
        if ctx.logger:
            try:
                ctx.logger.info("memory 已压缩", {"before": before, "after": len(bucket)})
            except Exception:  # noqa: BLE001
                pass
        if self._store:
            await self._store.save({"sessionId": ctx.session_id, "messages": list(bucket)})

    async def on_run(self, scope: Any, next: Any) -> None:
        run = scope.run
        if not getattr(run, "resumed", False):
            # load：取本会话历史（store 背书时以落盘历史为准），超限先压缩——
            # histories 存桶的活引用：压缩/append 对同 run 后续 LLM 调用可见
            bucket = self._bucket_of(run.session_id)
            if self._store:
                session = await self._store.load(run.session_id)
                persisted = (session or {}).get("messages", []) or []
                bucket.clear()
                for m in persisted:
                    bucket.append(ChatMessage.model_validate(m) if isinstance(m, dict) else m)
            if self._strategy != "none" and len(bucket) > self._max_messages:
                await self._compress(run, bucket)
            self._histories[run.run_id] = bucket
        else:
            # 恢复重放：state 已含历史，不再注入（仍置空列表，保持 on_llm_call 无 None 分支）
            self._histories[run.run_id] = []
        try:
            await next()
            messages = getattr(scope, "messages", None)
            if messages:
                try:
                    # append：本次 run 增量并入会话桶；store 背书时整体落盘
                    bucket = self._bucket_of(run.session_id)
                    bucket.extend(messages)
                    if self._store:
                        await self._store.save({"sessionId": run.session_id, "messages": list(bucket)})
                except Exception as e:  # noqa: BLE001
                    # 记忆落账失败：run 不失败（错误不中断循环），但必须可观测——
                    # memory_warning 类型化事件 + scope.warnings（随 AgentRunResult.warnings 透出）
                    scope.warnings.append({
                        "kind": "memory",
                        "message": "memory.append 失败（本轮对话未进入历史，下轮可能丢失上下文）",
                        "error": str(e),
                    })
                    run.emit({"type": "memory_warning", "phase": "append", "error": str(e)})
                    if run.logger:
                        try:
                            run.logger.warn("memory.append 失败", {"error": str(e)})
                        except Exception:  # noqa: BLE001
                            pass
        finally:
            self._histories.pop(run.run_id, None)

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        history = self._histories.get(scope.run.run_id)
        if history:
            scope.request = inject_after_system(scope.request, history)
        await next()


async def _maybe_await(v: Any) -> Any:
    import inspect

    if inspect.isawaitable(v):
        return await v
    return v
