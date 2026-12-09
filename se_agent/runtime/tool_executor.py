"""ToolExecutor：批量执行工具调用（对齐 TS src/runtime/tool-executor.ts）。"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Callable, Dict, List, Optional

from ..core.errors import CancelledError, PauseSignal, SEError
from ..core.types.llm import ToolCall


def _normalize_calls(calls: List[Any]) -> List[Any]:
    """dict 形式的调用（raw_call 产出）统一规范化为 ToolCall：后续全程属性访问，
    permission / modify / 事件发射拿到统一类型（ToolCall.args 已解析参数）。"""
    out = []
    for c in calls:
        if isinstance(c, ToolCall):
            out.append(c)
        elif isinstance(c, dict):
            out.append(ToolCall.model_validate(c))
        else:
            out.append(c)
    return out


class ExecutionOutcome:
    """单次批量执行产物。"""

    def __init__(self, results: List[Any], pending_calls: Optional[List[Any]] = None) -> None:
        self.results = results
        self.pending_calls = pending_calls


class ToolExecutor:
    def __init__(
        self,
        registry: Any,
        emit: Callable[[dict], None],
        opts: Dict[str, Any],
    ) -> None:
        self._registry = registry
        self._emit = emit
        self._opts = opts

    # ---------- 批量执行 ----------

    async def execute(
        self,
        calls: List[Any],
        ctx: Any,
        state: Any,
    ) -> ExecutionOutcome:
        calls = _normalize_calls(calls)
        if self._opts.get("parallel") and len(calls) > 1:
            return await self._execute_parallel(calls, ctx, state)
        return await self._execute_serial(calls, ctx, state)

    # ---------- 串行 ----------

    async def _execute_serial(self, calls: List[Any], ctx: Any, state: Any) -> ExecutionOutcome:
        results: List[Any] = []
        for i, call in enumerate(calls):
            if _signal_aborted(ctx):
                raise CancelledError()
            try:
                result = await self._execute_one(call, ctx, state.step)
            except PauseSignal:
                for r in results:
                    self._push_message(state, calls[results.index(r)], r)
                return ExecutionOutcome(results, pending_calls=calls[i:])
            except Exception:
                raise
            self._push_message(state, call, result)
            results.append(result)
        return ExecutionOutcome(results)

    # ---------- 并行（分段） ----------

    async def _execute_parallel(self, calls: List[Any], ctx: Any, state: Any) -> ExecutionOutcome:
        results: List[Any] = [None] * len(calls)
        i = 0

        async def _flush_done() -> None:
            for j, r in enumerate(results):
                if r is not None:
                    self._push_message(state, calls[j], r)

        while i < len(calls):
            if _signal_aborted(ctx):
                raise CancelledError()
            call = calls[i]
            parallel_flag = self._registry.get(getattr(call, "name", None) or call.get("name"))
            if parallel_flag is not None and not getattr(parallel_flag, "parallel", True):
                try:
                    results[i] = await self._execute_one(call, ctx, state.step)
                except PauseSignal:
                    await _flush_done()
                    non_null = [r for r in results if r is not None]
                    return ExecutionOutcome(non_null, pending_calls=calls[i:])
                except Exception:
                    raise
                i += 1
                continue
            # 收集连续可并行段
            end = i
            while end < len(calls):
                c = self._registry.get(getattr(calls[end], "name", None) or calls[end].get("name"))
                if c is not None and getattr(c, "parallel", True) is False:
                    break
                end += 1
            seg = calls[i:end]

            async def _run_one(k: int, call_obj: Any) -> Any:
                try:
                    return ("result", await self._execute_one(call_obj, ctx, state.step))
                except PauseSignal:
                    return ("paused", call_obj)
                except Exception as e:
                    return ("error", e)

            outcomes = await asyncio.gather(*[_run_one(k, c) for k, c in enumerate(seg)])
            pending: List[Any] = []
            has_error = None
            for k, outcome in enumerate(outcomes):
                if outcome[0] == "result":
                    results[i + k] = outcome[1]
                elif outcome[0] == "paused":
                    pending.append(outcome[1])
                else:
                    has_error = outcome[1]
            if pending:
                await _flush_done()
                non_null = [r for r in results if r is not None]
                return ExecutionOutcome(non_null, pending_calls=pending + calls[end:])
            if has_error:
                raise has_error
            i = end
        await _flush_done()
        return ExecutionOutcome([r for r in results if r is not None])

    # ---------- 单次执行 ----------

    async def _execute_one(self, call: Any, ctx: Any, step: int) -> Any:
        name = getattr(call, "name", None) or (call.get("name") if isinstance(call, dict) else None)
        call_id = getattr(call, "id", None) or (call.get("id") if isinstance(call, dict) else "")
        tool = self._registry.get(name)

        # 统一 ToolContext 形态：permission 与 execute 收到的 ctx 结构一致（.run / .signal / .suspend）
        tool_ctx = _make_tool_ctx(ctx, call)
        denied = await self._check_permission(call, tool, tool_ctx)
        if denied is not None:
            self._emit({"type": "tool_call_started", "step": step, "call": call})
            self._emit({"type": "tool_call_completed", "step": step, "result": denied})
            return denied

        self._emit({"type": "tool_call_started", "step": step, "call": call})

        # 后台竞速分流
        if tool and getattr(tool, "background", None) and self._opts.get("backgroundEnabled"):
            return await self._race_background(tool, call, tool_ctx, step)

        try:
            if tool is None:
                return {
                    "callId": call_id,
                    "name": name,
                    "content": f"错误：未知工具 {name}",
                    "state": "error",
                }
            content, data = await self._exec_body(tool, call, ctx, ctx.signal, step)
            result = {
                "callId": call_id,
                "name": name,
                "content": content,
                "state": "success",
                "data": data,
            }
        except PauseSignal:
            raise
        except Exception as e:  # noqa: BLE001
            result = {
                "callId": call_id,
                "name": name,
                "content": f"工具执行出错: {e}",
                "state": "error",
            }

        self._emit({"type": "tool_call_completed", "step": step, "result": result})
        return result

    # ---------- 工具执行体 ----------

    async def _exec_body(self, tool: Any, call: Any, ctx: Any, signal: Any, step: int):
        args_str = getattr(call, "arguments", None) or ""
        try:
            parsed = json.loads(args_str or "{}")
        except json.JSONDecodeError as e:
            raise SEError(
                f"工具 {call.name} 参数不是合法 JSON: {e}，原始参数: {args_str}"
            ) from e
        tool_ctx = _make_tool_ctx(ctx, call)
        output = await tool.execute(parsed, tool_ctx)

        # 流式工具：AsyncGenerator 逐块消费
        if hasattr(output, "__aiter__") and not isinstance(output, (str, bytes)):
            content = ""
            data = None
            async for chunk in output:
                if _signal_aborted(signal):
                    raise CancelledError()
                if isinstance(chunk, str):
                    delta = chunk
                    data_cand = None
                elif isinstance(chunk, dict):
                    delta = chunk.get("delta") or ""
                    data_cand = chunk.get("data")
                else:
                    delta = ""
                    data_cand = None
                if delta:
                    content += delta
                    self._emit({"type": "tool_result_delta", "step": step, "callId": tool_ctx.call_id, "name": call.name, "delta": delta})
                if data_cand is not None:
                    data = data_cand
            return content, data

        if isinstance(output, str):
            return output, None
        if isinstance(output, dict):
            return output.get("content", str(output)), output.get("data")
        return str(output), None

    # ---------- 后台竞速 ----------

    async def _race_background(self, tool: Any, call: Any, ctx: Any, step: int) -> Any:
        handle = self._opts["background"].begin(
            name=call.name,
            call_id=call.id,
            step=step,
            ctx=ctx,
            emit=self._emit,
        )
        exec_task = asyncio.create_task(self._exec_body(tool, call, ctx, handle.signal, step))
        threshold = self._opts.get("backgroundThresholdMs", 2000) / 1000

        try:
            done, pending = await asyncio.wait([exec_task], timeout=threshold)
        except Exception:
            handle.dispose()
            raise

        if done:
            try:
                content, data = await exec_task
            except PauseSignal:
                handle.dispose()
                raise
            except Exception as e:
                handle.dispose()
                result = {
                    "callId": call.id,
                    "name": call.name,
                    "content": f"工具执行出错: {e}",
                    "state": "error",
                }
                self._emit({"type": "tool_call_completed", "step": step, "result": result})
                return result
            handle.dispose()
            result = {"callId": call.id, "name": call.name, "content": content, "state": "success", "data": data}
            self._emit({"type": "tool_call_completed", "step": step, "result": result})
            return result

        # 慢 → 后台化
        handle.attach(exec_task)
        placeholder = {
            "callId": call.id,
            "name": call.name,
            "content": f"工具执行较慢，已转入后台（taskId: {handle.id}）。可用 task_status 查询状态、task_wait 等待完成并获取结果。",
            "state": "success",
        }
        self._emit({"type": "tool_call_completed", "step": step, "result": placeholder, "background": True})
        return placeholder

    # ---------- 权限 ----------

    async def _check_permission(self, call: Any, tool: Any, ctx: Any) -> Optional[Any]:
        if tool is None:
            return None
        perm = getattr(tool, "permission", None)
        if not perm:
            return None
        if perm == "deny":
            return {
                "callId": call.id,
                "name": call.name,
                "content": f"用户拒绝执行该工具：工具 {call.name} 已被禁用",
                "state": "denied",
            }
        decision = await perm(ctx, call)
        if not decision:
            return None
        if isinstance(decision, dict):
            action = decision.get("action")
            if action == "approve":
                return None
            if action == "modify":
                new_args = decision.get("args")
                if isinstance(new_args, dict):
                    call.arguments = json.dumps(new_args, ensure_ascii=False)
                return None
            if action == "deny":
                return {
                    "callId": call.id,
                    "name": call.name,
                    "content": f"用户拒绝执行该工具{': ' + decision.get('reason', '') if decision.get('reason') else ''}",
                    "state": "denied",
                }
        return None

    # ---------- 辅助 ----------

    def _push_message(self, state: Any, call: Any, result: Any) -> None:
        call_id = getattr(call, "id", None) or (call.get("id") if isinstance(call, dict) else "")
        name = getattr(call, "name", None) or (call.get("name") if isinstance(call, dict) else "")
        content = result.get("content") if isinstance(result, dict) else getattr(result, "content", "")
        state.messages.append(
            {
                "role": "tool",
                "content": content,
                "tool_call_id": call_id,
                "name": name,
            }
        )


def _signal_aborted(signal: Any) -> bool:
    if signal is None:
        return False
    try:
        return bool(getattr(signal, "cancelled", False) or getattr(signal, "is_set", lambda: False)())
    except Exception:
        return False


def _make_tool_ctx(run_ctx: Any, call: Any) -> Any:
    # 已是 ToolContext 形态（测试直调/上层已包装）则透传，避免双层嵌套
    if run_ctx is not None and hasattr(run_ctx, "run"):
        return run_ctx
    call_id = getattr(call, "id", None) or (call.get("id") if isinstance(call, dict) else "")

    async def _suspend(payload: Any = None, opts: Any = None, **kwargs: Any) -> Any:
        merged: Dict[str, Any] = {"id": call_id, "payload": payload}
        if isinstance(opts, dict):
            merged.update(opts)
        elif opts:
            merged["persist"] = bool(opts)
        merged.update(kwargs)  # 兼容 suspend(payload, persist=True) 关键字风格
        return await run_ctx.suspend(merged)

    class _Ctx:
        pass

    c = _Ctx()
    c.run = run_ctx
    c.call_id = call_id
    c.signal = run_ctx.signal
    c.suspend = _suspend
    return c
