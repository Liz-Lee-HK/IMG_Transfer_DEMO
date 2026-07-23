# OpenAI Agents MCP 文件代理 Demo

这个 Demo 在 OpenAI Agents SDK 与本地 MCP Server 之间增加一个透明文件边界：

```text
本地文件 → @file → LLM → MCP 代理 → 真实文件内容 → 原 MCP
                                      ↓
LLM ← 文件描述符 ← 输出外置化 ← 工具结果
```

OpenAI Agent Harness 的 `Agent`、`Runner`、`RunConfig` 和完整 Agent Loop 接入位置见 [DEMO_ARCHITECTURE.md](DEMO_ARCHITECTURE.md)。

## 如何避免文件内容进入 LLM

- 输入：模型只看到 `@file:...?...`；代理在 `call_tool()` 前递归展开。
- 输出：代理在工具结果返回 Runner 前识别并落盘，只返回简短描述符。
- 兜底：`call_model_input_filter` 在每次模型调用前再次执行相同内容管线。
- Trace：设置 `trace_include_sensitive_data=False`。

输出管线统一识别 MCP 原生二进制、Data URI、严格 Base64、存在的绝对文件路径，以及超过阈值的长文本。普通短文本和不含 `@file` 的工具调用原样通过。

工具 Schema 不分析、不修改；没有 Schema Analyzer、Schema Projector、额外 LLM 调用、文件中转服务器或 BlobStore。

## 关键文件

```text
file_proxy/
  file_registry.py       @file 与本地 Path 的映射
  input_transform.py     递归展开 @file
  output_transform.py    通用输出识别和外置化
  mcp_server_proxy.py    包装 MCPServer.call_tool()
  context_guard.py       call_model_input_filter 兜底
  runtime.py             组装上述组件
demo/
  image_mcp_server.py    Base64 输入/输出的原始图片 MCP
  direct_mcp_demo.py     不需要 API Key 的端到端验证
  agent_app.py           真实 Runner 示例
```

## 运行

```bash
cd openai-agents-file-proxy
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/python -m pytest -q
.venv/bin/python demo/direct_mcp_demo.py ../samples/test.png
```

有 `OPENAI_API_KEY` 时：

```bash
.venv/bin/python demo/agent_app.py ../samples/test.png
```

检查每次最终模型输入是否泄漏文件内容，并统计真实 token：

```bash
.venv/bin/python demo/leakage_audit.py ../samples/test.png
```

设置了 `OPENAI_API_KEY` 时会执行真实 Agent，并打印每次请求及总
`input_tokens/output_tokens/total_tokens`；未设置时执行离线 MCP 审计并明确标记
token 不可用。若凭据保存在父目录 `.env`，可运行：

```bash
.venv/bin/python -m dotenv -f ../.env run -- \
  .venv/bin/python demo/leakage_audit.py ../samples/test.png
```

接入现有 Agent：

```python
runtime = FileProxyRuntime(
    FileProxyConfig(
        storage_dir="./outputs",
        allowed_input_roots=("/safe/input/root",),
    )
)
photo = runtime.register_input("/safe/input/root/photo.png")
agent = protect_agent(existing_agent, runtime)

result = await Runner.run(
    agent,
    f"Convert {photo['ref']} to JPEG",
    run_config=runtime.run_config(),
)
```

`photo["ref"]` 默认以 `?as=base64` 结尾，也可改为 `data-uri`、`utf8` 或 `local-path`。读取结果文件使用 `runtime.resolve(ref)`，不经过 LLM。
