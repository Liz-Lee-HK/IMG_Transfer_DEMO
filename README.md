# img_transfer_demo

This repository contains two MCP file-proxy agent demos:

- `deepagents-middleware/`: DeepAgents runtime file proxy. The main LLM sees raw MCP tool schemas and short file handles such as `@file:test_png`; middleware injects file content only when the MCP tool is executed.
- `Claude-agent-Hook-first/`: Claude Agent SDK hook-first demo. Input file handles are injected by hooks, and output files are returned as `file_id` metadata.

Shared paths:

- `samples/`: sample input files
- `outputs/`: runtime outputs, intentionally empty in the release package except `.gitkeep`
- `.env.example`: environment template. Copy it to `.env` and fill your own API key.

## Setup

Use Python 3.11.

```bash
cd img_transfer_demo
cp .env.example .env
```

Edit `.env`:

```bash
OPENAI_API_KEY=your_api_key_here
OPENAI_BASE_URL=https://api.deepseek.com
OPENAI_MODEL=deepseek-v4-pro
```

Install dependencies for the demo you want to run:

```bash
python3.11 -m pip install -r deepagents-middleware/requirements.txt
python3.11 -m pip install -r Claude-agent-Hook-first/requirements.txt
```

## Run DeepAgents Demo

```bash
python3.11 deepagents-middleware/agent_app.py
```

Example prompt:

```text
把 test.png 转换成 jpeg 格式，并告诉我输出路径、格式和大小。
```

## Run Claude Agent SDK Demo

```bash
python3.11 Claude-agent-Hook-first/agent_app.py
```

The Claude demo requires `claude-agent-sdk` and a working Claude Agent SDK/CLI environment.

## Release Notes

Do not share `.env`, `outputs/`, `__pycache__/`, `*.pyc`, or `.DS_Store`.
The release package should contain source code, sample files, requirements, documentation, and `.env.example` only.
