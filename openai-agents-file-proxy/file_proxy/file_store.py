"""Local, quota-bound, atomic file persistence."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

from .config import FileProxyConfig
from .content_detector import extension_for_mime, infer_mime_type
from .errors import FileLimitExceeded


class LocalFileStore:
    def __init__(self, config: FileProxyConfig) -> None:
        self.config = config.normalized()
        self.root = self.config.storage_dir
        self.files_dir = self.root / "files"
        self.files_dir.mkdir(parents=True, exist_ok=True)

    def assert_file_size(self, size: int) -> None:
        if size > self.config.max_file_bytes:
            raise FileLimitExceeded(
                f"file is {size} bytes; limit is {self.config.max_file_bytes} bytes"
            )

    def assert_session_size(self, additional: int) -> None:
        current = sum(
            path.stat().st_size
            for path in self.files_dir.iterdir()
            if path.is_file() and not path.name.endswith(".tmp")
        )
        if current + additional > self.config.max_session_bytes:
            raise FileLimitExceeded(
                "session file quota exceeded; remove old artifacts or raise the configured quota"
            )

    def validate_input_path(self, path: str | Path) -> Path:
        resolved = Path(path).expanduser().resolve(strict=True)
        if not resolved.is_file():
            raise ValueError("input path is not a regular file")
        roots = self.config.allowed_input_roots
        if roots and not any(resolved.is_relative_to(root) for root in roots):
            raise PermissionError("input path is outside configured allowed roots")
        self.assert_file_size(resolved.stat().st_size)
        return resolved

    def read_path(self, path: str | Path) -> bytes:
        resolved = self.validate_input_path(path)
        data = resolved.read_bytes()
        self.assert_file_size(len(data))
        return data

    @staticmethod
    def sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def save_bytes(
        self,
        data: bytes,
        *,
        name: str = "file",
        mime_type: str | None = None,
    ) -> tuple[Path, str, str, str]:
        self.assert_file_size(len(data))
        mime = mime_type or infer_mime_type(data, name)
        digest = self.sha256(data)
        supplied_suffix = Path(name).suffix.lower()
        suffix = supplied_suffix or extension_for_mime(mime)
        stem = Path(name).stem
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:80] or "file"
        stored_name = f"{safe_stem}-{digest[:12]}{suffix}"
        destination = (self.files_dir / stored_name).resolve()
        if not destination.is_relative_to(self.files_dir.resolve()):
            raise ValueError("unsafe output path")
        if destination.exists():
            return destination, stored_name, mime, digest
        self.assert_session_size(len(data))

        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{safe_stem}-", suffix=".tmp", dir=self.files_dir
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if destination.exists():
                temporary.unlink(missing_ok=True)
            else:
                os.replace(temporary, destination)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            temporary.unlink(missing_ok=True)
            raise
        return destination, stored_name, mime, digest

    def write_registry(self, data: str) -> None:
        path = self.config.registry_path
        assert path is not None
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}-", suffix=".tmp", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            temporary.unlink(missing_ok=True)
            raise
