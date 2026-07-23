"""Detect and externalize file-like MCP output before the next model call."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from mcp.types import (
    AudioContent,
    BlobResourceContents,
    CallToolResult,
    EmbeddedResource,
    ImageContent,
    TextContent,
    TextResourceContents,
)

from .audit import AuditLog
from .config import FileProxyConfig
from .content_detector import decode_file_payload, infer_mime_type, try_parse_json
from .errors import FileExternalizationError
from .file_registry import FileRegistry
from .types import TransformStats


class OutputTransformer:
    """A fixed, tool-independent output pipeline.

    Detection order is native MCP binary content, JSON recursion, data URI or
    canonical base64, existing absolute local path, then the long-text
    threshold.  No tool name, output field name, schema, or LLM classifier is
    involved.
    """

    def __init__(
        self, registry: FileRegistry, config: FileProxyConfig, audit: AuditLog
    ) -> None:
        self.registry = registry
        self.config = config
        self.audit = audit

    def transform(
        self,
        result: CallToolResult,
        *,
        server_name: str | None = None,
        tool_name: str = "tool-output",
    ) -> tuple[CallToolResult, TransformStats]:
        stats = TransformStats()
        try:
            transformed = result.model_copy(deep=True)
            transformed.content = [
                self._content_item(item, tool_name, stats)
                for item in transformed.content
            ]
            if transformed.structuredContent is not None:
                structured = self._walk(
                    deepcopy(transformed.structuredContent),
                    name=f"{tool_name}.json",
                    stats=stats,
                )
                serialized = json.dumps(
                    structured, ensure_ascii=False, separators=(",", ":")
                )
                if len(serialized.encode("utf-8")) >= self.config.long_text_threshold:
                    structured = self._externalize_bytes(
                        serialized.encode("utf-8"),
                        name=f"{tool_name}.json",
                        mime_type="application/json",
                        stats=stats,
                    )
                transformed.structuredContent = structured

            meta = getattr(transformed, "meta", None)
            if meta is not None:
                transformed.meta = self._walk(
                    deepcopy(meta), name=f"{tool_name}-meta.json", stats=stats
                )

            self.audit.record(
                phase="output",
                action="externalized",
                server_name=server_name,
                tool_name=tool_name,
                refs=stats.refs,
                bytes_count=stats.bytes_transferred,
            )
            return transformed, stats
        except Exception as error:
            self.audit.record(
                phase="output",
                action="failed",
                server_name=server_name,
                tool_name=tool_name,
                error_code="externalization_failed",
            )
            if isinstance(error, FileExternalizationError):
                raise
            raise FileExternalizationError(
                "tool output could not be externalized safely"
            ) from error

    def externalize_value(
        self, value: Any, *, name: str = "content"
    ) -> tuple[Any, TransformStats]:
        """Apply the same pipeline to a value outside ``CallToolResult``."""

        stats = TransformStats()
        if isinstance(value, bytes):
            safe = self._externalize_bytes(
                value, name=name, mime_type=None, stats=stats
            )
        else:
            safe = self._walk(deepcopy(value), name=name, stats=stats)
        return safe, stats

    def _content_item(
        self, item: Any, tool_name: str, stats: TransformStats
    ) -> Any:
        if isinstance(item, (ImageContent, AudioContent)):
            decoded = decode_file_payload(
                item.data, min_chars=1, min_bytes=1, allow_text=True
            )
            if decoded is None:
                raise FileExternalizationError("native media content is not valid base64")
            return self._descriptor_content(
                decoded.bytes_value,
                name=f"{tool_name}{decoded.extension}",
                mime_type=item.mimeType,
                stats=stats,
            )

        if isinstance(item, EmbeddedResource):
            resource = item.resource
            if isinstance(resource, BlobResourceContents):
                decoded = decode_file_payload(
                    resource.blob, min_chars=1, min_bytes=1, allow_text=True
                )
                if decoded is None:
                    raise FileExternalizationError("embedded blob is not valid base64")
                return self._descriptor_content(
                    decoded.bytes_value,
                    name=Path(str(resource.uri)).name or f"{tool_name}.bin",
                    mime_type=resource.mimeType or decoded.mime_type,
                    stats=stats,
                )
            if isinstance(resource, TextResourceContents):
                safe = self._text(resource.text, f"{tool_name}.txt", stats)
                return TextContent(type="text", text=safe)
            return item

        if isinstance(item, TextContent):
            return item.model_copy(
                update={"text": self._text(item.text, f"{tool_name}.txt", stats)}
            )
        return item

    def _text(self, text: str, name: str, stats: TransformStats) -> str:
        parsed = try_parse_json(text)
        if parsed is not None:
            safe = self._walk(parsed, name=name.removesuffix(".txt") + ".json", stats=stats)
            rendered = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
            if len(rendered.encode("utf-8")) >= self.config.long_text_threshold:
                safe = self._externalize_bytes(
                    rendered.encode("utf-8"),
                    name=name.removesuffix(".txt") + ".json",
                    mime_type="application/json",
                    stats=stats,
                )
                rendered = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
            return rendered

        safe = self._walk(text, name=name, stats=stats)
        if isinstance(safe, str):
            return safe
        return json.dumps(safe, ensure_ascii=False, separators=(",", ":"))

    def _walk(self, value: Any, *, name: str, stats: TransformStats) -> Any:
        if isinstance(value, dict):
            return {
                key: self._walk(child, name=f"{key}", stats=stats)
                for key, child in value.items()
            }
        if isinstance(value, list):
            return [
                self._walk(child, name=f"{name}-{index}", stats=stats)
                for index, child in enumerate(value)
            ]
        if isinstance(value, bytes):
            return self._externalize_bytes(
                value, name=name, mime_type=None, stats=stats
            )
        if not isinstance(value, str):
            return value

        parsed = try_parse_json(value)
        if parsed is not None:
            safe = self._walk(parsed, name=name, stats=stats)
            return json.dumps(safe, ensure_ascii=False, separators=(",", ":"))

        decoded = decode_file_payload(
            value,
            min_chars=self.config.min_base64_chars,
            min_bytes=self.config.min_decoded_bytes,
            allow_text=True,
        )
        if decoded is not None:
            return self._externalize_bytes(
                decoded.bytes_value,
                name=f"{Path(name).stem}{decoded.extension}",
                mime_type=decoded.mime_type,
                stats=stats,
            )

        candidate = Path(value).expanduser()
        if candidate.is_absolute():
            try:
                if candidate.is_file():
                    record = self.registry.register_path(
                        candidate, source="tool-output"
                    )
                    return self._record_descriptor(record, stats)
            except (OSError, ValueError):
                pass

        if len(value.encode("utf-8")) >= self.config.long_text_threshold:
            return self._externalize_bytes(
                value.encode("utf-8"),
                name=Path(name).stem + ".txt",
                mime_type="text/plain",
                stats=stats,
            )
        return value

    def _externalize_bytes(
        self,
        data: bytes,
        *,
        name: str,
        mime_type: str | None,
        stats: TransformStats,
    ) -> dict[str, Any]:
        record = self.registry.register_bytes(
            data,
            name=name,
            mime_type=mime_type or infer_mime_type(data, name),
            source="tool-output",
        )
        return self._record_descriptor(record, stats)

    def _record_descriptor(
        self, record: Any, stats: TransformStats
    ) -> dict[str, Any]:
        stats.refs.append(record.ref)
        stats.bytes_transferred += record.size
        stats.externalized += 1
        return {"file": self.registry.descriptor(record).to_dict()}

    def _descriptor_content(
        self,
        data: bytes,
        *,
        name: str,
        mime_type: str,
        stats: TransformStats,
    ) -> TextContent:
        descriptor = self._externalize_bytes(
            data, name=name, mime_type=mime_type, stats=stats
        )
        return TextContent(
            type="text",
            text=json.dumps(descriptor, ensure_ascii=False, separators=(",", ":")),
        )
