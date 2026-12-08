"""内置 run 记录保留策略（RunRetentionPolicy 参考实现，对齐 TS src/persistence/retention.ts）。
框架缺省不配置 = 永不裁剪（全量保留，前端可从任意 run 回放）；此处仅提供最常用的
"保留最近 N 条"糖，其余策略（时间窗清理、归档后删除、按 agent/status 过滤……）
由应用实现 RunRetentionPolicy 端口自行定义（见 core/types/storage.py）。
"""
from __future__ import annotations

from typing import Any, Dict, List


def keep_last_runs(max_runs: int, options: Optional[Dict[str, Any]] = None) -> Any:
    """保留最近 max_runs 条 run 记录（按 updatedAt 排序、最旧的先删）；paused 默认永不删。"""
    options = options or {}

    class _Policy:
        def select_drops(self, runs: List[Dict[str, Any]], session_id: str) -> List[str]:
            if len(runs) <= max_runs:
                return []
            keep_paused = options.get("keepPaused", True)
            ordered = sorted(runs, key=lambda r: r.get("updatedAt") or "")
            drops: List[str] = []
            excess = len(runs) - max_runs
            for run in ordered:
                if excess <= 0:
                    break
                if keep_paused and run.get("status") == "paused":
                    continue
                drops.append(run.get("runId", ""))
                excess -= 1
            return drops

    return _Policy()
