#!/usr/bin/env python3.11
"""Local verification for the Claude hook-first file proxy flow.

This simulation uses the same hook logic as the Claude SDK integration but
does not require the `claude-agent-sdk` package. It models what should happen
when Claude calls a real MCP image tool with a short file handle.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIR = Path(__file__).resolve().parent
DEEPAGENTS_DIR = ROOT / "deepagents-middleware"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(DEEPAGENTS_DIR))

from file_registry import FileRegistry  # noqa: E402
from hook_file_proxy import post_tool_use, pre_tool_use, user_prompt_submit  # noqa: E402
import imgconv_server  # noqa: E402


def main() -> int:
    output_dir = ROOT / "outputs" / PROJECT_DIR.name
    registry = FileRegistry()
    registry.register_path(ROOT / "samples/test.png", handle="@file:test_png")

    prompt = "请把 test.png 转换成 jpeg 格式"
    prompt_seen_by_llm = user_prompt_submit(prompt, registry)
    print("=== UserPromptSubmit 注入后 ===")
    print(prompt_seen_by_llm)

    model_tool_call = {
        "image_base64": "@file:test_png",
        "target_format": "jpeg",
    }
    print("\n=== 主 LLM 生成的 tool call ===")
    print(json.dumps(model_tool_call, ensure_ascii=False, indent=2))

    real_tool_input = pre_tool_use(model_tool_call, registry)
    print("\n=== PreToolUse 后真实 MCP tool 输入 ===")
    print({
        "image_base64_chars": len(real_tool_input["image_base64"]),
        "target_format": real_tool_input["target_format"],
    })

    raw_result = imgconv_server.convert_format(**real_tool_input)
    safe_result = post_tool_use(raw_result, output_dir=output_dir)
    print("\n=== PostToolUse 后返回给主 LLM 的结果 ===")
    print(safe_result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
