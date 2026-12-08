"""createTool：定义工具的唯一入口（对齐 TS src/tools/zod-tool.ts）。

Python 侧用 pydantic BaseModel 替代 zod schema。
"""
from __future__ import annotations

import json
from typing import Any, AsyncIterator, Callable, Dict, Optional, Union

from pydantic import BaseModel, ConfigDict

from ..core.errors import SEError


class _ToolDef(BaseModel):
    """工具定义。"""

    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)
    name: str
    description: str
    parameters: Dict[str, Any]
    parallel: Optional[bool] = None
    permission: Optional[Any] = None
    background: Optional[bool] = None
    terminates: Optional[bool] = None
    execute: Any  # Callable


def create_tool(
    *,
    name: str,
    description: str,
    parameters: Dict[str, Any],
    execute: Callable[..., Any],
    parallel: Optional[bool] = None,
    permission: Optional[Any] = None,
    background: Optional[bool] = None,
    terminates: Optional[bool] = None,
) -> Any:
    """创建工具对象。

    Python 侧 schema 接受原始 JSON Schema dict（TS 侧用 zod.toJSONSchema 派生）。
    execute 签名：async def execute(args: Dict[str, Any], ctx: ToolContext) -> ToolOutput
    """

    async def _execute(raw_args: Dict[str, Any], ctx: Any = None) -> Any:
        # 参数解析统一用 json 对象（由 ToolExecutor 保证传参是 dict）
        return await execute(raw_args, ctx)

    tool: Dict[str, Any] = {
        "name": name,
        "description": description,
        "parameters": parameters,
        "parallel": parallel if parallel is not None else True,
        "permission": permission,
        "background": background,
        "terminates": terminates,
        "execute": _execute,
    }

    # 让它支持属性访问（模拟 Python 类的鸭子类型）
    class _Tool:
        pass

    t = _Tool()
    for k, v in tool.items():
        setattr(t, k, v)
    return t
