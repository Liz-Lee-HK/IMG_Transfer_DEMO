#!/usr/bin/env python3
"""Live OpenAI Agents SDK example; requires OPENAI_API_KEY."""

from __future__ import annotations

import asyncio
from pathlib import Path

from agents import Agent, Runner
from agents.mcp import MCPServerStdio

from file_proxy import FileProxyConfig, FileProxyRuntime, protect_agent


async def main(image_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    runtime = FileProxyRuntime(
        FileProxyConfig(
            storage_dir=root / "outputs",
            allowed_input_roots=(image_path.parent,),
        )
    )
    input_file = runtime.register_input(image_path)
    image_server = MCPServerStdio(
        {
            "command": str(root / ".venv" / "bin" / "python"),
            "args": [str(root / "demo" / "image_mcp_server.py")],
        },
        name="image-tools",
    )
    agent = protect_agent(
        Agent(
            name="image-agent",
            instructions="Use the image tool and report the resulting file reference.",
            mcp_servers=[image_server],
        ),
        runtime,
    )
    async with agent.mcp_servers[0]:
        result = await Runner.run(
            agent,
            f"Convert {input_file['ref']} to JPEG.",
            run_config=runtime.run_config(),
        )
    print(result.final_output)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    asyncio.run(main(parser.parse_args().image.resolve()))
