"""hashEmbedding（对齐 TS src/memory/vector/embedding.ts）。"""
from __future__ import annotations

import math
from typing import List


def hash_embedding(text: str, dim: int = 256) -> List[float]:
    vec = [0.0] * dim
    for token in _tokenize(text):
        h = _fnv1a(token)
        vec[h % dim] += 1 if (h & 0x80000000) == 0 else -1
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        return [v / norm for v in vec]
    return vec


def _tokenize(text: str) -> List[str]:
    lower = text.lower()
    import re
    out: List[str] = []
    for m in re.finditer(r"[a-z0-9]+", lower):
        out.append(m.group())
    for m in re.finditer(r"[\u4e00-\u9fff]+", lower):
        run = m.group()
        for i in range(len(run)):
            out.append(run[i])
            if i + 1 < len(run):
                out.append(run[i] + run[i + 1])
    return out


def _fnv1a(s: str) -> int:
    h = 0x811c9dc5
    for ch in s:
        h ^= ord(ch)
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h
