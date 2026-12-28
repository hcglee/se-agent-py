"""运行时契约（对齐 TS src/core/types/run.ts）。"""
from __future__ import annotations

import time
import uuid
import warnings
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Protocol, Union, runtime_checkable,
)

from pydantic import BaseModel, ConfigDict

# pydantic v2 把 "schema" 视为受保护名；这里有意使用它以匹配 TS 公共 API。
warnings.filterwarnings(
    "ignore",
    category=UserWarning,
    message='Field name "schema" in "RunOptions" shadows an attribute in parent "BaseModel"',
)

from .content import ContentPart
from .events import SEEvent
from .llm import (
    ChatMessage,
    LLMRequest,
    LLMResponse,
    TokenUsage,
)

if TYPE_CHECKING:
    from .middleware import AgentMiddleware
    from .observability import EventBus, Logger
    from .storage import PendingApproval, SessionStore
    from .tool import Tool, ToolRegistry, ToolResult


RunStatus = str  # running | paused | completed | failed | cancelled | max_steps


class RunContext(Protocol):
    """Runner 注入的运行时上下文（工具/中间件/策略读取）。"""

    run_id: str
    parent_run_id: Optional[str]
    session_id: str
    agent_name: str
    user_id: Optional[str]
    step: int
    depth: int
    logger: Logger
    input: Optional[str]
    vars: Optional[Dict[str, str]]
    context: Optional[Dict[str, Any]]
    workspace: Optional[Any]  # Workspace 实例（主/子 Agent 共享的文件空间；未配置为 None）
    resumed: bool


class SuspendOptions(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: Optional[str] = None
    payload: Optional[Any] = None
    timeout_sec: Optional[float] = None
    persist: Optional[bool] = False


class AgentState(BaseModel):
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)
    status: str = "running"
    messages: List[ChatMessage] = []
    step: int = 0
    data: Dict[str, Any] = {}
    pending: Optional[Any] = None


class StrategyContext(Protocol):
    state: AgentState
    run: RunContext
    tools: ToolRegistry


class StepOutcome(BaseModel):
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)
    response: LLMResponse
    tool_results: Optional[List[Any]] = None


@dataclass(frozen=True)
class StepDecision:
    """after_step 的类型化裁决：done=False 继续下一步；done=True 以 output 收尾。
    属性访问契约——键名/字段名拼错在静态检查期即报错，而非运行期静默继续。"""
    done: bool
    output: Optional[str] = None

    @classmethod
    def cont(cls) -> "StepDecision":
        return cls(False)

    @classmethod
    def finish(cls, output: str) -> "StepDecision":
        return cls(True, output)


class OrchestrationStrategy(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def begin(self, ctx: StrategyContext, input: Any) -> None: ...

    @abstractmethod
    async def build_request(self, ctx: StrategyContext) -> LLMRequest: ...

    @abstractmethod
    async def after_step(
        self, ctx: StrategyContext, outcome: StepOutcome
    ) -> "StepDecision": ...


# ---------- AgentConfig / RunOptions ----------


class AgentConfig(BaseModel):
    """Agent 声明式配置（一切皆中间件：记忆/技能/后台任务/todo/知识库/护栏/压缩/重试
    统一构造中间件放进 middleware 显式挂载；无独立配置糖）。"""

    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)
    name: str
    system_prompt: str
    model: Any  # Model
    tools: Optional[List[Any]] = None  # Tool
    middleware: Optional[List[Any]] = None  # AgentMiddleware
    strategy: Optional[Any] = None  # OrchestrationStrategy | callable
    logger: Optional[Any] = None  # Logger
    event_bus: Optional[Any] = None  # EventBus
    store: Optional[Any] = None  # SessionStore
    max_steps: Optional[int] = 10
    stream: Optional[bool] = True
    temperature: Optional[float] = None
    provider_options: Optional[Dict[str, Any]] = None
    parallel_tool_calls: Optional[bool] = False
    on_max_steps: Optional[str] = "fail"  # "fail" | "force_answer"
    heartbeat_interval: Optional[int] = 15
    max_buffered: Optional[int] = 2000  # 事件缓冲上限（0 = 无界）
    serialize_same_session: Optional[bool] = False  # 同一会话串行排队
    event_spill_dir: Optional[Any] = "default"  # 事件溢出落盘目录；None 关闭；"default" 用系统临时目录
    workspace: Optional[Any] = None  # Workspace（LocalWorkspace/HttpWorkspace）：主/子 Agent 共享的文件空间


class RunOptions(BaseModel):
    model_config = ConfigDict(extra="allow", protected_namespaces=())
    session_id: Optional[str] = None
    parent_run_id: Optional[str] = None
    user_id: Optional[str] = None
    depth: Optional[int] = 0
    stream: Optional[bool] = None
    vars: Optional[Dict[str, str]] = None
    commands: Optional[List[Any]] = None  # 斜杠命令通道（消息协议）："/goal xxx" 字符串或 {"name","args"}
    context: Optional[Dict[str, Any]] = None
    parallel_tool_calls: Optional[bool] = None
    provider_options: Optional[Dict[str, Any]] = None
    heartbeat_interval: Optional[int] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    schema: Optional[Dict[str, Any]] = None  # JsonSchemaObject
    # Python 侧：signal 用 asyncio.Event 风格取消信号或任意有 cancelled 属性对象
    signal: Optional[Any] = None
    # 本 run 使用的 Workspace（覆盖 AgentConfig.workspace）；主/子 Agent 传同一实例即共享空间
    workspace: Optional[Any] = None


class RunWarning(BaseModel):
    """非致命告警（结构化，按 kind 过滤而非解析文案）：随 AgentRunResult.warnings 透出，
    与 memory_warning / persistence_warning 类型化事件一一对应。"""

    model_config = ConfigDict(extra="allow")
    kind: str  # "memory" | "persistence"
    message: str  # 完整告警文案（人读，可直接展示）
    error: str  # 底层错误（str(err)）


class AgentRunResult(BaseModel):
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)
    run_id: str
    status: str = "completed"
    output: Optional[str] = None
    partial_output: Optional[str] = None  # failed/cancelled 时：中断前已生成的正文
    structured_output: Optional[Any] = None
    error: Optional[BaseException] = None
    steps: int = 0
    usage: Optional[TokenUsage] = None
    warnings: Optional[List[RunWarning]] = None  # 非致命告警（持久化/记忆失败等）


class AgentRun(Protocol):
    """运行句柄：AsyncIterable[SEEvent] + 事件控制。"""

    run_id: str

    def abort(self, reason: Optional[str] = None) -> None: ...
    def interrupt(self, reason: Optional[str] = None) -> None: ...
    def inject(self, content: Any) -> None: ...
    def resume(self, id: str, data: Any) -> None: ...

    def from_seq(self, seq: int) -> AsyncIterator[SEEvent]:
        """断点重放：从指定 seq 开始消费（内存没有的 seq 去溢出磁盘日志读）。"""
        ...

    def __aiter__(self) -> AsyncIterator[SEEvent]: ...
    def __await__(self): ...


@runtime_checkable
class AnyAgent(Protocol):
    """结构化子 Agent 类型：create_agent_tool 只依赖它，避免 tools→runtime 反向依赖。"""

    name: str

    def run(self, input: str, opts: Optional[RunOptions] = None) -> AgentRun: ...


RunInput = Union[str, List[ContentPart]]


# ---------- Pydantic forward refs rebuild ----------

def _rebuild() -> None:
    """在全部依赖模块加载完成后调用，解除 Protocol/TYPE_CHECKING 注解。"""
    try:
        AgentConfig.model_rebuild(force=True)
    except Exception:
        pass
    try:
        RunOptions.model_rebuild(force=True)
    except Exception:
        pass
    try:
        AgentRunResult.model_rebuild(force=True)
    except Exception:
        pass


_rebuild()
