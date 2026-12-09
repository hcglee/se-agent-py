"""Workspace：主/子 Agent 共享的文件空间——多 Agent 协作文件透传的基础设施。

设计（workspace 方案）：
- 同环境：主/子 Agent 直接共享同一个 Workspace 实例（LocalWorkspace 落同一目录），
  在同一空间下读写文件
- 异构环境（主/子 Agent 无法处于同一进程/主机）：通过上层 Workspace 服务
  （serve_workspace + HttpWorkspace）读写同一空间——抽象后仍是"同一空间"
- run 输入中的多模态文件 parts 由 runner 自动落入 workspace，消息中替换为
  文本占位（纯文本模型也能处理文件）；委派时子 Agent 复用同一 workspace，
  产出文件经快照 diff 回传主 Agent

只依赖 stdlib（HTTP 服务）与 httpx（远端客户端，惰性导入）。
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse


_SAFE = re.compile(r"^[\w.\-/\u4e00-\u9fff]+$")


def _safe_join(root: str, path: str) -> str:
    """路径安全化：拒绝越界（..）与绝对路径，统一相对路径。"""
    path = (path or "").strip().lstrip("/")
    if not path or not _SAFE.match(path) or ".." in path.split("/"):
        raise ValueError(f"非法的 workspace 路径：{path!r}")
    full = os.path.join(root, path)
    root_abs = os.path.abspath(root)
    if not os.path.abspath(full).startswith(root_abs + os.sep):
        raise ValueError(f"路径越界：{path!r}")
    return full


class LocalWorkspace:
    """本地目录 workspace（同环境共享：主/子 Agent 用同一实例即同一目录）。"""

    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    async def write(self, path: str, data: Any) -> str:
        """写入文件（bytes 或 str），返回相对路径。"""
        full = _safe_join(self.root, path)
        os.makedirs(os.path.dirname(full) or self.root, exist_ok=True)
        mode = "wb" if isinstance(data, (bytes, bytearray)) else "w"
        enc = {} if isinstance(data, (bytes, bytearray)) else {"encoding": "utf-8"}
        with open(full, mode, **enc) as f:
            f.write(data)
        return path.replace("\\", "/")

    async def read(self, path: str) -> bytes:
        with open(_safe_join(self.root, path), "rb") as f:
            return f.read()

    async def list(self, prefix: str = "") -> List[str]:
        out: List[str] = []
        root_abs = self.root
        for base, _dirs, fnames in os.walk(root_abs):
            for fn in fnames:
                rel = os.path.relpath(os.path.join(base, fn), root_abs).replace("\\", "/")
                if rel not in out:
                    out.append(rel)
        out.sort()
        prefix = (prefix or "").strip("/")
        return [p for p in out if p.startswith(prefix)] if prefix else out


class HttpWorkspace:
    """远端 workspace 客户端（异构环境：与主 Agent 通过上层 Workspace 服务共享同一空间）。

    REST 约定：PUT /files/{path} 写入；GET /files/{path} 读取；
    GET /files?prefix=xxx 列出文件（JSON 数组）。
    """

    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._timeout = timeout

    def _client(self):
        import httpx  # 惰性导入

        return httpx.AsyncClient(timeout=self._timeout)

    async def write(self, path: str, data: Any) -> str:
        payload = data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8")
        async with self._client() as c:
            r = await c.put(f"{self.base_url}/files/{path}", content=payload)
        r.raise_for_status()
        return path

    async def read(self, path: str) -> bytes:
        async with self._client() as c:
            r = await c.get(f"{self.base_url}/files/{path}")
        r.raise_for_status()
        return r.content

    async def list(self, prefix: str = "") -> List[str]:
        async with self._client() as c:
            r = await c.get(f"{self.base_url}/files", params={"prefix": prefix})
        r.raise_for_status()
        return list(r.json())


def serve_workspace(root: str, host: str = "127.0.0.1", port: int = 0) -> Tuple[ThreadingHTTPServer, str]:
    """启动上层 Workspace 服务（stdlib，阻塞调用方需自行 shutdown）；返回 (server, base_url)。

    异构环境共享同一空间：主 Agent 用 LocalWorkspace(root)（或另一台机器用 HttpWorkspace），
    远端子 Agent 用 HttpWorkspace(base_url)——都指向同一份文件。
    """
    ws = LocalWorkspace(root)

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *a) -> None:  # 静默访问日志
            pass

        def _reply(self, code: int, body: bytes = b"", ctype: str = "application/octet-stream") -> None:
            self.send_response(code)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_PUT(self) -> None:  # noqa: N802
            path = unquote(urlparse(self.path).path)
            if not path.startswith("/files/"):
                return self._reply(404, b"not found", "text/plain")
            length = int(self.headers.get("content-length") or 0)
            data = self.rfile.read(length)
            try:
                saved = asyncio.run(ws.write(path[len("/files/"):], data))
                self._reply(200, saved.encode("utf-8"), "text/plain")
            except ValueError as e:
                self._reply(400, str(e).encode("utf-8"), "text/plain")

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path == "/files" or path.startswith("/files?"):
                prefix = (parse_qs(parsed.query).get("prefix") or [""])[0]
                files = asyncio.run(ws.list(prefix))
                self._reply(200, json.dumps(files).encode("utf-8"), "application/json")
                return
            if path.startswith("/files/"):
                try:
                    body = asyncio.run(ws.read(path[len("/files/"):]))
                except (FileNotFoundError, ValueError):
                    return self._reply(404, b"not found", "text/plain")
                self._reply(200, body)
                return
            self._reply(404, b"not found", "text/plain")

    httpd = ThreadingHTTPServer((host, port), _Handler)
    actual = httpd.server_address[1]
    # 立即开始服务（守护线程）：返回即可被 HttpWorkspace 客户端访问；shutdown() 可停止
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://{host}:{actual}"


# ---------- run 输入文件落 workspace（runner / team / org 共用） ----------

_MIME_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/gif": "gif", "image/webp": "webp"}


def _decode_data_url(url: str) -> Tuple[bytes, str]:
    """data:<mime>;base64,xxx → (bytes, ext)。"""
    head, _, b64 = url.partition(",")
    mime = head[5:].split(";", 1)[0] or "application/octet-stream"
    try:
        raw = base64.b64decode(b64)
    except (binascii.Error, ValueError) as e:
        raise ValueError(f"无效的 data URL：{str(e)[:60]}") from e
    return raw, _MIME_EXT.get(mime, mime.split("/", 1)[-1] or "bin")


async def _unique_path(ws: Any, path: str) -> str:
    """workspace 内去重：重名追加 -1/-2 后缀。"""
    stem, dot, ext = path.partition(".")
    if not dot:
        stem, ext = path, ""
    existing = set(await ws.list())
    candidate, i = path, 0
    while candidate in existing:
        i += 1
        candidate = f"{stem}-{i}" + (f".{ext}" if ext else "")
    return candidate


def _placeholder(path: str, source: str = "") -> dict:
    note = f"[文件] {path}（已存入 workspace，可用 workspace 工具读取）"
    if source:
        note += f"；原始来源：{source}"
    return {"type": "text", "text": note}


async def ingest_input_files(input: Any, ws: Any) -> Tuple[Any, List[str]]:
    """把 run 输入中的非文本 content parts 落入 workspace，替换为文本占位。

    - data URL（图片/音频）：直接解码写入
    - http(s) URL：尽力下载（失败则占位注明原始 URL，不中断运行）
    - 其他 part（如带 text 的 file 附件）：文本内容写入
    返回 (新输入, 已写入的路径列表)。input 为 str 时原样返回。
    """
    if ws is None or not isinstance(input, list):
        return input, []
    out: List[dict] = []
    stored: List[str] = []
    for i, p in enumerate(input):
        part = p.model_dump() if hasattr(p, "model_dump") else dict(p)
        ptype = str(part.get("type") or "")
        if ptype == "text":
            out.append(part)
            continue
        name = str(part.get("name") or part.get("filename") or "")
        data: Optional[bytes] = None
        source = ""
        try:
            if ptype == "image_url":
                url = (part.get("image_url") or {}).get("url", "") if isinstance(part.get("image_url"), dict) else ""
                if url.startswith("data:"):
                    data, ext = _decode_data_url(url)
                    name = name or f"image-{i + 1}.{ext}"
                elif url.startswith(("http://", "https://")):
                    source = url
                    import httpx

                    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as c:
                        r = await c.get(url)
                    r.raise_for_status()
                    data = r.content
                    name = name or f"image-{i + 1}.{url.rsplit('.', 1)[-1][:5] or 'bin'}"
            elif ptype == "input_audio":
                audio = part.get("input_audio") or {}
                if isinstance(audio, dict) and str(audio.get("data", "")).startswith("data:"):
                    data, ext = _decode_data_url(audio["data"])
                    name = name or f"audio-{i + 1}.{ext}"
            else:
                text = part.get("text")
                if text is not None:
                    data = str(text).encode("utf-8")
                    name = name or f"file-{i + 1}.txt"
            if data is not None:
                path = await ws.write(await _unique_path(ws, f"input/{name or f'file-{i + 1}'}"), data)
                stored.append(path)
                out.append(_placeholder(path, source))
                continue
        except Exception:  # noqa: BLE001 —— 落盘失败不中断运行，占位注明原始来源
            source = source or name or ptype
        out.append(_placeholder(f"（未能存入 workspace：{name or ptype}）", source))
    return out, stored


# ---------- 给 Agent 的 workspace 读写工具（dict 形态，registry 兼容） ----------

def create_workspace_tools(ws: Any) -> List[dict]:
    """生成 ws_list / ws_read / ws_write 三个工具，注册给需要读写共享空间的 Agent。"""

    async def _list(args: dict, ctx: Any = None) -> str:
        files = await ws.list(str(args.get("prefix") or ""))
        return "\n".join(files) if files else "(workspace 为空)"

    async def _read(args: dict, ctx: Any = None) -> str:
        data = await ws.read(str(args.get("path") or ""))
        return data.decode("utf-8", errors="replace")

    async def _write(args: dict, ctx: Any = None) -> str:
        path = await ws.write(str(args.get("path") or ""), str(args.get("content") or ""))
        return f"已写入 workspace：{path}"

    return [
        {
            "name": "ws_list",
            "description": "列出共享 workspace 中的文件（相对路径）",
            "parameters": {
                "type": "object",
                "properties": {"prefix": {"type": "string", "description": "路径前缀过滤，可选"}},
            },
            "parallel": True,
            "execute": _list,
        },
        {
            "name": "ws_read",
            "description": "读取共享 workspace 中指定路径的文件内容（文本）",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "workspace 内相对路径"}},
                "required": ["path"],
            },
            "parallel": True,
            "execute": _read,
        },
        {
            "name": "ws_write",
            "description": "把文本内容写入共享 workspace（产出文件给主 Agent/协作者）",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "workspace 内相对路径（如 output/review.md）"},
                    "content": {"type": "string", "description": "文件文本内容"},
                },
                "required": ["path", "content"],
            },
            "parallel": True,
            "execute": _write,
        },
    ]
