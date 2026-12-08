"""StructuredOutputMiddleware（对齐 TS src/middleware/structured-output-middleware.ts）：
RunOptions.schema 只是本中间件的 run 级糖（Runner 组装 StructuredOutputMiddleware(schema)，
显式用法直接挂进 middleware）。方案不变（AgentScope 式虚拟工具 + tool_choice 强制，
不依赖各家 JSON mode），实现归位：
- 工具注入：tools 声明虚拟工具（terminates: true——命中即终止 run 的泛化协议）
- 请求注入：每次 LLM 调用附加虚拟工具 schema 并以 tool_choice 强制调用
- 解析捕获：on_llm_call 后段从响应提取虚拟工具参数（含 max_steps force_answer 分支）
- 结果回填：on_run 后段把解析结果 patch 进 result.structured_output
命中终止由 Runner 的 terminates 协议处理：不执行工具、不回填 tool 消息、循环即止。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from ..core.errors import SEError


STRUCTURED_TOOL = "generate_structured_response"


def _parse_structured(raw: str, schema: Dict[str, Any]) -> Any:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError as e:
        raise SEError(
            f"结构化输出不是合法 JSON：{e}，原始参数：{raw[:500]}"
        ) from e
    if schema.get("type") == "object" and (not isinstance(value, dict) or isinstance(value, list)):
        raise SEError(f"结构化输出期望 object，实际：{json.dumps(value)[:200]}")
    return value


class StructuredOutputMiddleware:
    name = "structured-output"

    def __init__(self, schema: Dict[str, Any]) -> None:
        self.virtual_tool: Dict[str, Any] = {
            "name": STRUCTURED_TOOL,
            "description": "生成严格符合给定 JSON Schema 的结构化响应",
            "parameters": schema,
        }

        async def _execute(args: dict, ctx: Any = None) -> str:
            # 参数即结果：Runner 终止协议下不会真正回填，兜底返回参数 JSON
            return json.dumps(args or {})

        class _ToolObj:
            pass

        tool = _ToolObj()
        tool.name = STRUCTURED_TOOL
        tool.description = self.virtual_tool["description"]
        tool.parameters = schema
        tool.terminates = True
        tool.parallel = True
        tool.execute = _execute

        self.tools = [tool]
        self._parsed: Optional[Any] = None

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        request = scope.request
        tools = list(request.tools or [])
        # request.tools 接收 dict schema（ToolSchema），不是 Tool 对象
        tools.append(dict(self.virtual_tool))
        request.tools = tools
        request.tool_choice = {"type": "function", "function": {"name": STRUCTURED_TOOL}}
        await next()
        response = getattr(scope, "response", None)
        if response is None:
            return
        call = None
        tcs = getattr(response.message, "tool_calls", None)
        if tcs:
            for tc in tcs:
                if (isinstance(tc, dict) and tc.get("name") == STRUCTURED_TOOL) or (
                    getattr(tc, "name", None) == STRUCTURED_TOOL
                ):
                    call = tc
                    break
        if call is None:
            raise SEError(
                "模型未返回结构化输出（未调用 generate_structured_response）："
                "服务商可能不支持 tool_choice 强制指定函数"
            )
        args_str = (
            call.get("arguments", "{}")
            if isinstance(call, dict)
            else getattr(call, "arguments", "{}")
        )
        self._parsed = _parse_structured(args_str, self.virtual_tool["parameters"])

    async def on_run(self, scope: Any, next: Any) -> None:
        await next()
        if self._parsed is not None and scope.result is not None:
            if isinstance(scope.result, dict):
                scope.result = dict(scope.result)
                scope.result["structured_output"] = self._parsed
            else:
                scope.result.structured_output = self._parsed
