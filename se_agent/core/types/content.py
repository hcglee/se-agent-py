"""多模态内容部件（对齐 TS src/core/types/content.ts）。"""
from __future__ import annotations

from typing import Any, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict


class TextPart(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: Literal["text"] = "text"
    text: str


class _ImageUrl(BaseModel):
    url: str
    detail: Optional[Literal["auto", "low", "high"]] = None


class ImageUrlPart(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: Literal["image_url"] = "image_url"
    image_url: _ImageUrl


class _InputAudio(BaseModel):
    data: str
    format: Literal["wav", "mp3"]


class InputAudioPart(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: Literal["input_audio"] = "input_audio"
    input_audio: _InputAudio


class CustomPart(BaseModel):
    """各厂商扩展 part 透传（如 video_url、file 等），协议层不做语义解释。"""

    model_config = ConfigDict(extra="allow")
    type: str


ContentPart = Union[TextPart, ImageUrlPart, InputAudioPart, CustomPart]


def text_content_of(content: Union[str, List[ContentPart], None]) -> str:
    """提取多模态内容中的纯文本（None 安全）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.text if isinstance(p, TextPart) else "" for p in content)
    return ""
