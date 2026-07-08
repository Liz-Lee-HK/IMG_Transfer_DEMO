#!/usr/bin/env python3.11
"""Claude Agent SDK hook-first demo entrypoint.

This file wires the pure hook logic to Claude Agent SDK. The exact SDK package
must be installed in the shared python3.11 environment:

    pip install claude-agent-sdk

The local simulation in `simulate_hook_flow.py` can be run without that package.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIR = Path(__file__).resolve().parent
DEEPAGENTS_DIR = ROOT / "deepagents-middleware"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(DEEPAGENTS_DIR))

from file_registry import FileRegistry  # noqa: E402
from hook_file_proxy import (  # noqa: E402
    claude_pre_tool_use_hook,
    claude_user_prompt_submit_hook,
)

OUTPUT_DIR = ROOT / "outputs" / PROJECT_DIR.name
VENV_PYTHON = os.getenv("PYTHON", "python3.11")


def build_registry() -> FileRegistry:
    registry = FileRegistry()
    sample = ROOT / "samples/test.png"
    if sample.exists():
        registry.register_path(sample, handle="@file:test_png")
    return registry


async def main() -> int:
    try:
        from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, query
    except ImportError:
        print(
            "缺少 claude_agent_sdk。请先在共享 python3.11 环境中安装 claude-agent-sdk，"
            "或运行 simulate_hook_flow.py 验证 hook-first 核心链路。",
            file=sys.stderr,
        )
        return 2

    registry = build_registry()
    OUTPUT_DIR.mkdir(exist_ok=True)

    async def user_prompt_submit(
        input_data: dict[str, Any], tool_use_id: str | None, context: Any
    ) -> dict[str, Any]:
        return claude_user_prompt_submit_hook(input_data, registry)

    async def pre_tool_use(
        input_data: dict[str, Any], tool_use_id: str | None, context: Any
    ) -> dict[str, Any]:
        return claude_pre_tool_use_hook(input_data, registry)

    options = ClaudeAgentOptions(
        mcp_servers={
            "imgconv": {
                "type": "stdio",
                "command": VENV_PYTHON,
                "args": [str(PROJECT_DIR / "imgconv_file_id_server.py")],
                "env": {
                    "MCP_FILE_ID_STORE_DIR": str(OUTPUT_DIR),
                },
            }
        },
        allowed_tools=[
            "mcp__imgconv__convert_format",
            "mcp__imgconv__resize_image",
            "mcp__imgconv__compress_image",
        ],
        disallowed_tools=["Bash", "Read", "Write", "Edit", "Glob", "Grep", "Task", "ReadMcpResourceTool"],
        system_prompt=(
            "你是图片处理助手。只能使用 imgconv MCP 工具处理图片。"
            "本轮可用文件会以 @file:... 引用出现。"
            "如果工具参数名包含 base64/bytes/binary/blob/content/data，"
            "不要传真实文件内容或 base64，直接传对应 @file:... 引用。"
            "工具结果会返回 output_file.file_id 和元信息，不会返回文件内容。"
            "最终只报告 file_id、文件名、大小等元信息。"
            "下载 URL 由应用后端根据 file_id 解析，不要尝试读取或解析文件内容。"
            "不要使用 Bash 或其他文件系统工具。"
        ),
        hooks={
            "UserPromptSubmit": [
                HookMatcher(matcher=None, hooks=[user_prompt_submit]),
            ],
            "PreToolUse": [
                HookMatcher(matcher="mcp__imgconv__*", hooks=[pre_tool_use]),
            ],
        },
        include_hook_events=True,
        max_turns=6,
    )

    prompt = "请把 test.png 转换成 jpeg 格式，并告诉我输出文件的 file_id、文件名和大小。"
    async for message in query(prompt=prompt, options=options):
        print_message(message)
    return 0


def _truncate(text: str, limit: int = 800) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}...<truncated {len(text) - limit} chars>"


def print_message(message: Any) -> None:
    """Print SDK stream messages without dumping huge tool payloads."""
    name = type(message).__name__

    if name == "AssistantMessage":
        for block in getattr(message, "content", []) or []:
            block_name = type(block).__name__
            if hasattr(block, "text"):
                print(_truncate(block.text))
            elif block_name == "ToolUseBlock":
                print(f"[tool_use] {block.name}: {_truncate(json.dumps(block.input, ensure_ascii=False), 300)}")
            else:
                print(f"[{block_name}]")
        return

    if name == "UserMessage":
        for block in getattr(message, "content", []) or []:
            if type(block).__name__ == "ToolResultBlock":
                content = getattr(block, "content", "")
                print(f"[tool_result] {_truncate(str(content), 500)}")
        return

    if name == "SystemMessage":
        subtype = getattr(message, "subtype", "")
        data = getattr(message, "data", None)
        if subtype and "hook" in subtype.lower():
            print(f"[hook] {subtype}: {_truncate(str(data), 500)}")
        return

    if name == "ResultMessage":
        print(f"[result] {getattr(message, 'subtype', '')} cost={getattr(message, 'total_cost_usd', None)}")
        return

    print(f"[{name}] {_truncate(str(message), 500)}")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
