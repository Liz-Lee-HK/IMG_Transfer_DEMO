"""Final model-input filter for payloads missed by the MCP call boundary."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from typing import Any

from agents.run_config import CallModelData, ModelInputData

from .audit import AuditLog
from .file_registry import FileRegistry
from .output_transform import OutputTransformer


class ModelContextGuard:
    def __init__(
        self,
        registry: FileRegistry,
        output_transformer: OutputTransformer,
        audit: AuditLog,
    ) -> None:
        self.registry = registry
        self.output_transformer = output_transformer
        self.audit = audit

    async def __call__(self, data: CallModelData[Any]) -> ModelInputData:
        safe_input = self.sanitize(deepcopy(data.model_data.input))
        safe_instructions = self.sanitize(data.model_data.instructions)
        if safe_instructions is not None and not isinstance(safe_instructions, str):
            safe_instructions = json.dumps(
                safe_instructions, ensure_ascii=False, separators=(",", ":")
            )
        return replace(
            data.model_data,
            input=safe_input,
            instructions=safe_instructions,
        )

    def sanitize(self, value: Any) -> Any:
        """Run the fixed output pipeline, then hide registered paths in prose."""

        safe, stats = self.output_transformer.externalize_value(
            deepcopy(value), name="model-input"
        )
        safe = self._hide_registered_paths(safe)
        if stats.externalized:
            self.audit.record(
                phase="model-input",
                action="externalized",
                refs=stats.refs,
                bytes_count=stats.bytes_transferred,
            )
        return safe

    def _hide_registered_paths(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: self._hide_registered_paths(child)
                for key, child in value.items()
            }
        if isinstance(value, list):
            return [self._hide_registered_paths(child) for child in value]
        if not isinstance(value, str):
            return value
        for record in self.registry.list():
            value = value.replace(str(record.path), record.ref)
        return value
