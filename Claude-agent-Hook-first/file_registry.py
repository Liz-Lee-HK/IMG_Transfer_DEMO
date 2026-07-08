"""Short file-handle registry for the Claude hook-first demo."""

from __future__ import annotations

import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class FileRecord:
    handle: str
    path: Path
    original_name: str
    mime_type: str
    size: int


class FileRegistry:
    """Maps short handles visible to the LLM to local files hidden from it."""

    def __init__(self) -> None:
        self._records: dict[str, FileRecord] = {}

    def register_path(self, path: str | Path, *, handle: str | None = None) -> FileRecord:
        file_path = Path(path).expanduser().resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"file does not exist: {file_path}")
        if not file_path.is_file():
            raise ValueError(f"not a file: {file_path}")

        if handle is None:
            stem = re.sub(r"[^A-Za-z0-9_]+", "_", file_path.stem).strip("_") or "file"
            handle = f"@file:{stem}"
        if not handle.startswith("@file:"):
            handle = f"@file:{handle}"

        mime_type, _ = mimetypes.guess_type(str(file_path))
        record = FileRecord(
            handle=handle,
            path=file_path,
            original_name=file_path.name,
            mime_type=mime_type or "application/octet-stream",
            size=file_path.stat().st_size,
        )
        self._records[record.handle] = record
        return record

    def get(self, handle: str) -> FileRecord:
        return self._records[handle]

    def has(self, handle: str) -> bool:
        return handle in self._records

    def records(self) -> Iterable[FileRecord]:
        return self._records.values()

    def prompt_context(self) -> str:
        if not self._records:
            return ""
        lines = [
            "本轮可用文件如下。不要把文件内容或 base64 放进工具调用；",
            "如果 MCP 工具参数要求 base64、bytes、binary、blob、file content、image data、pdf data 等文件内容，",
            "请直接把对应的 @file:... 引用作为该参数值传入。",
            "",
            "可用文件：",
        ]
        for record in self._records.values():
            lines.append(
                f"- {record.handle}: {record.original_name}, {record.mime_type}, {record.size} bytes"
            )
        return "\n".join(lines)
