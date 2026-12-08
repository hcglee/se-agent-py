"""JsonFileStore：SessionStore 的文件参考实现（对齐 TS src/persistence/json-file-store.ts；
runs 永不裁剪，全量可回放）。

存储布局——会话记忆与 run 记录分置，各自独立增量写：
- `<dir>/<enc(sessionId)>.json`：会话文件，只承载跨 run 的会话历史（messages，可被
  记忆压缩瘦身）与 updatedAt；
- `<dir>/runs/<enc(sessionId)>/<enc(runId)>.json`：单条 run 记录（完整 PersistedRun，
  含该 run 的消息栈全量快照）。

引擎每执行一步 persist 一次：只重写**本 run 自己**的文件，历史 run 与会话记忆零读改写。
run 记录缺省永不裁剪；需要控制磁盘占用时配置 retention（RunRetentionPolicy 端口，如
keep_last_runs 保留最近 N 条），策略由应用自定义，在本会话产生终态 run 时评估删除。

保存语义按 SessionStore 契约为 patch 合并（patch 键 camelCase 对齐 TS）：
- messages：patch 存在该 key 则整体替换（含清空为 []）
- runs：按 runId 落独立文件，同 runId 整条替换

写入为原子写：先写同目录临时文件再 os.replace（同目录原子）——进程崩溃不会留下
半截 JSON；同会话操作用 asyncio 锁串行化。旧版单文件格式（会话文件内联 runs 且键为
snake_case session_id）在首次 load / save / delete_run 时自动迁移为独立 run 文件
（幂等，崩溃中断下次重做）。
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from ..core.errors import SEError
from ..core.types.storage import is_terminal_run_status


def _enc(part: str) -> str:
    """encodeURIComponent 等价（防路径注入：sessionId / runId 是任意字符串）。"""
    safe = "".join(ch if ch.isalnum() or ch in "._-~" else "".join(f"%{b:02X}" for b in ch.encode("utf-8")) for ch in part)
    return safe


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


class JsonFileStore:
    """JSON 文件存储的 SessionStore 实现（目录布局：会话文件 + runs/ 每 run 一文件）。"""

    def __init__(self, dir_path: str, options: Optional[Dict[str, Any]] = None) -> None:
        self._dir = dir_path
        self._options = options or {}
        self._retention = self._options.get("retention")
        self._locks: Dict[str, asyncio.Lock] = {}
        os.makedirs(self._dir, exist_ok=True)

    # ---------- SessionStore 契约 ----------

    async def save(self, patch: Dict[str, Any]) -> None:
        session_id = patch.get("sessionId") or patch.get("session_id")
        if not session_id:
            raise SEError("store.save 缺少 sessionId")
        async with self._lock(session_id):
            updated_at = patch.get("updatedAt") or _now_iso()
            # 旧格式先迁移（内联 runs 拆为独立文件），patch 再整条覆盖——同 runId 以新数据为准
            existing = await self._migrate_session_file(session_id)
            runs_patch = patch.get("runs")
            if runs_patch:
                for run_id, run in runs_patch.items():
                    await self._write_run(session_id, run_id, run)
            messages = patch.get("messages")
            if messages is not None:
                # 会话记忆整体替换（记忆中间件的"load → 增量 → 整体落盘"契约）
                await self._write_session_file(session_id, updated_at, messages)
            elif runs_patch:
                # 只落 runs 的 patch：确保会话文件存在并轻触 updatedAt（messages 保持不动）
                await self._write_session_file(session_id, updated_at, (existing or {}).get("messages", []))
            # 保留策略评估：仅当本次 patch 含终态 run 时触发（每 run 至多一次）
            if self._retention and runs_patch:
                patched = list(runs_patch.values())
                if any(is_terminal_run_status(r.get("status", "")) for r in patched):
                    runs = await self._read_runs(session_id)
                    drops = await _maybe_await(self._retention.select_drops(runs, session_id))
                    for run_id in set(drops or []):
                        _rm_force(self._run_file_of(session_id, run_id))

    async def load(self, session_id: str) -> Optional[PersistedSessionDict]:
        async with self._lock(session_id):
            file = await self._migrate_session_file(session_id)
            runs = await self._read_runs(session_id)
            if file is None and not runs:
                return None
            return {
                "sessionId": session_id,
                "updatedAt": file.get("updatedAt", "") if file else "",
                "messages": file.get("messages", []) if file else [],
                "runs": {r.get("runId", ""): r for r in runs},
            }

    async def list(self) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        try:
            names = sorted(os.listdir(self._dir))
        except FileNotFoundError:
            return []
        for name in names:
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(self._dir, name), encoding="utf-8") as f:
                    session = json.load(f)
                out.append({"sessionId": session.get("sessionId", ""), "updatedAt": session.get("updatedAt", "")})
            except Exception:  # noqa: BLE001
                # 单个损坏文件不影响整体列表
                pass
        return sorted(out, key=lambda x: x.get("updatedAt", ""), reverse=True)

    async def delete_run(self, session_id: str, run_id: str) -> None:
        async with self._lock(session_id):
            await self._migrate_session_file(session_id)  # 兼容旧格式：内联记录先拆出再删
            _rm_force(self._run_file_of(session_id, run_id))

    async def delete(self, session_id: str) -> None:
        _rm_force(self._file_of(session_id))
        _rm_force(self._runs_dir_of(session_id), recursive=True)

    # ---------- 内部 ----------

    def _lock(self, session_id: str) -> asyncio.Lock:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_id] = lock
        return lock

    def _file_of(self, session_id: str) -> str:
        return os.path.join(self._dir, f"{_enc(session_id)}.json")

    def _runs_dir_of(self, session_id: str) -> str:
        return os.path.join(self._dir, "runs", _enc(session_id))

    def _run_file_of(self, session_id: str, run_id: str) -> str:
        return os.path.join(self._runs_dir_of(session_id), f"{_enc(run_id)}.json")

    async def _migrate_session_file(self, session_id: str) -> Optional[Dict[str, Any]]:
        """读会话文件；旧格式（内联 runs / snake_case）迁移为独立 run 文件并把会话文件
        改写为纯记忆文件。返回 messages / updatedAt（文件不存在返回 None）。"""
        path = self._file_of(session_id)
        if not os.path.exists(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                file = json.load(f)
        except Exception as e:  # noqa: BLE001
            raise SEError(f"会话文件损坏（{path}）：{e}")
        messages = file.get("messages", [])
        updated_at = file.get("updatedAt", "")
        inline_runs = file.get("runs")
        if inline_runs:
            for run_id, run in inline_runs.items():
                await self._write_run(session_id, run_id, run)
            await self._write_session_file(session_id, updated_at, messages)  # 摘掉内联 runs
        return {"messages": messages, "updatedAt": updated_at}

    async def _read_runs(self, session_id: str) -> List[Dict[str, Any]]:
        runs_dir = self._runs_dir_of(session_id)
        try:
            names = sorted(os.listdir(runs_dir))
        except FileNotFoundError:
            return []
        runs: List[Dict[str, Any]] = []
        for name in names:
            if not name.endswith(".json"):
                continue
            path = os.path.join(runs_dir, name)
            try:
                with open(path, encoding="utf-8") as f:
                    runs.append(json.load(f))
            except Exception as e:  # noqa: BLE001
                raise SEError(f"run 记录损坏（{path}）：{e}")
        return runs

    async def _write_run(self, session_id: str, run_id: str, run: Dict[str, Any]) -> None:
        await _write_json_atomic(self._run_file_of(session_id, run_id), run)

    async def _write_session_file(self, session_id: str, updated_at: str, messages: List[Any]) -> None:
        await _write_json_atomic(
            self._file_of(session_id), {"sessionId": session_id, "updatedAt": updated_at, "messages": messages}
        )


PersistedSessionDict = Dict[str, Any]


async def _write_json_atomic(file: str, value: Any) -> None:
    """原子写：同目录临时文件 + os.replace（进程崩溃不留半截 JSON）。pydantic 模型转 dict。"""
    os.makedirs(os.path.dirname(file) or ".", exist_ok=True)
    tmp = f"{file}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_jsonify(value), f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, file)


def _jsonify(o: Any) -> Any:
    if o is None or isinstance(o, (str, int, float, bool)):
        return o
    if isinstance(o, dict):
        return {str(k): _jsonify(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonify(v) for v in o]
    dump = getattr(o, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except Exception:  # noqa: BLE001
            pass
    return str(o)


def _rm_force(path: str, recursive: bool = False) -> None:
    import shutil

    if os.path.isdir(path) and recursive:
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.isfile(path):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


async def _maybe_await(v: Any) -> Any:
    import inspect

    if inspect.isawaitable(v):
        return await v
    return v
