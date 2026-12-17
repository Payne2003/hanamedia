"""Pydantic v2 request & payload schemas for HanaMedia HTTP API and MCP tools."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class _StrictBase(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class ImageGeneratePayload(_StrictBase):
    prompt: str = Field(..., min_length=1, max_length=20_000)
    aspect_ratio: str = Field(default="16:9")
    provider: str = Field(default="google_flow")
    engine: str = Field(default="")
    model: str = Field(default="")
    reference_token: str = Field(default="")
    references: list[str] = Field(default_factory=list)

    @field_validator("aspect_ratio")
    @classmethod
    def _check_aspect(cls, v: str) -> str:
        allowed = {"16:9", "9:16", "1:1", "4:3", "3:4"}
        val = v or "16:9"
        if val not in allowed:
            raise ValueError(f"Tỷ lệ khung hình không hợp lệ ({val}). Hỗ trợ: {', '.join(sorted(allowed))}.")
        return val


class SendToVideoPayload(_StrictBase):
    prompt: str = Field(..., min_length=1, max_length=20_000)
    aspect_ratio: str = Field(default="16:9")
    engine: Literal["muse", "veo"] = Field(default="muse")
    provider: str = Field(default="chrome")
    model: str = Field(default="")
    duration: int = Field(default=6, ge=1, le=60)
    reference_token: str = Field(default="")

    @field_validator("engine", mode="before")
    @classmethod
    def _norm_engine(cls, v: Any) -> str:
        raw = str(v or "muse").strip().lower()
        return raw if raw in ("muse", "veo") else "muse"


class MemorySearchPayload(_StrictBase):
    query: str = Field(..., min_length=1, max_length=500)
    scope: str = Field(default="")
    limit: int = Field(default=8, ge=1, le=50)


class MemoryUpsertPayload(_StrictBase):
    scope: Literal["character", "prompt", "scene"] = Field(default="prompt")
    key: str = Field(..., min_length=1, max_length=120)
    title: str = Field(default="", max_length=200)
    content: str = Field(..., min_length=1, max_length=20_000)
    tags: list[str] = Field(default_factory=list)


class PromptCheckPayload(_StrictBase):
    prompts: list[str] = Field(..., min_length=1, max_length=200)
    model: str = Field(default="muse")
    aspect: str = Field(default="16:9")


def parse_payload(schema_cls: type[_StrictBase], raw: dict[str, Any] | None) -> _StrictBase:
    """Validate incoming JSON dict with Pydantic v2 and raise friendly Vietnamese ValueError."""
    try:
        return schema_cls.model_validate(raw or {})
    except ValidationError as exc:
        parts = []
        for err in exc.errors()[:3]:
            loc = ".".join(str(x) for x in err.get("loc") or ())
            msg = str(err.get("msg") or "Dữ liệu không hợp lệ")
            parts.append(f"{loc}: {msg}" if loc else msg)
        raise ValueError("; ".join(parts) or "Dữ liệu yêu cầu không hợp lệ.") from exc
