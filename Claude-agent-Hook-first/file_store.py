"""Tiny local file-id store used by the Claude hook-first demo.

In a web deployment, this role would usually be handled by the application
backend or object storage. The LLM should receive file IDs and metadata only;
the UI/backend resolves IDs to download URLs outside the LLM context.
"""

from __future__ import annotations

import json
import mimetypes
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4


@dataclass
class StoredFile:
    file_id: str
    filename: str
    path: str
    mime_type: str
    size: int
    download_url: str


class LocalFileStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.files_dir = self.root / "files"
        self.index_path = self.root / "file_index.json"
        self.files_dir.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, data: bytes, *, suffix: str, filename_prefix: str = "output") -> StoredFile:
        file_id = f"file_{uuid4().hex[:12]}"
        clean_suffix = suffix if suffix.startswith(".") else f".{suffix}"
        filename = f"{filename_prefix}_{file_id}{clean_suffix}"
        path = self.files_dir / filename
        path.write_bytes(data)

        mime_type, _ = mimetypes.guess_type(filename)
        stored = StoredFile(
            file_id=file_id,
            filename=filename,
            path=str(path),
            mime_type=mime_type or "application/octet-stream",
            size=len(data),
            download_url=f"/api/files/{file_id}/download",
        )
        self._upsert(stored)
        return stored

    def resolve(self, file_id: str) -> StoredFile:
        index = self._read_index()
        if file_id not in index:
            raise KeyError(f"unknown file_id: {file_id}")
        return StoredFile(**index[file_id])

    def _read_index(self) -> dict[str, dict]:
        if not self.index_path.exists():
            return {}
        return json.loads(self.index_path.read_text(encoding="utf-8"))

    def _upsert(self, stored: StoredFile) -> None:
        index = self._read_index()
        index[stored.file_id] = asdict(stored)
        self.index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
