"""Data contracts that keep internal paths separate from model-visible metadata."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

FileEncoding = Literal["base64", "data-uri", "utf8", "local-path"]
FileSource = Literal["input", "attachment", "tool-output", "restored"]


@dataclass(frozen=True)
class FileRecord:
    ref: str
    path: Path
    name: str
    mime_type: str
    size: int
    sha256: str
    source: FileSource
    session_id: str
    created_at: str

    def to_json(self) -> dict[str, Any]:
        value = asdict(self)
        value["path"] = str(self.path)
        return value


@dataclass(frozen=True)
class PublicFileDescriptor:
    ref: str
    name: str
    mime_type: str
    size: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TransformStats:
    refs: list[str] = field(default_factory=list)
    bytes_transferred: int = 0
    externalized: int = 0
    redactions: int = 0


@dataclass(frozen=True)
class AuditEntry:
    timestamp: str
    phase: str
    action: str
    server_name: str | None = None
    tool_name: str | None = None
    refs: tuple[str, ...] = ()
    bytes_count: int = 0
    error_code: str | None = None
