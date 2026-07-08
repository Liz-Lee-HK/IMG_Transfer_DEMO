#!/usr/bin/env python3.11
"""
DeepAgents 入口 — 图片 MCP 文件代理。

用法:
  python3.11 agent_app.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

# 屏蔽 FastMCP / MCP SDK 的日志输出，避免污染交互终端
for _name in ("mcp", "fastmcp", "mcp.server", "mcp.client"):
    logging.getLogger(_name).setLevel(logging.WARNING)

from deepagents import create_deep_agent
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.sessions import StdioConnection
from langchain_openai import ChatOpenAI

import file_inject_engine
from file_inject_engine import clear_file_handles, file_handle_context, register_file_handle
from middleware import FileProxyInterceptor

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:
    pass

PROJECT_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = PROJECT_DIR.parent
OUTPUT_DIR = WORKSPACE_DIR / "outputs" / PROJECT_DIR.name
VENV_PYTHON = sys.executable
os.chdir(WORKSPACE_DIR)


def _register_demo_files() -> None:
    """Demo upload registry: backend exposes handles, never file content."""
    clear_file_handles()
    sample = WORKSPACE_DIR / "samples" / "test.png"
    if sample.exists():
        register_file_handle("@file:test_png", sample)


async def setup_agent():
    """初始化：注册文件 handle → 连接 MCP → 创建 DeepAgent。"""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        print("错误: 未设置 OPENAI_API_KEY", file=sys.stderr)
        sys.exit(1)

    base_url = os.getenv("OPENAI_BASE_URL", "").strip() or None
    model_name = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    file_inject_engine.OUTPUT_DIR = OUTPUT_DIR
    _register_demo_files()

    # 连接全部 MCP Server + 注册文件代理拦截器
    server_scripts = {
        "imgconv": str(PROJECT_DIR / "imgconv_server.py"),
        "txtproc": str(PROJECT_DIR / "txt_server.py"),
        "pdfproc": str(PROJECT_DIR / "pdf_server.py"),
        "utils":   str(PROJECT_DIR / "utils_server.py"),
    }
    connections = {
        name: StdioConnection(transport="stdio", command=VENV_PYTHON, args=[path])
        for name, path in server_scripts.items()
    }
    mcp_client = MultiServerMCPClient(
        connections,
        tool_interceptors=[FileProxyInterceptor()],
    )

    raw_tools = []
    for name in connections:
        async with mcp_client.session(name):
            tools = await mcp_client.get_tools(server_name=name)
            raw_tools.extend(tools)
            print(f"  ✓ {name}: {len(tools)} 个工具")
    print(f"✓ 共 {len(raw_tools)} 个工具已连接")

    print(f"  模型: {model_name}\n  API:  {base_url or 'OpenAI 默认'}\n")

    chat = ChatOpenAI(model=model_name, api_key=api_key, base_url=base_url)

    # 隐藏内置文件系统工具（ls, read_file 等），避免 LLM 用它们检查文件
    from deepagents import HarnessProfile, register_harness_profile
    FILESYSTEM_TOOLS = {"ls", "read_file", "write_file", "edit_file", "glob", "grep", "execute", "task"}
    register_harness_profile(
        f"openai:{model_name}",
        HarnessProfile(excluded_tools=frozenset(FILESYSTEM_TOOLS)),
    )

    return create_deep_agent(
        model=chat,
        tools=raw_tools,
        system_prompt=(
            "你是文件处理助手。你会看到真实 MCP tool schema，其中部分参数名可能包含 "
            "base64、bytes、binary、blob、content、data、image_base64、pdf_base64、text_base64 等。"
            "这些参数表示工具需要文件内容，但你绝不能把真实文件内容、base64、bytes 或全文放进工具调用。"
            "遇到这类参数时，直接传对应的 @file:... 引用或本地文件路径；系统 middleware 会在工具执行前自动转换成真实文件内容。"
            "如果工具结果包含文件内容，middleware 会在返回给你之前保存为本地输出路径。"
            "最终只向用户报告输出路径、格式、大小等元信息，不要尝试读取输出文件内容。"
            "\n\n"
            f"{file_handle_context()}"
        ),
        backend=None,
    )


async def main() -> int: 
    agent = await setup_agent()

    print("  输入 quit 退出\n")
    while True:
        try:
            user_input = input("你: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            break
        if not user_input:
            continue
        if user_input.lower() in {"quit", "exit", "q"}:
            print("再见。")
            break

        result = await agent.ainvoke({
            "messages": [{"role": "user", "content": user_input}],
        })
        reply = result["messages"][-1].content

        # Token 监控：检查结果中是否泄露了 base64
        tokens_total = 0
        for msg in result["messages"]:
            usage = getattr(msg, "usage_metadata", None) or getattr(msg, "response_metadata", {}).get("token_usage", {})
            if isinstance(usage, dict):
                tokens_total += usage.get("total_tokens", 0)
        leak = len(reply) > 5000 and any(kw in reply[:500] for kw in ("base64", "iVBOR", "/9j/"))

        print(f"\n[token: {tokens_total or '?'}] 助手: {reply[:200]}{'...(截断)' if len(reply) > 200 else ''}")
        if leak:
            print(f"  ⚠ 警告: 怀疑 base64 泄露到 LLM 回复中")
        print()

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
