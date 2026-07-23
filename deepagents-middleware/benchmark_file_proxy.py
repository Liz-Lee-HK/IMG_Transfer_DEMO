#!/usr/bin/env python3.11
"""Benchmark DeepAgents file handling with and without the LLM bypass.

The script records sizes and token usage only. It never writes base64 payloads,
API keys, or complete model request/response bodies to the benchmark report.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import sys
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

import httpx
from deepagents import HarnessProfile, create_deep_agent, register_harness_profile
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.interceptors import MCPToolCallRequest, MCPToolCallResult
from langchain_mcp_adapters.sessions import StdioConnection
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_openai import ChatOpenAI

import file_inject_engine
from file_inject_engine import (
    clear_file_handles,
    file_handle_context,
    register_file_handle,
)
from middleware import FileProxyInterceptor, _unwrap_text

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dependency is part of the demo
    load_dotenv = None


PROJECT_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = PROJECT_DIR.parent
SAMPLE_PATH = WORKSPACE_DIR / "samples" / "test.png"
OUTPUT_DIR = WORKSPACE_DIR / "outputs" / PROJECT_DIR.name
DEFAULT_PROMPT = "把 test.png 转换成 jpeg 格式，并告诉我输出路径、格式和大小。只调用必要工具。"
FILESYSTEM_TOOLS = {
    "ls", "read_file", "write_file", "edit_file", "glob", "grep", "execute", "task"
}


def _json_size(value: Any) -> int:
    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    )


def _rpc_size(name: str, arguments: dict[str, Any]) -> int:
    return _json_size(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )


class ModelRequestRecorder:
    """Capture model HTTP request byte counts without retaining payloads."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    async def on_request(self, request: httpx.Request) -> None:
        if not request.url.path.endswith("/chat/completions"):
            return
        body = request.content
        summary: dict[str, Any] = {
            "index": len(self.requests) + 1,
            "http_body_bytes": len(body),
        }
        try:
            payload = json.loads(body)
            messages = payload.get("messages", [])
            summary.update(
                {
                    "message_count": len(messages),
                    "tool_schema_count": len(payload.get("tools", [])),
                    "message_json_bytes": _json_size(messages),
                    "tool_schemas_json_bytes": _json_size(payload.get("tools", [])),
                }
            )
        except (json.JSONDecodeError, UnicodeDecodeError):
            summary["payload_parse_error"] = True
        self.requests.append(summary)


class ModelUsageRecorder(AsyncCallbackHandler):
    """Keep completed model messages so failed agent runs retain their usage."""

    def __init__(self) -> None:
        self.messages: list[Any] = []

    async def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        for generations in getattr(response, "generations", []):
            for generation in generations:
                message = getattr(generation, "message", None)
                if message is not None:
                    self.messages.append(message)


class MeasuringInterceptor:
    """Measure model-generated and MCP-visible arguments around the proxy."""

    def __init__(self, bypass_llm: bool) -> None:
        self.bypass_llm = bypass_llm
        self.calls: list[dict[str, Any]] = []
        self._proxy = FileProxyInterceptor()

    async def __call__(
        self,
        request: MCPToolCallRequest,
        handler: Callable[[MCPToolCallRequest], Awaitable[MCPToolCallResult]],
    ) -> MCPToolCallResult:
        generated_args = deepcopy(request.args)
        record: dict[str, Any] = {
            "server": request.server_name,
            "tool": request.name,
            "llm_generated_arguments_bytes": _json_size(generated_args),
            "llm_generated_tool_call_bytes": _json_size(
                {"name": request.name, "arguments": generated_args}
            ),
        }
        started = time.perf_counter()

        async def measured_handler(injected_request: MCPToolCallRequest) -> MCPToolCallResult:
            record["mcp_arguments_bytes"] = _json_size(injected_request.args)
            record["mcp_jsonrpc_request_bytes"] = _rpc_size(
                injected_request.name, injected_request.args
            )
            tool_started = time.perf_counter()
            result = await handler(injected_request)
            record["mcp_execution_seconds"] = round(time.perf_counter() - tool_started, 6)
            raw_text = _unwrap_text(result)
            if raw_text is not None:
                record["mcp_raw_result_bytes"] = len(raw_text.encode("utf-8"))
            return result

        if self.bypass_llm:
            result = await self._proxy(request, measured_handler)
        else:
            result = await measured_handler(request)

        visible_text = _unwrap_text(result)
        if visible_text is not None:
            record["llm_visible_tool_result_bytes"] = len(visible_text.encode("utf-8"))
        record["intercepted_call_seconds"] = round(time.perf_counter() - started, 6)
        self.calls.append(record)
        return result


def _usage_from_messages(messages: list[Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    calls: list[dict[str, Any]] = []
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "cache_hit_input_tokens": 0,
        "cache_miss_input_tokens": 0,
        "reasoning_tokens": 0,
    }
    for message in messages:
        usage = getattr(message, "usage_metadata", None)
        response_usage = getattr(message, "response_metadata", {}).get("token_usage", {})
        if not usage and not response_usage:
            continue

        input_tokens = int((usage or {}).get("input_tokens", response_usage.get("prompt_tokens", 0)) or 0)
        output_tokens = int((usage or {}).get("output_tokens", response_usage.get("completion_tokens", 0)) or 0)
        total_tokens = int((usage or {}).get("total_tokens", input_tokens + output_tokens) or 0)
        input_details = (usage or {}).get("input_token_details", {}) or {}
        output_details = (usage or {}).get("output_token_details", {}) or {}
        cache_hit = int(
            response_usage.get(
                "prompt_cache_hit_tokens", input_details.get("cache_read", 0)
            )
            or 0
        )
        cache_miss = int(
            response_usage.get("prompt_cache_miss_tokens", max(0, input_tokens - cache_hit))
            or 0
        )
        reasoning = int(
            output_details.get(
                "reasoning", response_usage.get("completion_tokens_details", {}).get("reasoning_tokens", 0)
            )
            or 0
        )
        call = {
            "index": len(calls) + 1,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "cache_hit_input_tokens": cache_hit,
            "cache_miss_input_tokens": cache_miss,
            "reasoning_tokens": reasoning,
        }
        calls.append(call)
        for key in totals:
            totals[key] += call[key]
    return calls, totals


def _costs_cny(usage: dict[str, int]) -> dict[str, float]:
    # Official DeepSeek V4 Pro prices on 2026-07-21, per 1M tokens:
    # cache-hit input CNY 0.025, cache-miss input CNY 3, output CNY 6.
    actual = (
        usage["cache_hit_input_tokens"] * 0.025
        + usage["cache_miss_input_tokens"] * 3.0
        + usage["output_tokens"] * 6.0
    ) / 1_000_000
    all_cache_miss = (
        usage["input_tokens"] * 3.0 + usage["output_tokens"] * 6.0
    ) / 1_000_000
    return {
        "actual_cache_mix_cny": round(actual, 8),
        "all_input_cache_miss_cny": round(all_cache_miss, 8),
    }


async def run(mode: str, report_path: Path, timeout_seconds: float) -> dict[str, Any]:
    if load_dotenv:
        load_dotenv(WORKSPACE_DIR / ".env")
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not configured")
    base_url = os.getenv("OPENAI_BASE_URL", "").strip() or None
    model_name = os.getenv("OPENAI_MODEL", "deepseek-v4-pro").strip()
    bypass_llm = mode == "bypass"

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    file_inject_engine.OUTPUT_DIR = OUTPUT_DIR
    clear_file_handles()
    if bypass_llm:
        register_file_handle("@file:test_png", SAMPLE_PATH)

    server_scripts = {
        "imgconv": PROJECT_DIR / "imgconv_server.py",
        "txtproc": PROJECT_DIR / "txt_server.py",
        "pdfproc": PROJECT_DIR / "pdf_server.py",
        "utils": PROJECT_DIR / "utils_server.py",
    }
    connections = {
        name: StdioConnection(
            transport="stdio", command=sys.executable, args=[str(script)]
        )
        for name, script in server_scripts.items()
    }
    interceptor = MeasuringInterceptor(bypass_llm=bypass_llm)
    mcp_client = MultiServerMCPClient(
        connections, tool_interceptors=[interceptor]
    )

    setup_started = time.perf_counter()
    raw_tools = []
    for name in connections:
        async with mcp_client.session(name):
            raw_tools.extend(await mcp_client.get_tools(server_name=name))

    recorder = ModelRequestRecorder()
    http_client = httpx.AsyncClient(
        event_hooks={"request": [recorder.on_request]}, timeout=httpx.Timeout(600.0)
    )
    # A unique user_id gives each mode a cold cross-run cache while preserving
    # normal cache reuse between model calls inside this one task.
    benchmark_user_id = f"deepagents_file_proxy_{mode}_{uuid4().hex}"
    chat = ChatOpenAI(
        model=model_name,
        api_key=api_key,
        base_url=base_url,
        http_async_client=http_client,
        extra_body={"user_id": benchmark_user_id},
    )
    register_harness_profile(
        f"openai:{model_name}",
        HarnessProfile(excluded_tools=frozenset(FILESYSTEM_TOOLS)),
    )

    if bypass_llm:
        system_prompt = (
            "你是文件处理助手。文件内容参数必须传 @file 引用或本地路径，绝不能把真实文件内容、"
            "base64、bytes 或全文放进工具调用。middleware 会在执行前后完成转换。最终只报告"
            "输出路径、格式和大小。\n\n" + file_handle_context()
        )
        user_prompt = DEFAULT_PROMPT
    else:
        image_base64 = base64.b64encode(SAMPLE_PATH.read_bytes()).decode("ascii")
        system_prompt = (
            "你是文件处理助手。用户会直接提供完整图片 base64。调用 convert_format，把用户提供的"
            "完整 base64 原样放入 image_base64 参数并转换为 JPEG。工具结果中的 output_base64 也会"
            "直接返回给你；最终回复不要复述 base64，只报告格式和大小。"
        )
        user_prompt = (
            DEFAULT_PROMPT
            + "\n下面是必须原样传入 convert_format.image_base64 的完整内容：\n"
            + image_base64
        )

    agent = create_deep_agent(
        model=chat,
        tools=raw_tools,
        system_prompt=system_prompt,
        backend=None,
    )
    setup_seconds = time.perf_counter() - setup_started
    invoke_started = time.perf_counter()
    usage_recorder = ModelUsageRecorder()
    success = True
    error: str | None = None
    result: dict[str, Any] = {}
    try:
        result = await asyncio.wait_for(
            agent.ainvoke(
                {"messages": [{"role": "user", "content": user_prompt}]},
                config={"callbacks": [usage_recorder], "recursion_limit": 6},
            ),
            timeout=timeout_seconds,
        )
    except Exception as exc:  # preserve partial transport measurements on failure
        success = False
        error = f"{type(exc).__name__}: {exc}"
    invoke_seconds = time.perf_counter() - invoke_started
    await http_client.aclose()

    usage_messages = result.get("messages", []) if result else usage_recorder.messages
    model_calls, totals = _usage_from_messages(usage_messages)
    final_message = result.get("messages", [])[-1] if result.get("messages") else None
    final_text = str(getattr(final_message, "content", ""))
    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "bypass_llm": bypass_llm,
        "success": success,
        "error": error,
        "model": model_name,
        "base_url_host": httpx.URL(base_url).host if base_url else "api.openai.com",
        "sample": {
            "path": str(SAMPLE_PATH),
            "bytes": SAMPLE_PATH.stat().st_size,
            "sha256": hashlib.sha256(SAMPLE_PATH.read_bytes()).hexdigest(),
            "base64_bytes": len(base64.b64encode(SAMPLE_PATH.read_bytes())),
        },
        "tool_count": len(raw_tools),
        "timing": {
            "setup_seconds": round(setup_seconds, 6),
            "agent_invoke_seconds": round(invoke_seconds, 6),
            "setup_plus_invoke_seconds": round(setup_seconds + invoke_seconds, 6),
        },
        "model_http_requests": recorder.requests,
        "model_calls": model_calls,
        "token_totals": totals,
        "estimated_cost": _costs_cny(totals),
        "tool_calls": interceptor.calls,
        "final_response_bytes": len(final_text.encode("utf-8")),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("bypass", "direct"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=300.0,
        help="Hard limit for agent invocation; direct mode can be slow and costly.",
    )
    args = parser.parse_args()
    os.chdir(WORKSPACE_DIR)
    report = asyncio.run(run(args.mode, args.output.resolve(), args.timeout_seconds))
    # Safe compact output: report contains metrics only, never file payloads.
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
