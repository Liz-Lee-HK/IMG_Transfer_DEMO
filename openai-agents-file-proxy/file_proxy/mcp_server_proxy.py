"""Transparent MCPServer decorator with file handling around ``call_tool``."""

from __future__ import annotations

from typing import Any

from agents.mcp import MCPServer
from mcp.types import (
    BlobResourceContents,
    CallToolResult,
    EmbeddedResource,
    GetPromptResult,
    PromptMessage,
    ReadResourceResult,
    TextContent,
    TextResourceContents,
)

from .errors import FileProxyError
from .types import TransformStats


class FileProxyMCPServer(MCPServer):
    """Wrap any local MCP server without changing its advertised tools."""

    def __init__(self, inner: MCPServer, runtime: Any) -> None:
        super().__init__(
            use_structured_content=inner.use_structured_content,
            require_approval=inner._needs_approval_policy,
            failure_error_function=inner._failure_error_function,
            tool_meta_resolver=inner.tool_meta_resolver,
            custom_data_extractor=inner.custom_data_extractor,
        )
        self.inner = inner
        self.runtime = runtime

    @property
    def name(self) -> str:
        return self.inner.name

    async def connect(self) -> None:
        await self.inner.connect()

    async def cleanup(self) -> None:
        await self.inner.cleanup()

    async def __aenter__(self) -> "FileProxyMCPServer":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.cleanup()

    async def list_tools(self, run_context: Any = None, agent: Any = None) -> list[Any]:
        # Important: no schema analysis, projection, copy, or extra model call.
        return await self.inner.list_tools(run_context, agent)

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None,
        meta: dict[str, Any] | None = None,
    ) -> CallToolResult:
        try:
            expanded, _ = self.runtime.argument_transformer.transform(
                arguments or {},
                server_name=self.name,
                tool_name=tool_name,
            )
            raw_result = await self.inner.call_tool(tool_name, expanded, meta)
            safe_result, _ = self.runtime.output_transformer.transform(
                raw_result,
                server_name=self.name,
                tool_name=tool_name,
            )
            return safe_result
        except FileProxyError:
            raise
        except Exception as error:
            raise FileProxyError("inner MCP tool execution failed safely") from error

    async def list_prompts(self) -> Any:
        return await self.inner.list_prompts()

    async def get_prompt(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> GetPromptResult:
        result = await self.inner.get_prompt(name, arguments)
        messages: list[PromptMessage] = []
        for message in result.messages:
            wrapped = CallToolResult(content=[message.content])
            safe, _ = self.runtime.output_transformer.transform(
                wrapped, server_name=self.name, tool_name=f"prompt-{name}"
            )
            messages.append(message.model_copy(update={"content": safe.content[0]}))
        return result.model_copy(update={"messages": messages})

    async def list_resources(self, cursor: str | None = None) -> Any:
        return await self.inner.list_resources(cursor)

    async def list_resource_templates(self, cursor: str | None = None) -> Any:
        return await self.inner.list_resource_templates(cursor)

    async def read_resource(self, uri: str) -> ReadResourceResult:
        result = await self.inner.read_resource(uri)
        safe_contents = []
        for content in result.contents:
            if isinstance(content, BlobResourceContents):
                wrapped = CallToolResult(
                    content=[EmbeddedResource(type="resource", resource=content)]
                )
                safe, _ = self.runtime.output_transformer.transform(
                    wrapped, server_name=self.name, tool_name="resource"
                )
                item = safe.content[0]
                if isinstance(item, TextContent):
                    safe_contents.append(
                        TextResourceContents(
                            uri=content.uri,
                            mimeType="application/json",
                            text=item.text,
                            _meta=getattr(content, "meta", None),
                        )
                    )
                else:
                    safe_contents.append(content)
            else:
                safe_text = self.runtime.context_guard.sanitize(content.text)
                if not isinstance(safe_text, str):
                    import json

                    safe_text = json.dumps(
                        safe_text, ensure_ascii=False, separators=(",", ":")
                    )
                safe_contents.append(content.model_copy(update={"text": safe_text}))
        return result.model_copy(update={"contents": safe_contents})

    def invalidate_tools_cache(self) -> None:
        invalidate = getattr(self.inner, "invalidate_tools_cache", None)
        if callable(invalidate):
            invalidate()
