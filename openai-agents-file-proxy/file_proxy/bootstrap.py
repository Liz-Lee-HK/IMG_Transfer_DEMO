"""One-call Agent wiring with Hosted MCP fail-closed enforcement."""

from __future__ import annotations

import inspect
from typing import Any

from agents import Agent
from agents.tool import HostedMCPTool

from .errors import HostedMCPNotSupported
from .runtime import FileProxyRuntime


def protect_agent(agent: Agent[Any], runtime: FileProxyRuntime) -> Agent[Any]:
    if any(isinstance(tool, HostedMCPTool) for tool in agent.tools):
        raise HostedMCPNotSupported(
            "HostedMCPTool bypasses the local call boundary; use a local MCPServer transport"
        )
    protected_servers = [
        runtime.protect_server(server) for server in agent.mcp_servers
    ]
    original = agent.instructions

    async def instructions(context: Any, current_agent: Agent[Any]) -> str:
        base = ""
        if isinstance(original, str):
            base = original
        elif callable(original):
            base = original(context, current_agent)
            if inspect.isawaitable(base):
                base = await base
            base = base or ""
        proxy = runtime.prompt_context()
        return f"{base.rstrip()}\n\n{proxy}" if base else proxy

    return agent.clone(mcp_servers=protected_servers, instructions=instructions)
