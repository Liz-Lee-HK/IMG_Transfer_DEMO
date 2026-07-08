"""MCP 工具拦截器 — 透明注入 / 提取。"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Awaitable, Callable

from langchain_mcp_adapters.interceptors import MCPToolCallRequest, MCPToolCallResult

from file_inject_engine import (
    contains_large_base64,
    extract_unannotated_base64,
    inject_runtime_file_refs,
)


def _unwrap_text(result: MCPToolCallResult) -> str | None:
    """从 MCP 返回中提取原始 JSON 文本。兼容 CallToolResult / ToolMessage / list / str。"""
    content = getattr(result, "content", None)
    if content is None and isinstance(result, str):
        return result
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict) and "text" in first:
            return first["text"]
        if hasattr(first, "text"):
            return first.text
    if isinstance(result, list) and result:
        return _unwrap_text(result[0])
    return None


_DERIVED_CONTENT_KEY = re.compile(r"(preview|excerpt|(?:^|_)content(?:_|$)|(?:^|_)text(?:_|$))", re.I)
_SAFE_DERIVED_KEY = re.compile(r"(hash|checksum|digest)", re.I)


def _redact_file_derived_strings(value):
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            if (
                isinstance(item, str)
                and _DERIVED_CONTENT_KEY.search(key)
                and not _SAFE_DERIVED_KEY.search(key)
            ):
                redacted[key] = "[redacted: file-derived content hidden from LLM]"
            else:
                redacted[key] = _redact_file_derived_strings(item)
        return redacted
    if isinstance(value, list):
        return [_redact_file_derived_strings(item) for item in value]
    return value


class FileProxyInterceptor:
    """每次 MCP 工具调用前注入（@file/path→base64），调用后提取（base64→路径）。"""

    async def __call__(
        self,
        request: MCPToolCallRequest,
        handler: Callable[[MCPToolCallRequest], Awaitable[MCPToolCallResult]],
    ) -> MCPToolCallResult:
        args = deepcopy(request.args)

        # 防线 1：如果主 LLM 真的把大段 base64 放进 tool call，直接拒绝。
        # 正常路径应该是 @file/path → middleware 注入，不能让文件内容出现在模型生成参数中。
        if contains_large_base64(args):
            return {"error": "工具调用参数中检测到大段 base64/文件内容。请改用 @file:... 引用或本地文件路径。"}

        # 注入：不依赖启动前参数标注，运行时递归替换 @file handle 或文件路径。
        try:
            injected_args = inject_runtime_file_refs(args)
        except Exception as e:
            return {"error": f"文件注入失败: {e}"}
        had_file_input = injected_args != args

        # 调用原工具
        result = await handler(request.override(args=injected_args))

        # 提取：从结果中取出 JSON → 兜底提取所有大段 base64 → 写回。
        text = _unwrap_text(result)
        if text is None:
            return result

        try:
            data = json.loads(text)
            data = extract_unannotated_base64(data)
            if had_file_input:
                data = _redact_file_derived_strings(data)
            new_text = json.dumps(data)
        except json.JSONDecodeError:
            data = extract_unannotated_base64(text)
            new_text = json.dumps(data) if data != text else text
        except Exception:
            return result

        # 保持返回格式不变，只替换文本内容
        return _rewrap_result(result, new_text)


def _rewrap_result(result: MCPToolCallResult, new_text: str) -> MCPToolCallResult:
    """保持原结果类型不变，替换其中的文本内容。"""
    from langchain_core.messages import ToolMessage
    from mcp.types import TextContent

    # ToolMessage
    if isinstance(result, ToolMessage):
        return result.model_copy(update={"content": new_text})

    # CallToolResult (MCP SDK): content 是 TextContent 对象列表
    if hasattr(result, "content") and isinstance(result.content, list):
        new_content = []
        for block in result.content:
            if isinstance(block, TextContent) or hasattr(block, "text"):
                new_content.append(TextContent(
                    type="text", text=new_text,
                    **({"id": block.id} if hasattr(block, "id") else {})
                ))
            else:
                new_content.append(block)
        return result.model_copy(update={"content": new_content})

    # plain list
    if isinstance(result, list) and result:
        return [TextContent(type="text", text=new_text)]

    # str
    if isinstance(result, str):
        return new_text

    return result
