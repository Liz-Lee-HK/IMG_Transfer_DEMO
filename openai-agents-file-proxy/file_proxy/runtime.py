"""Session owner and public integration surface."""

from __future__ import annotations

import inspect
import re
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from agents import RunConfig
from agents.run_config import CallModelData

from .audit import AuditLog
from .config import FileProxyConfig
from .context_guard import ModelContextGuard
from .file_registry import FileRegistry
from .file_store import LocalFileStore
from .input_transform import ArgumentTransformer
from .mcp_server_proxy import FileProxyMCPServer
from .output_transform import OutputTransformer
from .prompt_context import build_prompt_context


class FileProxyRuntime:
    def __init__(
        self,
        config: FileProxyConfig,
        *,
        session_id: str | None = None,
        persist: bool = True,
    ) -> None:
        safe_session = re.sub(
            r"[^A-Za-z0-9_-]+", "_", session_id or uuid4().hex
        )[:32]
        base = config.normalized()
        session_root = base.storage_dir / safe_session
        self.config = replace(
            base,
            storage_dir=session_root,
            registry_path=session_root / "registry.json",
        ).normalized()
        self.audit = AuditLog()
        self.store = LocalFileStore(self.config)
        self.registry = FileRegistry(
            self.store, session_id=safe_session, persist=persist
        )
        self.argument_transformer = ArgumentTransformer(self.registry, self.audit)
        self.input_transformer = self.argument_transformer
        self.output_transformer = OutputTransformer(
            self.registry, self.config, self.audit
        )
        self.context_guard = ModelContextGuard(
            self.registry, self.output_transformer, self.audit
        )

    @property
    def session_id(self) -> str:
        return self.registry.session_id

    def register_input(self, path: str | Path) -> dict[str, Any]:
        record = self.registry.register_path(path, source="input")
        self.audit.record(
            phase="registry",
            action="registered-input",
            refs=[record.ref],
            bytes_count=record.size,
        )
        return self.registry.descriptor(record).to_dict()

    register_path = register_input

    def register_bytes(
        self,
        data: bytes,
        *,
        name: str = "file",
        mime_type: str | None = None,
    ) -> dict[str, Any]:
        record = self.registry.register_bytes(
            data, name=name, mime_type=mime_type, source="input"
        )
        self.audit.record(
            phase="registry",
            action="registered-input",
            refs=[record.ref],
            bytes_count=record.size,
        )
        return self.registry.descriptor(record).to_dict()

    def resolve(self, ref: str) -> Path:
        return self.registry.resolve_ref(ref)

    resolve_ref = resolve

    def protect_server(self, server: Any) -> FileProxyMCPServer:
        if isinstance(server, FileProxyMCPServer):
            if server.runtime is not self:
                raise ValueError("MCP server is already bound to another file-proxy runtime")
            return server
        return FileProxyMCPServer(server, self)

    def protect_servers(self, servers: list[Any]) -> list[FileProxyMCPServer]:
        return [self.protect_server(server) for server in servers]

    def prompt_context(self) -> str:
        return build_prompt_context(self.registry, self.config)

    def run_config(self, base: RunConfig | None = None) -> RunConfig:
        current = base or RunConfig()
        previous = current.call_model_input_filter

        async def combined(data: CallModelData[Any]):
            if previous is not None:
                model_data = previous(data)
                if inspect.isawaitable(model_data):
                    model_data = await model_data
                data = CallModelData(
                    model_data=model_data,
                    agent=data.agent,
                    context=data.context,
                )
            return await self.context_guard(data)

        return replace(
            current,
            call_model_input_filter=combined,
            trace_include_sensitive_data=False,
        )
