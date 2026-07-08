"""Hook-first file proxy logic for Claude Agent SDK demos.

The functions in this module are intentionally SDK-agnostic. `agent_app.py`
adapts them to Claude hooks, while `simulate_hook_flow.py` verifies the core
behavior without needing the Claude SDK package.
"""

from __future__ import annotations

import base64
import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import uuid4

from file_registry import FileRegistry


BASE64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
HANDLE_RE = re.compile(r"^@file:[A-Za-z0-9_.:-]+$")


def user_prompt_submit(user_prompt: str, registry: FileRegistry) -> str:
    """Inject file-handle context before the main LLM sees the prompt."""
    context = registry.prompt_context()
    if not context:
        return user_prompt
    return f"{context}\n\n用户请求：\n{user_prompt}"


def _encode_record(handle: str, registry: FileRegistry) -> str:
    record = registry.get(handle)
    return base64.b64encode(record.path.read_bytes()).decode()


def replace_file_handles(value: Any, registry: FileRegistry) -> Any:
    """Recursively replace @file handles with base64 file content."""
    if isinstance(value, str):
        if registry.has(value):
            return _encode_record(value, registry)
        return value
    if isinstance(value, list):
        return [replace_file_handles(item, registry) for item in value]
    if isinstance(value, dict):
        return {key: replace_file_handles(item, registry) for key, item in value.items()}
    return value


def pre_tool_use(tool_input: dict[str, Any], registry: FileRegistry) -> dict[str, Any]:
    """Prepare tool input immediately before the real MCP tool runs."""
    return replace_file_handles(deepcopy(tool_input), registry)


def _extension_from_bytes(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:2] == b"\xff\xd8":
        return ".jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and len(data) > 12 and data[8:12] == b"WEBP":
        return ".webp"
    if data[:2] == b"BM":
        return ".bmp"
    if data[:4] == b"%PDF":
        return ".pdf"
    try:
        text = data[:1024].decode("utf-8")
        printable = sum(1 for char in text if char.isprintable() or char in "\n\r\t ")
        if text and printable > len(text) * 0.8:
            return ".txt"
    except UnicodeDecodeError:
        pass
    return ".bin"


def _looks_like_base64_blob(value: str) -> bool:
    compact = re.sub(r"\s+", "", value)
    if len(compact) < 256 or len(compact) % 4:
        return False
    if not BASE64_RE.fullmatch(compact):
        return False
    try:
        decoded = base64.b64decode(compact, validate=True)
    except Exception:
        return False
    return len(decoded) >= 128


def extract_base64_outputs(value: Any, *, output_dir: Path, prefix: str = "output") -> Any:
    """Recursively write base64 blobs to files and replace them with paths."""
    if isinstance(value, dict):
        return {
            key: extract_base64_outputs(item, output_dir=output_dir, prefix=key)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            extract_base64_outputs(item, output_dir=output_dir, prefix=prefix)
            for item in value
        ]
    if not isinstance(value, str) or not _looks_like_base64_blob(value):
        return value

    decoded = base64.b64decode(re.sub(r"\s+", "", value), validate=True)
    ext = _extension_from_bytes(decoded)
    safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", prefix) or "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    out = output_dir / f"{safe_prefix}_{uuid4().hex[:8]}{ext}"
    out.write_bytes(decoded)
    return str(out)


def post_tool_use(tool_output: Any, *, output_dir: Path) -> Any:
    """Sanitize tool output before it is returned to the main LLM."""
    if isinstance(tool_output, str):
        try:
            parsed = json.loads(tool_output)
        except json.JSONDecodeError:
            return extract_base64_outputs(tool_output, output_dir=output_dir)
        return json.dumps(
            extract_base64_outputs(parsed, output_dir=output_dir),
            ensure_ascii=False,
        )
    return extract_base64_outputs(tool_output, output_dir=output_dir)


def claude_user_prompt_submit_hook(payload: dict[str, Any], registry: FileRegistry) -> dict[str, Any]:
    """Adapter-shaped return for Claude UserPromptSubmit hooks."""
    context = registry.prompt_context()
    if not context:
        return {}
    return {
        "continue_": True,
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        },
    }


def claude_pre_tool_use_hook(payload: dict[str, Any], registry: FileRegistry) -> dict[str, Any]:
    """Adapter-shaped return for Claude PreToolUse hooks."""
    tool_input = payload.get("tool_input") or payload.get("input") or {}
    updated = pre_tool_use(tool_input, registry)
    return {
        "continue_": True,
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "updatedInput": updated,
        },
    }


def claude_post_tool_use_hook(payload: dict[str, Any], *, output_dir: Path) -> dict[str, Any]:
    """Adapter-shaped return for Claude PostToolUse hooks."""
    output = payload.get("tool_response")
    if output is None:
        output = payload.get("tool_output") or payload.get("output")
    updated = post_tool_use(output, output_dir=output_dir)
    return {
        "continue_": True,
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "updatedToolOutput": updated,
            "updatedMCPToolOutput": updated,
        },
    }
