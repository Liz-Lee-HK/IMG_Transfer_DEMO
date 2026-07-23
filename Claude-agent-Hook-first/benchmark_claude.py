#!/usr/bin/env python3.11
"""Claude Agent SDK benchmark: real model + real MCP tool, PNG-to-JPEG task.

Records token usage, timing, and byte sizes. Never writes file payloads to the report.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIR = Path(__file__).resolve().parent

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, query  # noqa: E402

from file_registry import FileRegistry  # noqa: E402
from hook_file_proxy import (  # noqa: E402
    claude_pre_tool_use_hook,
    claude_user_prompt_submit_hook,
)

OUTPUT_DIR = ROOT / "outputs" / PROJECT_DIR.name
REPORT_PATH = OUTPUT_DIR / "benchmark_claude.json"
SAMPLE_PATH = ROOT / "samples" / "test.png"
VENV_PYTHON = os.getenv("PYTHON", "python3.11")

API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
BASE_URL = os.getenv("ANTHROPIC_BASE_URL", "").strip()
MODEL = os.getenv("ANTHROPIC_MODEL", "deepseek-v4-pro").strip()


def build_registry() -> FileRegistry:
    registry = FileRegistry()
    if SAMPLE_PATH.exists():
        registry.register_path(SAMPLE_PATH, handle="@file:test_png")
    return registry


async def main() -> int:
    registry = build_registry()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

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
        model=MODEL,
        env={
            "ANTHROPIC_API_KEY": API_KEY,
            "ANTHROPIC_BASE_URL": BASE_URL,
        },
        system_prompt=(
            "你是图片处理助手。只能使用 imgconv MCP 工具处理图片。"
            "本轮可用文件会以 @file:... 引用出现。"
            "如果工具参数名包含 base64/bytes/binary/blob/content/data，"
            "不要传真实文件内容或 base64，直接传对应 @file:... 引用。"
            "工具结果会返回 output_file.file_id 和元信息，不会返回文件内容。"
            "最终只报告 file_id、文件名、大小等元信息。"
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

    total_result: dict[str, Any] | None = None
    tool_call_count = 0
    tool_result_count = 0
    start_time = time.perf_counter()

    async for message in query(prompt=prompt, options=options):
        name = type(message).__name__

        if name == "AssistantMessage":
            for block in getattr(message, "content", []) or []:
                if type(block).__name__ == "ToolUseBlock":
                    tool_call_count += 1
        elif name == "UserMessage":
            for block in getattr(message, "content", []) or []:
                if type(block).__name__ == "ToolResultBlock":
                    tool_result_count += 1
        elif name == "ResultMessage":
            total_result = {
                "subtype": getattr(message, "subtype", ""),
                "duration_ms": getattr(message, "duration_ms", 0),
                "duration_api_ms": getattr(message, "duration_api_ms", 0),
                "num_turns": getattr(message, "num_turns", 0),
                "total_cost_usd": getattr(message, "total_cost_usd", None),
                "usage": getattr(message, "usage", None),
                "model_usage": getattr(message, "model_usage", None),
                "stop_reason": getattr(message, "stop_reason", None),
                "session_id": getattr(message, "session_id", None),
            }

    elapsed = time.perf_counter() - start_time

    sample_bytes = SAMPLE_PATH.stat().st_size

    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "harness": "Claude Agent SDK (Hook-first)",
        "model": MODEL,
        "base_url": BASE_URL,
        "task": "PNG to JPEG conversion",
        "sample": {
            "path": str(SAMPLE_PATH),
            "bytes": sample_bytes,
        },
        "timing": {
            "wall_clock_seconds": round(elapsed, 6),
            "sdk_duration_ms": total_result["duration_ms"] if total_result else None,
            "api_duration_ms": total_result["duration_api_ms"] if total_result else None,
        },
        "tool_calls": {
            "llm_generated": tool_call_count,
            "tool_results": tool_result_count,
        },
        "num_turns": total_result["num_turns"] if total_result else 0,
        "total_cost_usd": total_result["total_cost_usd"] if total_result else None,
        "usage": total_result["usage"] if total_result else None,
        "model_usage": total_result["model_usage"] if total_result else None,
        "stop_reason": total_result["stop_reason"] if total_result else None,
        "success": total_result is not None and total_result.get("stop_reason") == "end_turn",
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
