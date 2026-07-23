from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from agents.mcp import MCPServerStdio
from PIL import Image

from file_proxy import FileProxyConfig, FileProxyRuntime


@pytest.mark.asyncio
async def test_real_stdio_mcp_never_exposes_base64_to_model(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    input_path = tmp_path / "sample.png"
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (20, 90, 180)).save(buffer, format="PNG")
    source = buffer.getvalue()
    input_path.write_bytes(source)

    runtime = FileProxyRuntime(
        FileProxyConfig(
            storage_dir=tmp_path / "store",
            allowed_input_roots=(tmp_path,),
            min_decoded_bytes=16,
            long_text_threshold=1024,
        ),
        session_id="stdio",
        persist=False,
    )
    descriptor = runtime.register_input(input_path)
    inner = MCPServerStdio(
        {
            "command": sys.executable,
            "args": [str(root / "demo" / "image_mcp_server.py")],
            "cwd": str(root),
        },
        name="real-image-mcp",
    )
    server = runtime.protect_server(inner)

    async with server:
        tools = await server.list_tools()
        assert tools[0].inputSchema["properties"]["image_base64"] == {
            "type": "string",
            "title": "Image Base64",
        }
        result = await server.call_tool(
            "convert_image",
            {"image_base64": descriptor["ref"], "target_format": "jpeg"},
        )

    visible = result.content[0].text
    assert len(visible) < 1000
    assert "output_base64" in visible
    parsed = json.loads(visible)
    ref = parsed["output_base64"]["file"]["ref"]
    output = runtime.resolve(ref).read_bytes()
    assert output.startswith(b"\xff\xd8\xff")
    assert source.hex() not in visible
