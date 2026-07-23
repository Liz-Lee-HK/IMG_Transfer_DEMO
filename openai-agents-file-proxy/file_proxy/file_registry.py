"""Session-scoped opaque file reference registry."""

from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .content_detector import infer_mime_type
from .errors import CrossSessionReference, UnknownFileReference
from .file_store import LocalFileStore
from .types import FileRecord, FileSource, PublicFileDescriptor

FILE_REF_RE = re.compile(
    r"^(?P<base>@file:(?P<session>[A-Za-z0-9_-]+):"
    r"(?P<token>[A-Za-z0-9._-]+))"
    r"(?:\?as=(?P<encoding>base64|data-uri|utf8|local-path))?$"
)


class FileRegistry:
    def __init__(
        self,
        store: LocalFileStore,
        *,
        session_id: str | None = None,
        persist: bool = True,
    ) -> None:
        self.store = store
        raw_session = session_id or uuid4().hex
        self.session_id = re.sub(r"[^A-Za-z0-9_-]+", "_", raw_session)[:32]
        self.persist_enabled = persist
        self._by_ref: dict[str, FileRecord] = {}
        self._by_hash: dict[str, FileRecord] = {}
        self._lock = RLock()
        if persist:
            self.load()

    def register_path(
        self, path: str | Path, *, source: FileSource = "input"
    ) -> FileRecord:
        if source == "tool-output":
            resolved = Path(path).expanduser().resolve(strict=True)
            if not resolved.is_file():
                raise ValueError("tool output path is not a regular file")
            self.store.assert_file_size(resolved.stat().st_size)
        else:
            resolved = self.store.validate_input_path(path)
        data = resolved.read_bytes()
        return self.register_bytes(
            data,
            name=resolved.name,
            mime_type=infer_mime_type(data, resolved.name),
            source=source,
        )

    def register_bytes(
        self,
        data: bytes,
        *,
        name: str = "file",
        mime_type: str | None = None,
        source: FileSource = "tool-output",
    ) -> FileRecord:
        digest = self.store.sha256(data)
        with self._lock:
            duplicate = self._by_hash.get(digest)
            if duplicate:
                return duplicate
            path, stored_name, mime, digest = self.store.save_bytes(
                data, name=name, mime_type=mime_type
            )
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name)[:32] or "file"
            ref = (
                f"@file:{self.session_id}:"
                f"{safe_name}_{digest[:8]}_{secrets.token_hex(3)}"
            )
            record = FileRecord(
                ref=ref,
                path=path,
                name=stored_name,
                mime_type=mime,
                size=len(data),
                sha256=digest,
                source=source,
                session_id=self.session_id,
                created_at=datetime.now(UTC).isoformat(),
            )
            self._by_ref[ref] = record
            self._by_hash[digest] = record
            self.persist()
            return record

    def get(self, ref: str) -> FileRecord:
        match = FILE_REF_RE.fullmatch(ref.strip())
        if not match:
            raise UnknownFileReference("invalid or unknown file reference")
        if match.group("session") != self.session_id:
            raise CrossSessionReference("file reference belongs to another session")
        with self._lock:
            record = self._by_ref.get(match.group("base"))
        if record is None:
            raise UnknownFileReference("file reference is not registered")
        return record

    def find_by_hash(self, digest: str) -> FileRecord | None:
        with self._lock:
            return self._by_hash.get(digest)

    def find_by_path(self, path: str) -> FileRecord | None:
        try:
            resolved = Path(path).expanduser().resolve()
        except OSError:
            return None
        with self._lock:
            return next(
                (record for record in self._by_ref.values() if record.path == resolved),
                None,
            )

    def descriptor(self, record: FileRecord) -> PublicFileDescriptor:
        return PublicFileDescriptor(
            ref=self.with_encoding(record.ref, "base64"),
            name=record.name,
            mime_type=record.mime_type,
            size=record.size,
            sha256=record.sha256,
        )

    def list(self) -> list[FileRecord]:
        with self._lock:
            return sorted(self._by_ref.values(), key=lambda item: item.created_at)

    def resolve_ref(self, ref: str) -> Path:
        return self.get(ref).path

    @staticmethod
    def with_encoding(ref: str, encoding: str) -> str:
        match = FILE_REF_RE.fullmatch(ref.strip())
        if not match:
            raise UnknownFileReference("invalid or unknown file reference")
        if encoding not in {"base64", "data-uri", "utf8", "local-path"}:
            raise ValueError(f"unsupported file encoding: {encoding}")
        return f"{match.group('base')}?as={encoding}"

    @staticmethod
    def encoding(ref: str) -> str:
        match = FILE_REF_RE.fullmatch(ref.strip())
        if not match:
            raise UnknownFileReference("invalid or unknown file reference")
        return match.group("encoding") or "base64"

    def persist(self) -> None:
        if not self.persist_enabled:
            return
        with self._lock:
            payload = {
                "session_id": self.session_id,
                "files": [record.to_json() for record in self._by_ref.values()],
            }
        self.store.write_registry(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    def load(self) -> None:
        path = self.store.config.registry_path
        if path is None or not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if payload.get("session_id") != self.session_id:
            return
        for raw in payload.get("files", []):
            try:
                record = FileRecord(
                    ref=raw["ref"],
                    path=Path(raw["path"]).resolve(),
                    name=raw["name"],
                    mime_type=raw["mime_type"],
                    size=int(raw["size"]),
                    sha256=raw["sha256"],
                    source="restored",
                    session_id=raw["session_id"],
                    created_at=raw["created_at"],
                )
            except (KeyError, TypeError, ValueError):
                continue
            if record.session_id != self.session_id or not record.path.is_file():
                continue
            self._by_ref[record.ref] = record
            self._by_hash[record.sha256] = record
