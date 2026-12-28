"""se-agent Python 版 —— 公共导出（对齐 TS src/index.ts）。

一切皆中间件：内置扩展统一 `XxxMiddleware(...)` 构造后放进 config.middleware 显式挂载。
"""
from __future__ import annotations

from . import core, middleware, tools
from .core import errors
from .core.errors import (
    CancelledError,
    MaxStepsError,
    PauseSignal,
    ProtocolError,
    SEError,
    is_abort_like,
    to_error_summary,
)
from .core.types.content import (
    ContentPart,
    CustomPart,
    ImageUrlPart,
    InputAudioPart,
    TextPart,
    text_content_of,
)
from .workspace import (
    HttpWorkspace,
    LocalWorkspace,
    create_workspace_tools,
    serve_workspace,
)
from .core.types.events import (
    ExternalInputRequiredEvent,
    HeartbeatEvent,
    LLMRequestEvent,
    LLMResponseEvent,
    MemoryCompactedEvent,
    MemoryWarningEvent,
    MessageInjectedEvent,
    PersistenceWarningEvent,
    ReasoningDeltaEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    RunPausedEvent,
    RunResumedEvent,
    RunStartedEvent,
    SECustomEvent,
    SEEvent,
    StepCompletedEvent,
    StepStartedEvent,
    TextDeltaEvent,
    ToolApprovalRequiredEvent,
    ToolCallCompletedEvent,
    ToolCallStartedEvent,
    ToolResultDeltaEvent,
)
from .core.types.llm import TextDeltaStream
from .core.types.llm import (
    ChatMessage,
    FinishReason,
    LLMRequest,
    LLMResponse,
    LLMStreamEvent,
    Model,
    Role,
    TokenUsage,
    ToolCall,
    ToolChoice,
    ToolSchema,
)
from .core.types.memory import CompressionOutcome, MemoryCompressor, VectorStore
from .core.types.middleware import (
    AgentMiddleware,
    ActingMiddleware,
    LLMMiddleware,
    RunMiddleware,
)
from .core.types.observability import EventBus, Logger
from .core.types.run import (
    AgentConfig,
    AgentRun,
    AgentRunResult,
    AgentState,
    AnyAgent,
    OrchestrationStrategy,
    RunContext,
    RunInput,
    RunOptions,
    RunWarning,
    StepDecision,
    StepOutcome,
    StrategyContext,
)
from .core.types.storage import (
    PendingApproval,
    PersistedRun,
    PersistedRunInit,
    PersistedSession,
    RunRetentionPolicy,
    SessionStore,
    is_terminal_run_status,
)
from .core.types.tool import (
    Tool,
    ToolPermissionDecision,
    ToolRegistry,
    ToolResult,
    ToolResultState,
)
from .middleware.background_task_middleware import BackgroundTaskMiddleware
from .middleware.command_middleware import (
    CommandMiddleware,
    CommandUsageError,
    parse_command,
)
from .middleware.compaction_middleware import (
    CompactionMiddleware,
    SHRUNK_MARK,
    estimate_tokens_of,
)
from .middleware.goal_middleware import GOAL_MARK, GoalMiddleware
from .commands import COMMAND_LIST_VERSION, discover_commands
from .middleware.guardrail_middleware import GuardrailMiddleware
from .middleware.inject import (
    append_to_system,
    append_unique_to_system,
    inject_after_system,
    once_per_run,
)
from .middleware.knowledge_middleware import KnowledgeMiddleware
from .middleware.memory_middleware import MemoryMiddleware
from .middleware.retry import RetryMiddleware
from .middleware.skill_middleware import SkillMiddleware
from .middleware.structured_output_middleware import (
    STRUCTURED_TOOL,
    StructuredOutputMiddleware,
)
from .middleware.todo_middleware import TodoMiddleware
from .memory.compressors import SummarizeCompressor, TruncateCompressor
from .memory.vector.cosine import cosine_similarity
from .memory.vector.embedding import hash_embedding
from .memory.vector.in_memory_store import InMemoryVectorStore
from .mcp.mcp_tools import create_mcp_tools
from .mcp.mcp_client import McpClient, McpError, connect_mcp, create_mcp_session_tools
from .observability.event_bus import EventBusImpl
from .observability.logger import ConsoleLogger, SilentLogger, silentLogger
from .observability.trace_recorder import TraceRecorder
from .persistence.json_file_store import JsonFileStore
from .persistence.retention import keep_last_runs
from .protocol.chat_provider import (
    ChatCompletionsProvider,
    ModelOptions,
    create_model,
    create_siliconflow_model,
)
from .runtime import agent as _agent
from .runtime import runner as _runner
from .runtime import strategies
from .runtime.agent import SEAgent
from .runtime.background_tasks import BackgroundTaskInfo, BackgroundTaskManager
from .runtime.runner import DEFAULT_EVENT_SPILL_DIR, DEFAULT_HEARTBEAT_SEC
from .runtime.strategies.plan_execute_strategy import PlanExecuteStrategy
from .runtime.strategies.react_strategy import ReActStrategy
from .runtime.tool_executor import ExecutionOutcome, ToolExecutor
from .skills.skill import LOAD_SKILL_TOOL, create_skill_tools, load_skills, skills_guide
from .superagent.superagent import create_super_agent
from .team.org import create_org, create_org_tool
from .team.team import create_team, create_team_tool
from .tools.agent_tool import create_agent_tool
from .tools.create_tool import create_tool
from .tools.decorator import collect_tools, tool
from .tools.foreign_agent import create_foreign_agent
from .tools.knowledge_search import create_knowledge_search_tool
from .tools.registry import ToolRegistryImpl
from .tools.task_tools import BACKGROUND_TASK_GUIDE, create_task_tools
from .a2a import A2aServer, create_a2a_agent, serve_a2a


__all__ = [
    # errors
    "SEError", "CancelledError", "MaxStepsError", "ProtocolError", "PauseSignal", "is_abort_like", "to_error_summary",
    # content
    "ContentPart", "CustomPart", "ImageUrlPart", "InputAudioPart", "TextPart", "text_content_of",
    # events（23 类）
    "SEEvent",
    "RunStartedEvent", "StepStartedEvent", "LLMRequestEvent", "ReasoningDeltaEvent", "TextDeltaEvent",
    "LLMResponseEvent", "ToolApprovalRequiredEvent", "ToolCallStartedEvent", "ToolResultDeltaEvent",
    "ToolCallCompletedEvent", "RunPausedEvent", "RunResumedEvent", "ExternalInputRequiredEvent",
    "MessageInjectedEvent", "StepCompletedEvent", "HeartbeatEvent", "RunCompletedEvent",
    "RunFailedEvent", "RunCancelledEvent",
    "MemoryCompactedEvent", "MemoryWarningEvent", "PersistenceWarningEvent",
    "SECustomEvent",
    # llm
    "Model", "ChatCompletionsProvider", "ModelOptions", "create_model", "create_siliconflow_model",
    "ChatMessage", "FinishReason", "LLMRequest", "LLMResponse", "LLMStreamEvent", "TextDeltaStream",
    "Role", "TokenUsage", "ToolCall", "ToolChoice", "ToolSchema",
    # memory（一切皆中间件：无独立组件层）
    "MemoryCompressor", "CompressionOutcome", "VectorStore",
    "TruncateCompressor", "SummarizeCompressor",
    "InMemoryVectorStore", "cosine_similarity", "hash_embedding",
    # middleware（内置扩展统一 new XxxMiddleware(...) 显式挂载）
    "AgentMiddleware", "ActingMiddleware", "LLMMiddleware", "RunMiddleware",
    "MemoryMiddleware", "SkillMiddleware", "BackgroundTaskMiddleware", "TodoMiddleware",
    "KnowledgeMiddleware", "StructuredOutputMiddleware", "STRUCTURED_TOOL",
    "GuardrailMiddleware", "CompactionMiddleware", "estimate_tokens_of", "SHRUNK_MARK",
    "RetryMiddleware", "append_to_system", "append_unique_to_system", "inject_after_system", "once_per_run",
    "CommandMiddleware", "CommandUsageError", "parse_command", "GoalMiddleware", "GOAL_MARK",
    # observability
    "EventBus", "EventBusImpl", "Logger", "ConsoleLogger", "SilentLogger", "silentLogger", "TraceRecorder",
    # persistence
    "JsonFileStore", "keep_last_runs", "SessionStore", "PersistedSession", "PersistedRun",
    "PersistedRunInit", "PendingApproval", "RunRetentionPolicy", "is_terminal_run_status",
    # run
    "AgentConfig", "AgentRun", "AgentRunResult", "AgentState", "OrchestrationStrategy",
    "RunContext", "RunInput", "RunOptions", "RunWarning", "StepOutcome", "StrategyContext",
    "AnyAgent",
    # runtime
    "SEAgent", "DEFAULT_HEARTBEAT_SEC", "DEFAULT_EVENT_SPILL_DIR", "ToolExecutor", "ExecutionOutcome",
    "BackgroundTaskManager", "BackgroundTaskInfo",
    "ReActStrategy", "PlanExecuteStrategy",
    # skill
    "load_skills", "skills_guide", "create_skill_tools", "LOAD_SKILL_TOOL",
    # tool
    "Tool", "ToolRegistry", "ToolRegistryImpl", "ToolResult", "ToolResultState", "ToolPermissionDecision",
    "create_tool", "tool", "collect_tools", "create_agent_tool",
    "create_task_tools", "BACKGROUND_TASK_GUIDE", "create_knowledge_search_tool",
    # mcp
    "create_mcp_tools", "McpClient", "McpError", "connect_mcp", "create_mcp_session_tools",
    # a2a
    "serve_a2a", "A2aServer", "create_a2a_agent",
    # superagent
    "create_super_agent",
    # team/org
    "create_team", "create_team_tool", "create_org", "create_org_tool",
    # misc
    "core", "errors", "middleware", "tools", "strategies",
]
