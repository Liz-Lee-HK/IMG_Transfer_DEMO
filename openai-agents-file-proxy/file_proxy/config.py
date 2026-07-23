"""Small configuration surface for the local demo."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FileProxyConfig:
    storage_dir: Path
    registry_path: Path | None = None
    max_file_bytes: int = 64 * 1024 * 1024
    max_session_bytes: int = 512 * 1024 * 1024
    min_base64_chars: int = 256
    min_decoded_bytes: int = 128
    long_text_threshold: int = 16 * 1024
    prompt_max_files: int = 30
    prompt_max_chars: int = 8000
    allowed_input_roots: tuple[Path, ...] = ()

    def normalized(self) -> "FileProxyConfig":
        storage = Path(self.storage_dir).expanduser().resolve()
        registry = (
            Path(self.registry_path).expanduser().resolve()
            if self.registry_path
            else storage / "registry.json"
        )
        roots = tuple(
            Path(path).expanduser().resolve() for path in self.allowed_input_roots
        )
        return FileProxyConfig(
            storage_dir=storage,
            registry_path=registry,
            max_file_bytes=self.max_file_bytes,
            max_session_bytes=self.max_session_bytes,
            min_base64_chars=self.min_base64_chars,
            min_decoded_bytes=self.min_decoded_bytes,
            long_text_threshold=self.long_text_threshold,
            prompt_max_files=self.prompt_max_files,
            prompt_max_chars=self.prompt_max_chars,
            allowed_input_roots=roots,
        )

    @classmethod
    def from_env(
        cls,
        base_dir: str | Path = ".",
    ) -> "FileProxyConfig":
        base = Path(base_dir).expanduser().resolve()
        storage_raw = os.getenv(
            "FILE_PROXY_STORAGE_DIR", "outputs/openai-agents-file-proxy"
        )
        storage = Path(storage_raw)
        if not storage.is_absolute():
            storage = base / storage
        return cls(
            storage_dir=storage,
            max_file_bytes=int(
                os.getenv("FILE_PROXY_MAX_FILE_BYTES", str(64 * 1024 * 1024))
            ),
            max_session_bytes=int(
                os.getenv("FILE_PROXY_MAX_SESSION_BYTES", str(512 * 1024 * 1024))
            ),
            long_text_threshold=int(
                os.getenv("FILE_PROXY_LONG_TEXT_THRESHOLD", str(16 * 1024))
            ),
        ).normalized()
