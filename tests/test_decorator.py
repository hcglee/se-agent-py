"""@tool 装饰器测试。"""
from __future__ import annotations

import asyncio
from typing import List, Literal, Optional

import pytest
from pydantic import BaseModel, Field

from se_agent import tool, SEAgent, AgentConfig, RunOptions
from se_agent.tools.registry import ToolRegistryImpl


# ---------- 基础类型 ----------

def test_basic_types_schema():
    @tool
    async def add(a: float, b: float) -> str:
        """计算两个数的和。"""
        return str(a + b)

    assert add.name == "add"
    assert add.description == "计算两个数的和。"
    schema = add.parameters
    assert schema["type"] == "object"
    assert schema["properties"]["a"] == {"type": "number"}
    assert schema["properties"]["b"] == {"type": "number"}
    assert schema["required"] == ["a", "b"]


def test_int_str_bool():
    @tool
    async def f(count: int, name: str, active: bool) -> str:
        return "ok"

    props = f.parameters["properties"]
    assert props["count"]["type"] == "integer"
    assert props["name"]["type"] == "string"
    assert props["active"]["type"] == "boolean"
    assert set(f.parameters["required"]) == {"count", "name", "active"}


def test_optional_default_not_required():
    @tool
    async def greet(name: str, title: str = "先生") -> str:
        return f"{title} {name}"

    schema = greet.parameters
    assert schema["required"] == ["name"]
    assert "title" in schema["properties"]


def test_optional_type_annotation():
    @tool
    async def f(query: str, limit: Optional[int] = None) -> str:
        return "ok"

    schema = f.parameters
    # Optional[int] → integer
    assert schema["properties"]["limit"] == {"type": "integer"}
    assert schema["required"] == ["query"]


def test_list_and_literal():
    @tool
    async def f(tags: List[str], mode: Literal["a", "b"]) -> str:
        return "ok"

    props = f.parameters["properties"]
    assert props["tags"]["type"] == "array"
    assert props["tags"]["items"] == {"type": "string"}
    assert props["mode"]["enum"] == ["a", "b"]


# ---------- docstring 解析 ----------

def test_docstring_arg_descriptions():
    @tool
    async def search(query: str, limit: int = 5) -> str:
        """搜索互联网。

        Args:
            query: 搜索关键词
            limit: 返回结果数量上限
        """
        return "ok"

    assert search.description == "搜索互联网。"
    props = search.parameters["properties"]
    assert props["query"]["description"] == "搜索关键词"
    assert props["limit"]["description"] == "返回结果数量上限"
    assert search.parameters["required"] == ["query"]


# ---------- Pydantic BaseModel 参数 ----------

class AddInput(BaseModel):
    a: float = Field(description="第一个加数")
    b: float = Field(description="第二个加数")


def test_pydantic_model_param():
    @tool
    async def add(args: AddInput) -> str:
        """计算两数之和。"""
        return str(args.a + args.b)

    schema = add.parameters
    # 单 BaseModel 参数：直接用 model schema
    assert schema.get("type") == "object"
    assert "a" in schema["properties"]
    assert "b" in schema["properties"]
    assert schema["properties"]["a"].get("description") == "第一个加数"


@pytest.mark.asyncio
async def test_pydantic_model_execute():
    @tool
    async def add(args: AddInput) -> str:
        """加法"""
        return str(args.a + args.b)

    result = await add.execute({"a": 1.5, "b": 2.5})
    assert result == "4.0"


# ---------- 装饰器参数覆盖 ----------

def test_decorator_overrides():
    @tool(name="custom_add", description="自定义加法", parallel=False)
    async def add(a: float, b: float) -> str:
        return str(a + b)

    assert add.name == "custom_add"
    assert add.description == "自定义加法"
    assert add.parallel is False


def test_decorator_permission():
    @tool(permission="deny")
    async def danger(x: int) -> str:
        return "never"

    assert danger.permission == "deny"


# ---------- execute 调用 ----------

@pytest.mark.asyncio
async def test_execute_passes_kwargs():
    @tool
    async def add(a: float, b: float) -> str:
        return str(a + b)

    result = await add.execute({"a": 1.0, "b": 2.0})
    assert result == "3.0"


@pytest.mark.asyncio
async def test_execute_with_ctx_injection():
    captured = {}

    @tool
    async def my_tool(x: int, ctx=None) -> str:
        captured["ctx"] = ctx
        captured["x"] = x
        return "ok"

    fake_ctx = type("Ctx", (), {"call_id": "c1"})()
    result = await my_tool.execute({"x": 42}, fake_ctx)
    assert result == "ok"
    assert captured["x"] == 42
    assert captured["ctx"] is fake_ctx


@pytest.mark.asyncio
async def test_execute_with_default_values():
    @tool
    async def greet(name: str, title: str = "先生") -> str:
        return f"{title} {name}"

    r1 = await greet.execute({"name": "张三"})
    assert r1 == "先生 张三"
    r2 = await greet.execute({"name": "张三", "title": "女士"})
    assert r2 == "女士 张三"


# ---------- 注册 + 端到端 ----------

def test_register_to_agent():
    @tool
    async def add(a: float, b: float) -> str:
        return str(a + b)

    reg = ToolRegistryImpl()
    reg.register(add)
    assert reg.has("add")
    assert reg.schemas()[0]["name"] == "add"


@pytest.mark.asyncio
async def test_non_async_raises():
    with pytest.raises(TypeError):
        @tool
        def bad(a: int) -> str:
            return "not async"


# ---------- 与手写 schema 等价性 ----------

@pytest.mark.asyncio
async def test_equivalence_with_manual_create_tool():
    """@tool 与 create_tool 手写 schema 应产出等价 schema。"""
    from se_agent import create_tool

    @tool
    async def add(a: float, b: float) -> str:
        """计算两个数的和。"""
        return str(a + b)

    async def add_execute(args, ctx):
        return str(args["a"] + args["b"])

    manual = create_tool(
        name="add",
        description="计算两个数的和",
        parameters={
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
        execute=add_execute,
    )

    # 字段对齐
    assert add.name == manual.name
    assert add.parameters["type"] == manual.parameters["type"]
    assert set(add.parameters["properties"].keys()) == set(manual.parameters["properties"].keys())
    assert set(add.parameters["required"]) == set(manual.parameters["required"])

    # 执行结果一致
    r1 = await add.execute({"a": 1.0, "b": 2.0})
    r2 = await manual.execute({"a": 1.0, "b": 2.0}, None)
    assert r1 == r2 == "3.0"
