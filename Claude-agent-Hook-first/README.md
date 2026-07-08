# Claude Agent SDK Hook-first Demo

This folder demonstrates the hook-first version of the same image-processing
file-proxy goal.

Goal:

- Real MCP tools can be connected without rewriting their source code.
- If a real MCP tool expects file content as text, such as `image_base64`,
  the main LLM should not receive the file content.
- The main LLM receives short file handles such as `@file:test_png`.
- Hooks replace file handles with base64 text only at tool execution time.
- Tool outputs return `file_id` + metadata instead of file content. The backend
  resolves `file_id` to a download URL outside the LLM context.

Hook-first flow:

1. Web/app runtime receives an uploaded file and registers it as a short handle.
2. `UserPromptSubmit` injects available file handles into the user prompt.
3. The main LLM sees the real MCP schema, but is instructed to pass file handles
   instead of file content.
4. `PreToolUse` replaces `@file:...` values in tool input with base64 text.
5. The real MCP tool runs normally.
6. The MCP server stores output files under `../outputs/Claude-agent-Hook-first/`
   and returns `output_file.file_id` + metadata.
7. Backend/UI code resolves `file_id` to a download URL outside the LLM context.

Shared workspace paths:

- input samples: `../samples/`
- outputs: `../outputs/Claude-agent-Hook-first/`
- env file: `../.env`
- sample real MCP image server: `../deepagents-middleware/imgconv_server.py`

Files:

- `file_registry.py`: short file-handle registry.
- `hook_file_proxy.py`: pure hook logic that does not depend on Claude SDK.
- `agent_app.py`: Claude Agent SDK wiring skeleton.
- `imgconv_file_id_server.py`: image MCP server that returns file IDs instead of base64 output.
- `file_store.py`: local demo file-id store.
- `resolve_file_backend.py`: backend-side resolver demo, not exposed as an MCP tool.
- `simulate_hook_flow.py`: local verification of the hook-first flow without
  Claude SDK.

Run the local simulation:

```bash
python3.11 simulate_hook_flow.py
```

Run the Claude SDK app after installing `claude-agent-sdk`:

```bash
python3.11 agent_app.py
```

Resolve a returned file ID on the backend side:

```bash
python3.11 resolve_file_backend.py file_xxxxxxxxxxxx
```
