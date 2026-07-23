from __future__ import annotations

import base64
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from agents import Agent, RunConfig
from agents.mcp import MCPServer
from agents.run_config import CallModelData, ModelInputData
from agents.tool import HostedMCPTool
from mcp.types import (
    CallToolResult,
    GetPromptResult,
    ImageContent,
    ListPromptsResult,
    TextContent,
    Tool,
)

from file_proxy import (
    CrossSessionReference,
    FileProxyConfig,
    FileProxyRuntime,
    HostedMCPNotSupported,
    protect_agent,
)


def fake_png(size: int = 512) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + bytes(index % 251 for index in range(size))


class FakeImageServer(MCPServer):
    def __init__(self) -> None:
        super().__init__()
        self.last_arguments: dict[str, Any] | None = None
        self.schema = {
            "type": "object",
            "properties": {
                "image_base64": {
                    "type": "string",
                    "description": "Image encoded as base64",
                },
                "target_format": {"type": "string"},
            },
            "required": ["image_base64"],
        }

    @property
    def name(self) -> str:
        return "fake-images"

    async def connect(self) -> None:
        pass

    async def cleanup(self) -> None:
        pass

    async def list_tools(self, run_context: Any = None, agent: Any = None) -> list[Tool]:
        return [
            Tool(
                name="convert",
                description="legacy base64 image converter",
                inputSchema=deepcopy(self.schema),
            )
        ]

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None,
        meta: dict[str, Any] | None = None,
    ) -> CallToolResult:
        self.last_arguments = arguments
        raw = base64.b64decode((arguments or {})["image_base64"], validate=True)
        return CallToolResult(
            content=[
                TextContent(
                    type="text",
                    text=json.dumps(
                        {
                            # Deliberately use a meaningless key: output detection
                            # must not depend on parameter names.
                            "value": base64.b64encode(raw[::-1]).decode("ascii"),
                            "size": len(raw),
                        }
                    ),
                )
            ]
        )

    async def list_prompts(self) -> ListPromptsResult:
        return ListPromptsResult(prompts=[])

    async def get_prompt(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> GetPromptResult:
        return GetPromptResult(messages=[])


@pytest.fixture
def runtime(tmp_path: Path) -> FileProxyRuntime:
    return FileProxyRuntime(
        FileProxyConfig(
            storage_dir=tmp_path / "store",
            allowed_input_roots=(tmp_path,),
            long_text_threshold=1024,
        ),
        session_id="test-session",
        persist=False,
    )


@pytest.mark.asyncio
async def test_schema_is_unchanged_and_file_round_trip_is_safe(
    runtime: FileProxyRuntime, tmp_path: Path
) -> None:
    source = fake_png()
    path = tmp_path / "input.png"
    path.write_bytes(source)
    descriptor = runtime.register_input(path)
    inner = FakeImageServer()
    server = runtime.protect_server(inner)

    tools = await server.list_tools()
    assert tools[0].inputSchema == inner.schema

    result = await server.call_tool(
        "convert",
        {
            "image_base64": descriptor["ref"],
            "target_format": "jpeg",
        },
    )

    assert inner.last_arguments is not None
    wire_value = inner.last_arguments["image_base64"]
    assert base64.b64decode(wire_value, validate=True) == source

    visible = result.content[0].text
    assert wire_value not in visible
    output = json.loads(visible)
    output_ref = output["value"]["file"]["ref"]
    assert output_ref.startswith("@file:test-session:")
    assert "path" not in visible
    assert runtime.resolve(output_ref).read_bytes() == source[::-1]


def test_argument_transformer_recurses_without_parameter_rules(
    runtime: FileProxyRuntime,
) -> None:
    descriptor = runtime.register_bytes(b"hello file", name="hello.txt")
    utf8_ref = descriptor["ref"].replace("?as=base64", "?as=utf8")
    json_argument = json.dumps({"items": [utf8_ref], "keep": 7})

    transformed, stats = runtime.argument_transformer.transform(
        {
            "anything": {
                "nested": [descriptor["ref"]],
                "json_string": json_argument,
            },
            "normal": "unchanged",
        }
    )

    assert base64.b64decode(transformed["anything"]["nested"][0]) == b"hello file"
    assert json.loads(transformed["anything"]["json_string"])["items"] == ["hello file"]
    assert transformed["normal"] == "unchanged"
    assert len(stats.refs) == 2


def test_all_supported_reference_encodings(runtime: FileProxyRuntime) -> None:
    descriptor = runtime.register_bytes(b"hello", name="hello.txt")
    base = descriptor["ref"].split("?")[0]
    transformed, _ = runtime.argument_transformer.transform(
        {
            "base64": f"{base}?as=base64",
            "data_uri": f"{base}?as=data-uri",
            "utf8": f"{base}?as=utf8",
            "local_path": f"{base}?as=local-path",
        }
    )
    assert transformed["base64"] == base64.b64encode(b"hello").decode()
    assert transformed["data_uri"] == "data:text/plain;base64,aGVsbG8="
    assert transformed["utf8"] == "hello"
    assert Path(transformed["local_path"]).read_bytes() == b"hello"


def test_long_tool_text_is_saved_as_file(runtime: FileProxyRuntime) -> None:
    raw = ("long text with spaces\n" * 80)[: runtime.config.long_text_threshold]
    if len(raw.encode("utf-8")) < runtime.config.long_text_threshold:
        raw += " " * (runtime.config.long_text_threshold - len(raw.encode("utf-8")))
    safe, stats = runtime.output_transformer.transform(
        CallToolResult(content=[TextContent(type="text", text=raw)]),
        tool_name="long-result",
    )
    visible = safe.content[0].text
    assert raw not in visible
    ref = json.loads(visible)["file"]["ref"]
    assert runtime.resolve(ref).read_text() == raw
    assert stats.externalized == 1


def test_native_image_and_existing_path_are_externalized(
    runtime: FileProxyRuntime, tmp_path: Path
) -> None:
    raw = fake_png()
    output_path = tmp_path / "tool-created.bin"
    output_path.write_bytes(raw)
    safe, stats = runtime.output_transformer.transform(
        CallToolResult(
            content=[
                ImageContent(
                    type="image",
                    data=base64.b64encode(raw).decode(),
                    mimeType="image/png",
                ),
                TextContent(type="text", text=str(output_path)),
            ]
        ),
        tool_name="mixed",
    )
    rendered = safe.model_dump_json()
    assert base64.b64encode(raw).decode() not in rendered
    assert str(output_path) not in rendered
    assert stats.externalized == 2


def test_context_guard_is_the_final_fallback(runtime: FileProxyRuntime) -> None:
    encoded = base64.b64encode(fake_png()).decode()
    safe = runtime.context_guard.sanitize(
        {"type": "function_call_output", "output": json.dumps({"data": encoded})}
    )
    rendered = json.dumps(safe)
    assert encoded not in rendered
    ref = json.loads(safe["output"])["data"]["file"]["ref"]
    assert runtime.resolve(ref).read_bytes() == fake_png()


@pytest.mark.asyncio
async def test_run_config_chains_existing_filter(runtime: FileProxyRuntime) -> None:
    encoded = base64.b64encode(fake_png()).decode()

    async def previous(data: CallModelData[Any]) -> ModelInputData:
        return ModelInputData(
            input=[*data.model_data.input, {"role": "user", "content": encoded}],
            instructions=data.model_data.instructions,
        )

    config = runtime.run_config(RunConfig(call_model_input_filter=previous))
    model_data = await config.call_model_input_filter(
        CallModelData(
            model_data=ModelInputData(input=[], instructions="safe"),
            agent=Agent(name="test"),
            context=None,
        )
    )
    assert encoded not in json.dumps(model_data.input)
    assert "@file:test-session:" in json.dumps(model_data.input)
    assert config.trace_include_sensitive_data is False


def test_cross_session_refs_are_rejected(tmp_path: Path) -> None:
    config = FileProxyConfig(storage_dir=tmp_path / "store")
    first = FileProxyRuntime(config, session_id="one", persist=False)
    second = FileProxyRuntime(config, session_id="two", persist=False)
    descriptor = first.register_bytes(fake_png(), name="a.png")
    with pytest.raises(CrossSessionReference):
        second.registry.get(descriptor["ref"])


def test_agent_is_cloned_and_server_is_wrapped(runtime: FileProxyRuntime) -> None:
    original = Agent(name="test", instructions="hello", mcp_servers=[FakeImageServer()])
    protected = protect_agent(original, runtime)
    assert protected is not original
    assert protected.mcp_servers[0].inner is original.mcp_servers[0]


def test_hosted_mcp_is_rejected(runtime: FileProxyRuntime) -> None:
    agent = Agent(
        name="hosted",
        tools=[
            HostedMCPTool(
                tool_config={
                    "type": "mcp",
                    "server_label": "remote",
                    "server_url": "https://example.invalid/mcp",
                }
            )
        ],
    )
    with pytest.raises(HostedMCPNotSupported):
        protect_agent(agent, runtime)
