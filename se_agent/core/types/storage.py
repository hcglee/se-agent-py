"""持久化契约（对齐 TS src/core/types/storage.ts）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol, Union, runtime_checkable

from .llm import ChatMessage, ToolCall


class PendingApproval(dict):
    """HITL 挂起时等待决策的工具调用批次。"""


class PersistedRunInit(dict):
    """可序列化的 run init 子集：跨进程恢复重建 EngineInit 用（context/vars 按 RunOptions
    契约不落盘，恢复需重传）。字段：schema/providerOptions/streamOverride/parallelOverride/
    heartbeatOverride/temperature/maxTokens/userId。"""


class PersistedRun(dict):
    """可序列化 run 记录（每 run 一文件增量落盘）。字段：runId/status/step/messages/data/
    pending/input/output/error/agentName/parentRunId/depth/updatedAt/init/resumedFrom。"""


class PersistedSession(dict):
    """可序列化会话记录：跨 run 的会话历史（messages）+ runs 索引。"""


def is_terminal_run_status(status: str) -> bool:
    """run 是否已终态（running / paused 之外均为终态）。"""
    return status not in ("running", "paused")


@runtime_checkable
class RunRetentionPolicy(Protocol):
    """run 记录保留策略（端口）：决定本会话哪些 run 记录可以删除。框架缺省
    "永不裁剪"；内置参考实现见 persistence/retention.py（keep_last_runs）。

    触发时机：本会话产生终态 run 落盘时评估（每 run 至多一次）。删除 paused 记录会
    使挂起恢复失效——除非明确要放弃挂起 run，否则应保留。
    """

    def select_drops(self, runs: List[PersistedRun], session_id: str) -> Union[List[str], Any]:
        """评估要删除的 runId 集合（空列表 = 全部保留）；同步列表或协程均可。"""
        ...


@runtime_checkable
class SessionStore(Protocol):
    """保存语义为**按 key 合并 patch**（防同会话多 run 并发写互相覆盖）：
    - messages：patch 中存在该 key 则整体替换（含清空为 []）
    - runs：按 runId 合并（每 run 独立文件时整条替换）
    patch 键：sessionId / updatedAt / messages / runs（对齐 TS camelCase）。
    """

    async def save(self, patch: Dict[str, Any]) -> None: ...
    async def load(self, session_id: str) -> Optional[PersistedSession]: ...
    async def list(self) -> List[Dict[str, str]]: ...
    async def delete_run(self, session_id: str, run_id: str) -> None: ...
    async def delete(self, session_id: str) -> None: ...
