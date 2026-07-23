"""Recursively expand exact ``@file`` references immediately before MCP execution."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from .audit import AuditLog
from .codecs import encode_record
from .file_registry import FILE_REF_RE, FileRegistry
from .types import TransformStats


class ArgumentTransformer:
    """A schema-agnostic value transformer.

    Parameter names and tool schemas are deliberately ignored.  The only
    signal is an exact registered reference such as
    ``@file:demo:abc?as=base64``.
    """

    def __init__(self, registry: FileRegistry, audit: AuditLog) -> None:
        self.registry = registry
        self.audit = audit

    def transform(
        self,
        arguments: dict[str, Any],
        *,
        server_name: str | None = None,
        tool_name: str | None = None,
    ) -> tuple[dict[str, Any], TransformStats]:
        stats = TransformStats()
        transformed = self._walk(deepcopy(arguments), stats)
        self.audit.record(
            phase="input",
            action="expanded",
            server_name=server_name,
            tool_name=tool_name,
            refs=stats.refs,
            bytes_count=stats.bytes_transferred,
        )
        return transformed, stats

    def _walk(self, value: Any, stats: TransformStats) -> Any:
        if isinstance(value, dict):
            return {key: self._walk(child, stats) for key, child in value.items()}
        if isinstance(value, list):
            return [self._walk(child, stats) for child in value]
        if not isinstance(value, str):
            return value

        match = FILE_REF_RE.fullmatch(value.strip())
        if match:
            record = self.registry.get(value)
            encoding = self.registry.encoding(value)
            expanded, byte_count = encode_record(record, encoding)
            stats.refs.append(record.ref)
            stats.bytes_transferred += byte_count
            return expanded

        # Some MCP tools accept a JSON document as one string argument.  Refs
        # inside it are still exact values, so recursively expand them too.
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                return value
            transformed = self._walk(parsed, stats)
            if transformed != parsed:
                return json.dumps(transformed, ensure_ascii=False, separators=(",", ":"))
        return value


# Backward-compatible import name for the first prototype.
InputTransformer = ArgumentTransformer
