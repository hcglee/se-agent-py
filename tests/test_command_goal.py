"""CommandMiddleware（命令协议 v2）/ SkillMiddleware / GoalMiddleware 单测（确定性，无模型）。

协议 v2 要点回归：
- 命令与用户 prompt 彻底分离：输入永远原样透传（输入里的 "/xxx" 只是任务文本）
- 命令只走第二参数通道 RunOptions.commands：字符串 = 命令名；结构化 = {"name", "args"}
- 命令 = 独立信息进 loop：on_run patch {"commandMessages"}（消息协议落点，不含 input 改写）
- 路由发现：scope.middlewares + command_routes——SkillMiddleware 管 /skill、GoalMiddleware 管 /goal
"""
import pytest

from se_agent import (
    AgentRunResult,
    ChatMessage,
    CommandMiddleware,
    CommandUsageError,
    GoalMiddleware,
    GOAL_MARK,
    LLMRequest,
    SkillMiddleware,
    append_unique_to_system,
    parse_command,
)
from se_agent.middleware.command_middleware import CMD_MSG_PREFIX


# ---------- 桩 ----------

class _Run:
    def __init__(self, run_id: str = "r1", session_id: str = "s1", depth: int = 0):
        self.run_id = run_id
        self.session_id = session_id
        self.depth = depth
        self.events: list = []

    def emit(self, name, payload=None):
        self.events.append((name, payload))


class _Scope:
    def __init__(self, input, session_id: str = "s1", commands=None, middlewares=()):
        self.input = input
        self.commands = commands
        self.middlewares = list(middlewares)
        self.run = _Run(session_id=session_id)
        self.result = None
        self.request = None


def _next_record(calls: list):
    async def _next(patch=None):
        calls.append(patch)
    return _next


class _Skill:
    def __init__(self, name: str, description: str, instructions: str):
        self.name = name
        self.description = description
        self.instructions = instructions


def _req(system: str = "base"):
    return LLMRequest(messages=[ChatMessage(role="system", content=system), ChatMessage(role="user", content="u")])


# ---------- 命令字符串解析 ----------

def test_parse_command_strings():
    assert parse_command("goal") == {"name": "goal", "args": "", "task": ""}
    assert parse_command("/goal") == {"name": "goal", "args": "", "task": ""}
    assert parse_command("skill calc-verify") == {"name": "skill", "args": "calc-verify", "task": ""}


# ---------- 彻底废除输入混排：输入永远原样透传 ----------

@pytest.mark.asyncio
async def test_slash_in_input_is_plain_task_now():
    """协议 v2 核心回归：输入首行 "/help" 不再是命令，原样进模型。"""
    mw = CommandMiddleware()
    scope = _Scope("/help")
    calls: list = []
    await mw.on_run(scope, _next_record(calls))
    assert calls == [None] and scope.result is None


@pytest.mark.asyncio
async def test_embedded_mix_is_abolished():
    """"/skill xxx\n任务" 混排彻底废除：无 commands 通道时不做任何识别。"""
    skill = SkillMiddleware(skills=[_Skill("code-review", "", "正文")])
    mw = CommandMiddleware()
    scope = _Scope("/skill code-review\n审查代码", middlewares=[mw, skill])
    calls: list = []
    await mw.on_run(scope, _next_record(calls))
    assert calls == [None]
    assert not skill._active  # 未激活


# ---------- 第二参数命令通道 ----------

@pytest.mark.asyncio
async def test_help_only_run_short_circuits():
    mw = CommandMiddleware()
    scope = _Scope("", commands=["help"])
    calls: list = []
    await mw.on_run(scope, _next_record(calls))
    assert calls == [], "纯命令 run（任务为空）必须短路"
    assert isinstance(scope.result, AgentRunResult) and scope.result.steps == 0
    assert "/compact" in scope.result.output
    assert scope.run.events and scope.run.events[0][0] == "command_local"


@pytest.mark.asyncio
async def test_help_lists_discovered_routes():
    skill = SkillMiddleware(skills=[_Skill("a", "", "")])
    mw = CommandMiddleware()
    scope = _Scope("", commands=["help"], middlewares=[mw, skill])
    await mw.on_run(scope, _next_record([]))
    assert "/skill" in scope.result.output and "skills 处理" in scope.result.output


@pytest.mark.asyncio
async def test_skill_structured_command_routes_and_keeps_task_intact():
    skill = SkillMiddleware(skills=[_Skill("code-review", "代码审查", "1. 先看结构\n2. 再看边界")])
    mw = CommandMiddleware()
    scope = _Scope("审查以下代码", commands=[{"name": "skill", "args": "code-review"}], middlewares=[mw, skill])
    calls: list = []
    await mw.on_run(scope, _next_record(calls))
    patch = calls[0]
    assert patch.get("input") is None, "协议 v2：输入不改写（任务与命令分离）"
    assert patch["commandMessages"] == ["[斜杠命令] /skill code-review"]
    req = _req()
    scope.request = req
    await skill.on_llm_call(scope, _next_record([]))
    sys_text = req.messages[0].content
    assert "1. 先看结构" in sys_text and "[技能:code-review]" in sys_text
    await skill.on_llm_call(scope, _next_record([]))  # 幂等
    assert sys_text.count("1. 先看结构") == 1


@pytest.mark.asyncio
async def test_skill_unknown_usage_short_circuits():
    skill = SkillMiddleware(skills=[_Skill("a", "", "")])
    mw = CommandMiddleware()
    scope = _Scope("任务", commands=[{"name": "skill", "args": "nope"}], middlewares=[mw, skill])
    await mw.on_run(scope, _next_record([]))
    assert scope.result is not None and "未找到技能" in scope.result.output and "可用技能：a" in scope.result.output


@pytest.mark.asyncio
async def test_goal_command_no_args_and_independent_message():
    goal = GoalMiddleware()
    mw = CommandMiddleware()
    scope = _Scope("计算 37*73", commands=["goal"], middlewares=[mw, goal])
    calls: list = []
    await mw.on_run(scope, _next_record(calls))
    patch = calls[0]
    assert "input" not in patch  # 不改写任务（协议 v2：命令与任务分离）
    assert patch["commandMessages"] == ["[斜杠命令] /goal"]
    assert "s1" in goal._pending  # GoalMiddleware 接管目标模式


@pytest.mark.asyncio
async def test_goal_command_rejects_args_per_protocol():
    goal = GoalMiddleware()
    mw = CommandMiddleware()
    scope = _Scope("任务", commands=["goal 计算并验证 37*73"], middlewares=[mw, goal])
    await mw.on_run(scope, _next_record([]))
    assert scope.result is not None and "不接收参数" in scope.result.output and "目标来自本次任务文本" in scope.result.output


@pytest.mark.asyncio
async def test_goal_pending_guides_goal_set_then_cleared():
    goal = GoalMiddleware()
    mw = CommandMiddleware()
    scope = _Scope("完成两数之和", commands=["goal"], middlewares=[mw, goal])
    await mw.on_run(scope, _next_record([]))
    req = _req()
    scope.request = req
    await goal.on_llm_call(scope, _next_record([]))
    sys_text = req.messages[0].content
    assert "[目标指令]" in sys_text and "goal_set" in sys_text
    set_tool = next(t for t in goal.tools if t.name == "goal_set")
    await set_tool.execute({"title": "两数之和", "criteria": ["结果正确"]}, scope.run)
    req2 = _req()
    scope.request = req2
    await goal.on_llm_call(scope, _next_record([]))
    assert "[目标指令]" not in req2.messages[0].content
    assert GOAL_MARK in req2.messages[0].content and "两数之和" in req2.messages[0].content


@pytest.mark.asyncio
async def test_unknown_command_short_circuits_with_usage():
    mw = CommandMiddleware()
    scope = _Scope("任务", commands=["nope"])
    await mw.on_run(scope, _next_record([]))
    assert scope.result.output.startswith("未知命令：/nope") and "可用命令" in scope.result.output


@pytest.mark.asyncio
async def test_local_command_with_task_reports_into_message():
    mw = CommandMiddleware()
    scope = _Scope("任务文本", commands=["off"])
    calls: list = []
    await mw.on_run(scope, _next_record(calls))
    patch = calls[0]
    assert patch.get("input") is None
    assert "已执行" in patch["commandMessages"][0] and "/off" in patch["commandMessages"][0]


@pytest.mark.asyncio
async def test_off_clears_all_session_states():
    skill = SkillMiddleware(skills=[_Skill("a", "", "正文")])
    goal = GoalMiddleware()
    mw = CommandMiddleware()
    base = _Scope("", middlewares=[mw, skill, goal])
    await skill._handle_skill_command("a", "", base)
    await goal._handle_goal_command("", "", base)
    assert skill._active["s1"] and "s1" in goal._pending
    off = _Scope("", commands=["off"], middlewares=[mw, skill, goal])
    await mw.on_run(off, _next_record([]))
    assert "s1" not in skill._active and "s1" not in goal._pending
    assert "已退出" in off.result.output


@pytest.mark.asyncio
async def test_compact_without_compactor_is_graceful():
    async def _compactor(session_id: str) -> str:
        return f"压缩完成（{session_id}）"

    mw_none = CommandMiddleware()
    s = _Scope("", commands=["compact"])
    await mw_none.on_run(s, _next_record([]))
    assert "未配置压缩器" in s.result.output

    mw = CommandMiddleware(compactor=_compactor)
    s2 = _Scope("", commands=["compact"])
    await mw.on_run(s2, _next_record([]))
    assert "压缩完成（s1）" in s2.result.output


def test_register_rejects_dup_and_bad_name():
    mw = CommandMiddleware()
    with pytest.raises(ValueError):
        mw.register({"name": "help", "kind": "local", "handler": None})
    with pytest.raises(ValueError):
        mw.register({"name": "Bad Name!", "kind": "local", "handler": None})


def test_append_unique_to_system_skips_duplicate():
    req = _req("base")
    append_unique_to_system(req, "[待办清单] 1. [ ] x", marker="[待办清单]")
    first = req.messages[0].content
    append_unique_to_system(req, "[待办清单] 1. [ ] x", marker="[待办清单]")
    assert req.messages[0].content == first


def test_command_usage_error_exported():
    assert issubclass(CommandUsageError, Exception)


# ---------- goal 判定三层（业界范式）：confirmed 终态 / verifier 机检 / judge 独立评审 ----------

def _goal_tools(mw: GoalMiddleware):
    set_tool = next(t for t in mw.tools if t.name == "goal_set")
    upd = next(t for t in mw.tools if t.name == "goal_update")
    return set_tool, upd


@pytest.mark.asyncio
async def test_confirm_terminal_state_and_lock():
    goal = GoalMiddleware()
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["c1"]}, None)
    gid = goal._goals[-1]["id"]
    await upd.execute({"id": gid, "status": "done"}, None)
    msg = await upd.execute({"id": gid, "confirm": True}, None)
    assert "终态" in msg and goal._goals[0]["status"] == "confirmed"
    locked = await upd.execute({"id": gid, "status": "blocked"}, None)
    assert "不可变更" in locked and goal._goals[0]["status"] == "confirmed"


@pytest.mark.asyncio
async def test_verifier_blocks_failed_criteria():
    async def verifier(c):
        return {"passed": c == "ok", "detail": f"机检 {c}"}

    goal = GoalMiddleware(verifier=verifier)
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["ok", "bad"]}, None)
    gid = goal._goals[-1]["id"]
    msg = await upd.execute({"id": gid, "status": "done"}, None)
    assert "机器验证未通过" in msg and "❌" in msg
    assert goal._goals[0]["status"] == "active", "机检失败不得进入完成候选"


@pytest.mark.asyncio
async def test_verifier_pass_yields_done_candidate_with_evidence():
    async def verifier(c):
        return {"passed": True, "detail": "机检通过"}

    goal = GoalMiddleware(verifier=verifier)
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["c1"]}, None)
    gid = goal._goals[-1]["id"]
    msg = await upd.execute({"id": gid, "status": "done"}, None)
    assert "机器验证全部通过" in msg and "完成候选" in msg and "✅" in msg
    assert goal._goals[0]["status"] == "done"


@pytest.mark.asyncio
async def test_judge_revise_blocks_done():
    async def judge(goal, evidence):
        assert isinstance(goal, dict) and isinstance(evidence, list)
        return {"verdict": "revise", "reason": "证据不足"}

    goal = GoalMiddleware(judge=judge)
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["c1"]}, None)
    gid = goal._goals[-1]["id"]
    msg = await upd.execute({"id": gid, "status": "done"}, None)
    assert "独立评审建议修订" in msg and "证据不足" in msg
    assert goal._goals[0]["status"] == "active"


@pytest.mark.asyncio
async def test_judge_pass_allows_done_candidate():
    async def judge(goal, evidence):
        return {"verdict": "pass", "reason": "评审通过"}

    goal = GoalMiddleware(judge=judge)
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["c1"]}, None)
    gid = goal._goals[-1]["id"]
    msg = await upd.execute({"id": gid, "status": "done"}, None)
    assert "独立评审通过" in msg and goal._goals[0]["status"] == "done"


@pytest.mark.asyncio
async def test_backward_compat_done_without_verifier_judge():
    goal = GoalMiddleware()
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["c1"]}, None)
    gid = goal._goals[-1]["id"]
    msg = await upd.execute({"id": gid, "status": "done"}, None)
    assert "完成候选" in msg and goal._goals[0]["status"] == "done"


@pytest.mark.asyncio
async def test_sync_verifier_supported():
    def verifier(c):  # 同步实现亦可（_maybe_await 兼容）
        return {"passed": True, "detail": "sync"}

    goal = GoalMiddleware(verifier=verifier)
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["c1"]}, None)
    gid = goal._goals[-1]["id"]
    msg = await upd.execute({"id": gid, "status": "done"}, None)
    assert "机器验证全部通过" in msg and "sync" in msg


@pytest.mark.asyncio
async def test_render_list_shows_confirmed_mark():
    goal = GoalMiddleware()
    set_tool, upd = _goal_tools(goal)
    await set_tool.execute({"title": "T", "criteria": ["c1"]}, None)
    gid = goal._goals[-1]["id"]
    await upd.execute({"id": gid, "confirm": True}, None)
    assert "[✓]" in goal._render_list()


# ---------- 命令目录探测：discover_commands 三输入 + 固定格式（前端选择器数据源） ----------

def _dummy_model():
    from se_agent.core.types.llm import LLMRequest, LLMResponse, LLMStreamEvent, Model

    class _Dummy(Model):
        @property
        def name(self):
            return "dummy"

        async def complete(self, req: LLMRequest, opts=None) -> LLMResponse:  # pragma: no cover
            raise NotImplementedError

        def stream(self, req: LLMRequest, opts=None):  # pragma: no cover
            yield LLMStreamEvent(type="error", error="not used")
            raise NotImplementedError

    return _Dummy()


def test_discover_from_middleware_list_fixed_format():
    from se_agent import discover_commands

    mws = [CommandMiddleware(), SkillMiddleware(skills=[_Skill("code-review", "代码审查", "正文")]), GoalMiddleware()]
    catalog = discover_commands(mws)
    assert catalog["version"] == 1
    cmds = {c["name"]: c for c in catalog["commands"]}
    assert set(cmds) == {"help", "compact", "off", "skill", "goal"}
    assert [c["name"] for c in catalog["commands"]] == sorted(cmds), "按 name 排序（确定性输出）"
    for c in catalog["commands"]:
        assert set(c) == {"name", "description", "kind", "owner", "usage"}, "固定格式"
        assert "handler" not in c, "JSON-safe：不含 handler"
    assert cmds["goal"]["kind"] == "routed" and cmds["goal"]["owner"] == "goal"
    assert cmds["help"]["kind"] == "local" and cmds["help"]["owner"] == "commands"
    assert cmds["skill"]["usage"] == "/skill"


def test_discover_three_inputs_same_result():
    from se_agent import SEAgent, discover_commands
    from se_agent.core.types.run import AgentConfig

    mws = [CommandMiddleware(), SkillMiddleware(skills=[_Skill("code-review", "代码审查", "正文")]), GoalMiddleware()]
    expected = discover_commands(mws)
    cfg = AgentConfig(name="a", system_prompt="s", model=_dummy_model(), middleware=mws)
    assert discover_commands(cfg) == expected, "AgentConfig 探测与列表一致"
    agent = SEAgent(cfg)
    assert agent.commands == expected, "agent 实例探测与列表一致（装配后链同源）"


def test_discover_config_skills_sugar_expanded():
    from se_agent import discover_commands
    from se_agent.core.types.run import AgentConfig

    cfg = AgentConfig(name="a", system_prompt="s", model=_dummy_model(),
                      skills=[_Skill("code-review", "代码审查", "正文")])
    cmds = {c["name"]: c for c in discover_commands(cfg)["commands"]}
    assert "skill" in cmds, "skills 配置糖展开后 /skill 可被探测"


def test_discover_conflict_rejected():
    from se_agent import discover_commands

    class _Dup:
        name = "dup"

        @property
        def command_routes(self):
            return {"skill": {"description": "x", "handler": None}}

    with pytest.raises(ValueError, match="斜杠命令重名"):
        discover_commands([SkillMiddleware(skills=[_Skill("a", "", "")]), _Dup()])


def test_discover_empty_and_idempotent():
    from se_agent import discover_commands
    from se_agent.core.types.run import AgentConfig

    cfg = AgentConfig(name="a", system_prompt="s", model=_dummy_model())
    assert discover_commands(cfg)["commands"] == []
    once = discover_commands([GoalMiddleware()])
    assert discover_commands(once) == once, "目录输入幂等透传"
