#!/usr/bin/env python3
"""OpenAI Agents SDK benchmark: real model + real MCP tool, PNG-to-JPEG task.

Records token usage via transport-level HTTP interception.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEMO_DIR = Path(__file__).resolve().parent

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.deepseek.com").strip()
MODEL = os.getenv("OPENAI_MODEL", "deepseek-v4-pro").strip()
OUTPUT_DIR = ROOT / "outputs" / "openai-agents-file-proxy"
REPORT_PATH = OUTPUT_DIR / "benchmark_openai.json"
SAMPLE_PATH = ROOT / "samples" / "test.png"


class RecordTransport:
    """Transport wrapper that captures request size and parses response usage."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def _record(self, request: Any) -> int:
        """Record request size, return call index."""
        body = request.content if hasattr(request, "content") else b""
        idx = len(self.calls)
        summary: dict[str, Any] = {"index": idx + 1, "http_body_bytes": len(body)}
        try:
            payload = json.loads(body)
            messages = payload.get("messages", [])
            summary.update({
                "message_count": len(messages),
                "tool_schema_count": len(payload.get("tools", [])),
                "message_json_bytes": len(json.dumps(messages, ensure_ascii=False, default=str)),
            })
        except Exception:
            pass
        self.calls.append(summary)
        return idx

    async def handle_async_request(self, request: Any) -> Any:
        import httpx
        idx = self._record(request)
        transport = httpx.AsyncHTTPTransport()
        try:
            response = await transport.handle_async_request(request)
            # Read response body
            body = await response.aread()
            try:
                payload = json.loads(body)
                usage = payload.get("usage", {})
                self.calls[idx].update({
                    "response_model": payload.get("model", ""),
                    "finish_reason": (payload.get("choices", [{}]) or [{}])[0].get("finish_reason", ""),
                    "usage": {
                        "prompt_tokens": usage.get("prompt_tokens", 0),
                        "completion_tokens": usage.get("completion_tokens", 0),
                        "total_tokens": usage.get("total_tokens", 0),
                        "prompt_cache_hit_tokens": usage.get("prompt_cache_hit_tokens", 0),
                        "prompt_cache_miss_tokens": usage.get("prompt_cache_miss_tokens", 0),
                        "reasoning_tokens": (usage.get("completion_tokens_details", {}) or {}).get("reasoning_tokens", 0),
                    },
                    "response_body_bytes": len(body),
                })
            except Exception:
                self.calls[idx]["response_parse_error"] = True
            # Return a new response with the same body (not consumed)
            new_resp = httpx.Response(
                status_code=response.status_code,
                headers=response.headers,
                content=body,
                extensions=response.extensions,
            )
            # httpx sets _request internally; we need to preserve it
            new_resp._request = request
            return new_resp
        except Exception as e:
            self.calls[idx]["transport_error"] = str(e)
            raise


async def main() -> int:
    from agents import set_default_openai_api, set_default_openai_client, set_default_openai_key
    set_default_openai_api("chat_completions")
    set_default_openai_key(API_KEY, use_for_tracing=False)

    transport_recorder = RecordTransport()
    import httpx
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient

    class InstrumentedClient(DefaultAsyncHttpxClient):
        def __init__(self, **kwargs):
            kwargs["transport"] = transport_recorder
            super().__init__(**kwargs)

    oai_client = AsyncOpenAI(
        api_key=API_KEY,
        base_url=BASE_URL,
        http_client=InstrumentedClient(),
    )
    set_default_openai_client(oai_client, use_for_tracing=False)

    from agents.mcp import MCPServerStdio
    from file_proxy import FileProxyConfig, FileProxyRuntime, protect_agent

    runtime = FileProxyRuntime(FileProxyConfig(
        storage_dir=OUTPUT_DIR / "benchmark",
        allowed_input_roots=(SAMPLE_PATH.parent,),
    ))
    input_file = runtime.register_input(SAMPLE_PATH)

    image_server = MCPServerStdio({
        "command": "python3.11",
        "args": [str(DEMO_DIR / "image_mcp_server.py")],
    }, name="image-tools")

    from agents import Agent, Runner
    agent = protect_agent(Agent(
        name="image-agent",
        instructions=(
            "Convert the image to JPEG format using the convert_image tool. "
            "Pass the file reference exactly as provided. "
            "After receiving the result, report only: output format, output size, and the file reference."
        ),
        model=MODEL,
        mcp_servers=[image_server],
    ), runtime)

    start_time = time.perf_counter()
    result = None
    error = None
    success = True

    try:
        async with agent.mcp_servers[0]:
            result = await Runner.run(
                agent,
                f"Convert {input_file['ref']} to JPEG format and tell me the output file reference, format and size.",
                run_config=runtime.run_config(),
            )
    except Exception as exc:
        success = False
        error = f"{type(exc).__name__}: {exc}"

    elapsed = time.perf_counter() - start_time

    token_totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                    "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 0,
                    "reasoning_tokens": 0}
    for req in transport_recorder.calls:
        usage = req.get("usage", {})
        for key in token_totals:
            token_totals[key] += usage.get(key, 0)

    final_output = result.final_output if result else ""

    cost_cny = (
        token_totals["prompt_cache_hit_tokens"] * 0.025
        + token_totals["prompt_cache_miss_tokens"] * 3.0
        + token_totals["completion_tokens"] * 6.0
    ) / 1_000_000

    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "harness": "OpenAI Agents SDK (MCP Wrapper)",
        "model": MODEL,
        "base_url": BASE_URL,
        "task": "PNG to JPEG conversion",
        "sample": {"path": str(SAMPLE_PATH), "bytes": SAMPLE_PATH.stat().st_size},
        "timing": {"wall_clock_seconds": round(elapsed, 6)},
        "model_http_requests": transport_recorder.calls,
        "token_totals": token_totals,
        "success": success,
        "error": error,
        "final_output_chars": len(final_output),
        "final_output_preview": str(final_output)[:300],
        "estimated_cost_cny": round(cost_cny, 8),
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
