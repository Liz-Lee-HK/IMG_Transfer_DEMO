#!/usr/bin/env python3
"""Audit final model inputs for file leakage and report real SDK token usage."""

from __future__ import annotations

import argparse
import asyncio
import base64
import inspect
import json
import os
from dataclasses import asdict, is_dataclass, replace
from pathlib import Path
from typing import Any

from agents import Agent, Runner, set_tracing_disabled
from agents.mcp import MCPServerStdio
from agents.models.openai_chatcompletions import OpenAIChatCompletionsModel
from agents.models.default_models import get_default_model
from agents.run_config import CallModelData, ModelInputData
from openai import AsyncOpenAI

from file_proxy import FileProxyConfig, FileProxyRuntime, protect_agent
from file_proxy.content_detector import decode_file_payload


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(child) for child in value]
    if isinstance(value, Path):
        return str(value)
    return value


class LeakageAuditor:
    def __init__(self, runtime: FileProxyRuntime, source: bytes) -> None:
        self.runtime = runtime
        self.source_base64 = base64.b64encode(source).decode("ascii")
        self.calls: list[dict[str, Any]] = []

    def inspect(self, model_data: ModelInputData) -> None:
        payload = {
            "instructions": _jsonable(model_data.instructions),
            "input": _jsonable(model_data.input),
        }
        findings: list[dict[str, Any]] = []
        self._walk(payload, "$", findings)
        rendered = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if self.source_base64 in rendered:
            findings.append(
                {
                    "path": "$",
                    "kind": "exact-source-base64",
                    "chars": len(self.source_base64),
                }
            )
        self.calls.append(
            {
                "payload_chars": len(rendered),
                "findings": findings,
            }
        )

    def _walk(
        self, value: Any, path: str, findings: list[dict[str, Any]]
    ) -> None:
        if isinstance(value, bytes):
            findings.append({"path": path, "kind": "raw-bytes", "bytes": len(value)})
            return
        if isinstance(value, dict):
            for key, child in value.items():
                self._walk(child, f"{path}.{key}", findings)
            return
        if isinstance(value, list):
            for index, child in enumerate(value):
                self._walk(child, f"{path}[{index}]", findings)
            return
        if not isinstance(value, str):
            return

        for record in self.runtime.registry.list():
            if str(record.path) in value:
                findings.append(
                    {"path": path, "kind": "managed-local-path", "chars": len(value)}
                )
                break

        decoded = decode_file_payload(
            value,
            min_chars=self.runtime.config.min_base64_chars,
            min_bytes=self.runtime.config.min_decoded_bytes,
            allow_text=True,
        )
        if decoded is not None:
            findings.append(
                {
                    "path": path,
                    "kind": "data-uri-or-base64",
                    "chars": len(value),
                    "decoded_bytes": len(decoded.bytes_value),
                }
            )
        if len(value.encode("utf-8")) >= self.runtime.config.long_text_threshold:
            findings.append(
                {"path": path, "kind": "long-inline-text", "chars": len(value)}
            )

    @property
    def findings(self) -> list[dict[str, Any]]:
        return [
            {"model_call": index, **finding}
            for index, call in enumerate(self.calls, start=1)
            for finding in call["findings"]
        ]

    def print_report(self) -> None:
        print("\nMODEL INPUT LEAKAGE AUDIT")
        for index, call in enumerate(self.calls, start=1):
            print(
                f"model call {index}: payload_chars={call['payload_chars']:,}, "
                f"findings={len(call['findings'])}"
            )
        if self.findings:
            print("status: FAIL")
            print(json.dumps(self.findings, ensure_ascii=False, indent=2))
        else:
            print("status: PASS (no raw bytes/base64/data URI/local path/long inline text)")


def _audited_run_config(runtime: FileProxyRuntime, auditor: LeakageAuditor):
    config = runtime.run_config()
    original_filter = config.call_model_input_filter
    assert original_filter is not None

    async def audited_filter(data: CallModelData[Any]) -> ModelInputData:
        safe = original_filter(data)
        if inspect.isawaitable(safe):
            safe = await safe
        auditor.inspect(safe)
        return safe

    return replace(config, call_model_input_filter=audited_filter)


def _build_runtime(root: Path, image_path: Path) -> FileProxyRuntime:
    return FileProxyRuntime(
        FileProxyConfig(
            storage_dir=root / "outputs",
            allowed_input_roots=(image_path.parent,),
        ),
        session_id="leakage-audit",
        persist=False,
    )


def _build_server(root: Path) -> MCPServerStdio:
    return MCPServerStdio(
        {
            "command": str(root / ".venv" / "bin" / "python"),
            "args": [str(root / "demo" / "image_mcp_server.py")],
            "cwd": str(root),
        },
        name="image-tools",
    )


def _build_model(model_name: str) -> str | OpenAIChatCompletionsModel:
    base_url = os.getenv("OPENAI_BASE_URL")
    if not base_url:
        return model_name
    set_tracing_disabled(True)
    return OpenAIChatCompletionsModel(
        model=model_name,
        openai_client=AsyncOpenAI(
            api_key=os.getenv("OPENAI_API_KEY"),
            base_url=base_url.strip(),
        ),
    )


async def run_live(image_path: Path, model: str) -> int:
    root = Path(__file__).resolve().parents[1]
    source = image_path.read_bytes()
    runtime = _build_runtime(root, image_path)
    input_file = runtime.register_input(image_path)
    agent = protect_agent(
        Agent(
            name="image-agent",
            model=_build_model(model),
            instructions=(
                "Call convert_image to convert the supplied file to JPEG. "
                "Then report only the resulting file reference."
            ),
            mcp_servers=[_build_server(root)],
        ),
        runtime,
    )
    auditor = LeakageAuditor(runtime, source)
    run_config = _audited_run_config(runtime, auditor)

    async with agent.mcp_servers[0]:
        result = await Runner.run(
            agent,
            f"Convert {input_file['ref']} to JPEG.",
            run_config=run_config,
        )

    auditor.print_report()
    usage = result.context_wrapper.usage
    print("\nACTUAL TOKEN USAGE")
    print(f"model: {model}")
    print(f"requests: {usage.requests}")
    for index, entry in enumerate(usage.request_usage_entries, start=1):
        print(
            f"request {index}: input={entry.input_tokens:,}, "
            f"output={entry.output_tokens:,}, total={entry.total_tokens:,}"
        )
    print(f"input_tokens: {usage.input_tokens:,}")
    print(f"output_tokens: {usage.output_tokens:,}")
    print(f"total_tokens: {usage.total_tokens:,}")
    print(f"final_output: {result.final_output}")
    return 1 if auditor.findings else 0


async def run_offline(image_path: Path) -> int:
    root = Path(__file__).resolve().parents[1]
    source = image_path.read_bytes()
    runtime = _build_runtime(root, image_path)
    input_file = runtime.register_input(image_path)
    agent = protect_agent(
        Agent(name="offline-audit", mcp_servers=[_build_server(root)]),
        runtime,
    )
    auditor = LeakageAuditor(runtime, source)
    run_config = _audited_run_config(runtime, auditor)
    assert run_config.call_model_input_filter is not None

    first = await run_config.call_model_input_filter(
        CallModelData(
            model_data=ModelInputData(
                input=[
                    {
                        "role": "user",
                        "content": f"Convert {input_file['ref']} to JPEG.",
                    }
                ],
                instructions=runtime.prompt_context(),
            ),
            agent=agent,
            context=None,
        )
    )

    model_arguments = {
        "image_base64": input_file["ref"],
        "target_format": "jpeg",
    }
    async with agent.mcp_servers[0]:
        result = await agent.mcp_servers[0].call_tool(
            "convert_image", model_arguments
        )
    visible_result = result.content[0].text
    await run_config.call_model_input_filter(
        CallModelData(
            model_data=ModelInputData(
                input=[
                    *first.input,
                    {
                        "type": "function_call",
                        "name": "convert_image",
                        "call_id": "offline-call",
                        "arguments": json.dumps(model_arguments),
                    },
                    {
                        "type": "function_call_output",
                        "call_id": "offline-call",
                        "output": visible_result,
                    },
                ],
                instructions=first.instructions,
            ),
            agent=agent,
            context=None,
        )
    )

    auditor.print_report()
    print("\nACTUAL TOKEN USAGE")
    print("unavailable: OPENAI_API_KEY is not set, so no model API request was made")
    print(f"raw_source_base64_chars: {len(auditor.source_base64):,}")
    print(f"model_tool_argument_chars: {len(json.dumps(model_arguments)):,}")
    print(f"model_visible_result_chars: {len(visible_result):,}")
    return 1 if auditor.findings else 0


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    parser.add_argument(
        "--model", default=os.getenv("OPENAI_MODEL") or get_default_model()
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Do not call the model even when OPENAI_API_KEY is available.",
    )
    args = parser.parse_args()
    image_path = args.image.expanduser().resolve(strict=True)
    if args.offline or not os.getenv("OPENAI_API_KEY"):
        return await run_offline(image_path)
    return await run_live(image_path, args.model)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
