"""Skill 契约（对齐 TS src/core/types/skill.ts）。"""
from __future__ import annotations

from typing import Optional, Protocol, runtime_checkable


@runtime_checkable
class Skill(Protocol):
    name: str
    description: str
    instructions: str
    dir: Optional[str] = None
