#!/usr/bin/env python3
"""Offline end-to-end demo of the exact boundary used by Agents SDK."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agents.mcp import MCPServerStdio

from file_proxy import FileProxyConfig, FileProxyRuntime


async def main(image_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    runtime = FileProxyRuntime(
        FileProxyConfig(
            storage_dir=root / "outputs",
            allowed_input_roots=(image_path.parent,),
        ),
        session_id="demo",
    )
    descriptor = runtime.register_input(image_path)
    inner = MCPServerStdio(
        {
            "command": str(root / ".venv" / "bin" / "python"),
            "args": [str(root / "demo" / "image_mcp_server.py")],
        },
        name="image-tools",
    )
    server = runtime.protect_server(inner)
    async with server:
        tools = await server.list_tools()
        print("MODEL-VISIBLE SCHEMA (UNCHANGED)")
        print(json.dumps(tools[0].inputSchema, ensure_ascii=False, indent=2))
        print("\nMODEL TOOL ARGUMENT")
        print(json.dumps({"image_base64": descriptor["ref"], "target_format": "jpeg"}))
        result = await server.call_tool(
            "convert_image",
            {"image_base64": descriptor["ref"], "target_format": "jpeg"},
        )
        print("\nMODEL-VISIBLE RESULT")
        print(result.content[0].text)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    asyncio.run(main(parser.parse_args().image.resolve()))
