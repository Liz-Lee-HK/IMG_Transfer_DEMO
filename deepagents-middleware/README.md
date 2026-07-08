# DeepAgents Middleware Demo

This folder is the DeepAgents implementation of the file-proxy idea.

It owns the DeepAgents demo code:

- `agent_app.py`
- `middleware.py`
- `param_classifier.py`
- `file_inject_engine.py`
- `imgconv_server.py`
- `txt_server.py`
- `pdf_server.py`
- `utils_server.py`

Shared workspace paths:

- input samples: `../samples/`
- outputs: `../outputs/deepagents-middleware/`
- env file: `../.env`

Flow:

1. At agent startup, register uploaded files as short handles, such as
   `@file:test_png -> ../samples/test.png`.
2. Load raw MCP tool schemas without a separate parameter-classification LLM
   pass and without rewriting schema fields.
3. The main LLM receives the user request, raw MCP schemas, file-handle
   metadata, and the rule: file-content params must use `@file` handles or
   local paths, never raw base64/content.
4. During a task, `FileProxyInterceptor` wraps the real MCP tool call:
   - rejects model-generated large base64 tool arguments
   - converts `@file` handles or file paths to base64 text before execution
   - saves output base64 text to local output paths before returning to the LLM
5. The main LLM sees handles, paths, and metadata, not file contents.

Run from this folder:

```bash
python3.11 agent_app.py
```

Note: install DeepAgents/LangChain MCP dependencies in the shared `python3.11` environment first.
