# Demo 架构：OpenAI Agents SDK Harness 的应用

这里的 **OpenAI Harness** 指本 Demo 实际采用的 Agents SDK 运行能力：`Agent`、`Runner`、Agent Loop、MCP Tool 接入、`RunConfig.call_model_input_filter` 和 Tracing 配置。

本 Demo 没有在 Harness 外重新实现 Agent Loop，而是把文件代理分别挂到 OpenAI Harness 提供的合适边界上。

## 1. 整体架构

```text
┌──────────────────── Demo Application ────────────────────┐
│                                                          │
│  FileProxyRuntime.register_input()                        │
│        本地图片 → @file:...?as=base64                     │
│                                                          │
│  protect_agent(Agent)                                     │
│    ├─ Agent.clone()：保留原 Agent 配置                     │
│    ├─ Agent.instructions：注入 @file 使用协议              │
│    └─ Agent.mcp_servers：包装为 FileProxyMCPServer         │
│                                                          │
│  Runner.run(agent, input, run_config=runtime.run_config())│
└──────────────────────────┬───────────────────────────────┘
                           │
                           ▼
┌──────────── OpenAI Agents SDK Harness / Agent Loop ──────┐
│                                                          │
│  ① RunConfig.call_model_input_filter                     │
│       ModelContextGuard：模型调用前的最终内容过滤          │
│                           │                              │
│                           ▼                              │
│  ② Model Call：LLM 只看到 @file 和文件描述符              │
│                           │                              │
│                     生成 MCP Tool Call                   │
│                           │                              │
│                           ▼                              │
│  ③ SDK 原生 MCP 接入                                     │
│       MCP Tool → SDK 内部 FunctionTool → MCPServer        │
│                           │                              │
│                           ▼                              │
│  ④ FileProxyMCPServer.call_tool()                        │
│       ArgumentTransformer：递归展开 @file                 │
│                           │                              │
│       原始 MCP Server.call_tool()                         │
│                           │                              │
│       OutputTransformer：检测文件、落盘、返回描述符        │
│                           │                              │
│                           ▼                              │
│  ⑤ Runner 将安全 Tool Result 放入下一轮模型输入           │
│                                                          │
│  ⑥ 没有 Tool Call 时，Runner 返回最终结果                 │
└──────────────────────────────────────────────────────────┘
```

SDK 本身会把 MCP Tool 接入 Agent 的工具执行体系；本项目不增加第二轮 Schema 分析或投影，`FileProxyMCPServer.list_tools()` 原样返回 MCP Schema。

## 2. Demo 实际使用的 OpenAI Harness 能力

| OpenAI Agents SDK 能力 | Demo 如何使用 | 文件代理作用 |
|---|---|---|
| `Agent` | 保存模型、instructions 和 MCP Server 列表 | `protect_agent()` 克隆 Agent，不修改业务 Agent 代码 |
| 动态 `Agent.instructions` | 在原 instructions 后追加文件引用协议 | 告诉模型只生成 `@file?...as=`，不生成文件正文 |
| `Runner.run()` / Agent Loop | 自动完成模型调用、工具执行和下一轮模型调用 | 不自行实现循环，代理处理后的结果自动进入下一轮 |
| SDK 原生 MCP 集成 | SDK 获取 MCP Tool，并纳入统一工具调用流程 | 支持接入任意本地 MCP Server |
| `MCPServer` 抽象 | 装饰 `list_tools()`、`call_tool()` 和生命周期方法 | 在真实 MCP 调用前展开输入、调用后外置化输出 |
| `RunConfig.call_model_input_filter` | 每次 Model Call 前返回新的 `ModelInputData` | 清理遗漏的 Base64、Data URI、路径和长内容 |
| `trace_include_sensitive_data=False` | 保留 Trace 结构但关闭敏感正文 | 避免文件正文进入 SDK Trace |

其中最关键的两个 Harness 扩展点是：

```text
模型边界：RunConfig.call_model_input_filter
工具边界：MCPServer.call_tool
```

前者保证“进入 LLM 前安全”，后者保证“进入和离开 MCP 时完成真实文件转换”。

## 3. 一次图片任务的 Harness 运行流程

1. Application 调用 `runtime.register_input(image_path)`，得到短引用：

   ```text
   @file:demo:photo-abc?as=base64
   ```

2. `Runner` 准备第一次模型输入，并调用 `call_model_input_filter`。模型输入中只有引用，没有图片 Base64。

3. LLM 根据 SDK 提供的原始 MCP Tool Schema 生成 Tool Call：

   ```json
   {
     "image_base64": "@file:demo:photo-abc?as=base64",
     "target_format": "jpeg"
   }
   ```

4. SDK Agent Loop 执行 MCP Tool，调用被包装的 `FileProxyMCPServer.call_tool()`。

5. `ArgumentTransformer` 递归扫描参数值，把精确 `@file` 引用展开为真实 Base64。普通参数保持不变。

6. 原 MCP Server 收到原有协议要求的参数并执行，无需修改 MCP Server。

7. `OutputTransformer` 在结果交回 Runner 前检测 MCP 原生 Blob、Data URI、严格 Base64、绝对文件路径和超阈值长文本。

8. 文件内容落盘，Tool Result 被替换为：

   ```json
   {
     "file": {
       "ref": "@file:demo:result-xyz?as=base64",
       "name": "result.jpeg",
       "mime_type": "image/jpeg",
       "size": 51674,
       "sha256": "..."
     }
   }
   ```

9. Runner 开始下一次 Model Call。`call_model_input_filter` 再做一次兜底，LLM 最终只看到文件描述符。

## 4. 本项目对 OpenAI Harness 的组合应用

本 Demo 最终组合了六项 OpenAI Agents SDK 能力：

```text
Agent.clone()
    → 在不修改原 Agent 的情况下完成透明接入

Agent.instructions
    → 让 LLM 使用 @file 引用表达文件

Runner Agent Loop
    → 自动完成 Model → Tool → Model 的多轮执行

SDK 原生 MCP 集成 + MCPServer decorator
    → 任意本地 MCP Tool 自动进入 Agent 工具体系，并在 call_tool 边界完成文件输入输出转换

RunConfig.call_model_input_filter
    → 每次模型调用前修改 ModelInputData，保证文件正文不进入 LLM

RunConfig.trace_include_sensitive_data=False
    → 保留运行 Trace，同时不记录模型和工具的敏感正文
```

参考：

- [Running agents：Agent Loop](https://developers.openai.com/api/docs/guides/agents/running-agents#the-agent-loop)
- [RunConfig.call_model_input_filter](https://openai.github.io/openai-agents-python/ref/run_config/#agents.run_config.RunConfig.call_model_input_filter)
- [OpenAI Agents SDK MCP](https://openai.github.io/openai-agents-python/mcp/)
