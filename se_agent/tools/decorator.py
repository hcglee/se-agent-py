"""@tool 装饰器：从函数签名 + 类型注解 + docstring 自动派生 JSON Schema。

无需手写 schema，把普通 Python 函数一键变成 se-agent 工具。
"""
from __future__ import annotations

import inspect
import re
import typing
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Literal,
    Optional,
    Tuple,
    Type,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from pydantic import BaseModel

from .create_tool import create_tool


# ---------- 类型注解 → JSON Schema ----------


def _type_to_schema(tp: Any) -> Dict[str, Any]:
    """把 Python 类型注解转成 JSON Schema。"""
    if tp is inspect.Parameter.empty or tp is Any or tp is None:
        return {}

    # Optional[X] / Union[X, None]
    origin = get_origin(tp)
    if origin is Union:
        args = [a for a in get_args(tp) if a is not type(None)]
        if len(args) == 1:
            return _type_to_schema(args[0])
        return {"anyOf": [_type_to_schema(a) for a in args]}

    # Literal
    if origin is Literal:
        return {"enum": list(get_args(tp))}

    # list[X]
    if origin in (list, List):
        item_t = get_args(tp)[0] if get_args(tp) else Any
        return {"type": "array", "items": _type_to_schema(item_t)}

    # tuple[X, Y]
    if origin in (tuple, Tuple):
        return {"type": "array"}

    # dict[K, V]
    if origin in (dict, Dict):
        return {"type": "object"}

    # 基础类型
    if tp is str:
        return {"type": "string"}
    if tp is int:
        return {"type": "integer"}
    if tp is float:
        return {"type": "number"}
    if tp is bool:
        return {"type": "boolean"}

    # Pydantic BaseModel
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return tp.model_json_schema()

    return {}


# ---------- docstring 解析 ----------


def _parse_docstring(doc: Optional[str]) -> Tuple[str, Dict[str, str]]:
    """从 docstring 提取描述 + 参数说明。

    支持 Google 风格：
        描述第一行。

        Args:
            a: 第一个数
            b: 第二个数

    返回 (description, {arg_name: arg_desc})
    """
    if not doc:
        return "", {}
    lines = doc.strip().split("\n")
    description_lines: List[str] = []
    arg_docs: Dict[str, str] = {}
    in_args = False
    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            if in_args:
                continue
            if description_lines:
                description_lines.append("")
            continue
        # 进入 Args 段
        if re.match(r"^(Args?|Arguments?|Parameters?|参数)\s*:?\s*$", stripped, re.IGNORECASE):
            in_args = True
            continue
        if in_args:
            # 缩进的子行：续上一条描述
            if raw.startswith(" ") and not re.match(r"^\s*\w+\s*[:(]", line):
                if arg_docs:
                    last = next(reversed(arg_docs))
                    arg_docs[last] = (arg_docs[last] + " " + stripped).strip()
                continue
            # `name: 描述` 或 `name (type): 描述`
            m = re.match(r"^\s*(\w+)\s*(?:\([^)]*\))?\s*:\s*(.+)$", line)
            if m:
                arg_docs[m.group(1)] = m.group(2).strip()
            continue
        description_lines.append(stripped)
    description = "\n".join(description_lines).strip()
    return description, arg_docs


# ---------- 主入口 ----------


def _build_from_signature(fn: Callable[..., Any]) -> Tuple[Dict[str, Any], Optional[Type[BaseModel]]]:
    """从函数签名派生 parameters schema。

    返回 (schema_dict, single_pydantic_model_or_None)。
    若函数只有一个参数且是 Pydantic BaseModel，返回该 model，外层 schema 用 model 的 schema。
    """
    sig = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}

    params = [p for p in sig.parameters.values() if p.name not in ("self", "ctx", "context")]

    # 单参数 + BaseModel：用 model schema 直接作为工具 schema
    if len(params) == 1:
        p = params[0]
        tp = hints.get(p.name, p.annotation)
        if isinstance(tp, type) and issubclass(tp, BaseModel):
            return tp.model_json_schema(), tp

    # 普通参数：合成 object schema
    properties: Dict[str, Any] = {}
    required: List[str] = []
    _, arg_docs = _parse_docstring(fn.__doc__)

    for p in params:
        tp = hints.get(p.name, p.annotation)
        schema = _type_to_schema(tp)
        if p.name in arg_docs:
            schema["description"] = arg_docs[p.name]
        properties[p.name] = schema
        if p.default is inspect.Parameter.empty:
            required.append(p.name)

    schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema, None


def tool(
    fn: Optional[Callable[..., Any]] = None,
    *,
    name: Optional[str] = None,
    description: Optional[str] = None,
    parallel: Optional[bool] = None,
    permission: Optional[Any] = None,
    background: Optional[bool] = None,
    terminates: Optional[bool] = None,
    schema: Optional[Dict[str, Any]] = None,
) -> Any:
    """@tool 装饰器：把 Python 函数变成 se-agent 工具。

    用法：

        @tool
        async def add(a: float, b: float) -> str:
            '''计算两个数的和。'''
            return str(a + b)

        # 或带参数
        @tool(name="add", description="加法", parallel=False)
        async def add(a: float, b: float) -> str: ...

    方法标注风格（配合 collect_tools，对齐 TS @tool/collectTools）：

        class Calc:
            @tool({"name": "add", "description": "加法"})   # schema 缺省 = 从方法签名派生
            async def add(self, args: dict, ctx=None) -> str:
                return str(args["a"] + args["b"])

        tools = collect_tools(Calc())
    """

    # 方法标注模式：@tool({...}) 把标注元数据挂在方法上，由 collect_tools 收集
    if isinstance(fn, dict):
        options = dict(fn)

        def _mark(method: Callable[..., Any]) -> Callable[..., Any]:
            method.__tool_method_meta__ = options  # type: ignore[attr-defined]
            return method

        return _mark

    def _decorate(func: Callable[..., Any]) -> Any:
        if not inspect.iscoroutinefunction(func):
            raise TypeError(f"@tool 装饰的函数必须是 async def: {func.__name__}")

        desc, _ = _parse_docstring(func.__doc__)
        final_description = description or desc or func.__name__
        final_name = name or func.__name__

        if schema is not None:
            parameters = schema
            single_model = None
        else:
            parameters, single_model = _build_from_signature(func)

        # 包装 execute：把 dict args 转回函数调用
        async def execute(args: Dict[str, Any], ctx: Any = None) -> Any:
            if single_model is not None:
                # 单参数 + BaseModel：构造 model 实例传入
                model_instance = single_model(**(args or {}))
                # 检查原函数是否需要 ctx
                sig = inspect.signature(func)
                if "ctx" in sig.parameters or "context" in sig.parameters:
                    return await func(model_instance, ctx=ctx)
                return await func(model_instance)
            # 普通参数：作为 kwargs 传入
            kwargs = dict(args or {})
            sig = inspect.signature(func)
            if "ctx" in sig.parameters:
                kwargs["ctx"] = ctx
            elif "context" in sig.parameters:
                kwargs["context"] = ctx
            return await func(**kwargs)

        return create_tool(
            name=final_name,
            description=final_description,
            parameters=parameters,
            execute=execute,
            parallel=parallel,
            permission=permission,
            background=background,
            terminates=terminates,
        )

    if fn is not None:
        # @tool 无参形式
        return _decorate(fn)
    # @tool(...) 带参形式
    return _decorate


# ---------- collect_tools：收集实例上所有 @tool({...}) 标注的方法为工具数组 ----------


def collect_tools(instance: Any) -> List[Any]:
    """收集实例类上所有 @tool({...}) 标注的方法为工具数组（只扫自有类 __dict__，
    不含继承链）。schema 缺省 = 从方法签名派生（单一事实源与函数式 @tool 一致）；
    方法第一个参数收 args dict，第二个参数可选收 ctx；可返回 str（自动包成
    {"content": ...}）或完整 dict。"""
    out: List[Any] = []
    cls = type(instance)
    for attr in list(vars(cls).values()):
        if not callable(attr) or isinstance(attr, (property, classmethod, staticmethod)):
            continue
        meta = getattr(attr, "__tool_method_meta__", None)
        if not meta:
            continue
        fn = attr

        async def _execute(args: Dict[str, Any], ctx: Any = None, _fn: Callable[..., Any] = fn) -> Any:
            sig = inspect.signature(_fn)
            kwargs: Dict[str, Any] = {"args": args}
            if "ctx" in sig.parameters:
                kwargs["ctx"] = ctx
            elif "context" in sig.parameters:
                kwargs["context"] = ctx
            r = await _fn(instance, **kwargs)
            # 方法可偷懒返回 str（自动包成 ToolOutput）
            if isinstance(r, str):
                return {"content": r}
            return r

        method_schema = meta.get("schema")
        if method_schema is None:
            method_schema, _ = _build_from_signature(fn)
        out.append(
            create_tool(
                name=meta.get("name") or fn.__name__,
                description=meta.get("description") or fn.__name__,
                parameters=method_schema,
                execute=_execute,
                parallel=meta.get("parallel"),
                permission=meta.get("permission"),
                background=meta.get("background"),
                terminates=meta.get("terminates"),
            )
        )
    return out
