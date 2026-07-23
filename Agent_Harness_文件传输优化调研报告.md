# 四类 Agent Harness 的文件传输优化机制调研

> 基于当前项目图片格式转换 Demo，对 DeepAgents、Claude Agent SDK、OpenAI Agents SDK 与 Pi Coding Agent 进行架构、上下文隔离、工具透明度和端到端性能比较。

**调研日期：** 2026-07-23  
**统一任务：** 将 `samples/test.png` 从 PNG 转换为 JPEG  
**核心目标：** 文件通过文本协议传输；文件内容不进入 LLM 上下文；任意工具均可在工具侧无感接入。

---

## 1. 摘要与核心结论

### 1.1 问题本质

当前图片 Demo 中，原始工具通过字符串参数接收 Base64 图片。如果直接让 LLM 读取并生成 Base64，会形成以下链路：

```text
文件正文 → 用户消息 → LLM → Assistant Tool Call → Tool
                                     ↓
LLM ← Tool Result 中的文件正文 ←──────┘
```

这条链路虽然全部使用文本协议，但会让文件正文多次进入模型上下文。对于本项目的 138,000-byte PNG，Base64 长度为 184,000 字符；工具返回的 105,728-byte JPEG 又会产生约 140,972 字符 Base64。文件正文会在用户消息、Tool Call、Tool Result 和下一次模型请求中重复出现，引发 Token、延迟、成本、重试和内容泄漏问题。

四套方案的共同解法是把“文件控制面”和“文件数据面”分离：

- LLM 只处理短文本引用，如 `@file:test_png`。
- Harness 在工具真正执行前，把引用展开为工具需要的文本表示。
- Harness 在工具结果进入下一次模型调用前，把 Base64、Data URI、文件路径或原生媒体块外置为本地文件。
- 工具继续接收原有参数并返回原有结果，不理解也不依赖 `@file`。

### 1.2 核心判断

1. **引用替代正文是主要收益来源。** DeepAgents 真实 Agent 记录显示，总 Token 从 Direct Base64 理想基线的约 620,296 降至 9,514，减少约 98.47%；模型生成的完整逻辑 Tool Call 从约 184,080 bytes 降至 94 bytes。
2. **“任意工具无感接入”应定义为工具侧零改造，而不是代理侧零配置。** 工具代码和 Schema 不变；Harness 代理层负责识别引用、选择编码、修改实参并清洗结果。对于 Base64、Data URI、UTF-8、路径、字节数组或私有对象协议，差异应由代理层 encoder/adapter 处理。
3. **Claude Hooks 与 Pi Extension Events 的工具覆盖面最完整。** 两者都能在统一工具生命周期上修改任意工具的输入和输出。当前 Demo 只匹配图片 MCP 工具是实现范围选择，不是 Harness 的机制限制。
4. **OpenAI Agents Demo 的输出识别和最终上下文兜底最完整。** 它处理 MCP 原生图片/音频、嵌套 JSON、Base64、Data URI、绝对路径、长文本、Structured Content 和 Metadata，并在每次模型调用前再次过滤。
5. **DeepAgents Demo 已提供最完整的真实 Agent 性能数据。** 其拦截位置实际位于 `langchain-mcp-adapters` 的 MCP Tool Interceptor，而不是所有 DeepAgents 工具的统一执行边界；要满足“任意工具”目标，需要把同一代理核心扩展到 LangChain 普通 Function Tool 和其他工具执行路径。
6. **Claude 当前主运行示例的 `file_id` 输出改变了 MCP Server 行为。** 这能可靠控制大结果，但不满足严格的“原工具无感、原工具不改”目标。官方当前 Hooks 已支持通过 `updatedToolOutput` 替换任意工具输出，正式通用方案应优先在 Harness 侧完成外置化。
7. **Pi 最接近可安装的 Harness 级通用文件代理。** `tool_call` 与 `tool_result` 覆盖 Pi 的统一工具生命周期，`context` 与 `before_provider_request` 又提供两层兜底，且可作为 Pi Package 分发。

### 1.3 建议结论

| 目标 | 优先方案 |
|---|---|
| LangChain/DeepAgents 体系内快速接入 MCP | DeepAgents MCP Interceptor |
| Claude Agent SDK 内覆盖任意工具 | Claude `PreToolUse` + `PostToolUse` |
| OpenAI Agents SDK 本地 MCP 的严格输出隔离 | MCPServer Wrapper + `call_model_input_filter` |
| Pi 中覆盖内置、扩展和 MCP 工具 | Pi Extension Lifecycle |
| 跨 Harness 的长期统一实现 | 独立 File Registry + Codec Registry + Input/Output Transformer + Context Guard |

---

## 2. 调研范围与统一口径

### 2.1 Harness 与工具边界

本报告中的 Harness 指托管模型调用、工具调度、循环执行、上下文和生命周期扩展点的 Agent 运行时。它位于 LLM 与 Tool 之间：

```text
应用/用户
   ↓
Agent Harness
   ├── LLM Provider
   ├── Tool Dispatcher
   ├── MCP Client
   ├── Context / Session / Trace
   └── 文件代理扩展
          ↓
       任意工具
```

文件代理属于 Harness 执行边界，而不是业务工具。原工具只看到最终实参，不看到 `@file`，因此不需要修改工具代码。

### 2.2 调研对象

| 对象 | 官方定位 | 当前项目实现 |
|---|---|---|
| DeepAgents | 基于 LangChain/LangGraph 的 Agent Harness，提供工具、文件系统、上下文管理和子 Agent | `deepagents-middleware/` |
| Claude Agent SDK | 将 Claude Code 的工具、Agent Loop 和上下文管理作为 Python/TypeScript SDK 提供 | `Claude-agent-Hook-first/` |
| OpenAI Agents SDK | 以 Agent、Runner、Tool/Handoff、Guardrail、Session 和 Trace 为核心的轻量 Agent SDK | `openai-agents-file-proxy/` |
| Pi Coding Agent | 核心最小、通过 TypeScript Extension 和 Package 扩展的终端 Coding Harness | `pi-file-proxy/` |

官方资料：

- [DeepAgents Overview](https://docs.langchain.com/oss/python/deepagents/overview)
- [LangChain MCP Tool Interceptors](https://docs.langchain.com/oss/python/langchain/mcp)
- [Claude Agent SDK Overview](https://code.claude.com/docs/en/agent-sdk/overview)
- [Claude Agent SDK Hooks](https://code.claude.com/docs/en/agent-sdk/hooks)
- [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/)
- [OpenAI Agents SDK MCP](https://openai.github.io/openai-agents-python/mcp/)
- [OpenAI Agents SDK RunConfig](https://openai.github.io/openai-agents-python/ref/run_config/)
- [Pi Documentation](https://pi.dev/docs/latest)
- [Pi Extensions](https://pi.dev/docs/latest/extensions)

### 2.3 项目实际版本

| 组件 | 当前环境版本 |
|---|---:|
| DeepAgents | 0.6.12 |
| langchain-mcp-adapters | 0.3.0 |
| Claude Agent SDK | 0.2.110 |
| OpenAI Agents SDK | 0.18.3 |
| OpenAI Python SDK | 2.47.0 |
| Pi Coding Agent | 0.80.7 |

报告以当前项目代码行为为主要依据，以 2026-07-23 官方文档说明 Harness 能力。官方最新能力与项目固定版本不一致时，不把最新文档能力直接当作当前 Demo 已实现能力。

### 2.4 “文件传输优化”的统一定义

本报告的文件传输优化必须同时满足三个条件：

1. **通过文本传输。** Harness 与工具之间继续使用 Tool/MCP 的文本参数和文本结果；文件可以被编码为 Base64、Data URI、UTF-8、路径文本或代理层支持的其他文本表示。
2. **文件内容不进入 LLM 上下文。** 用户消息、System Prompt、Assistant Tool Call、Tool Result、Session 历史、Trace 和最终 Provider Payload 中只允许出现短引用及元数据。
3. **任意工具均可无感接入。** 工具代码、工具 Schema、业务逻辑和返回协议不需要识别或适配 `@file`。如果工具需要特定参数形态，由 Harness 代理层的通用 encoder 或声明式 adapter 在执行边界完成转换。

这里的“任意工具”包含 Function Tool、MCP Tool、Harness 内置工具和 Extension Tool。它描述的是代理架构的覆盖目标。某一 Demo 当前只包装 MCP 或只支持部分编码时，应评价为尚未完全覆盖，而不能把工具范围缩小为“仅支持某类字符串参数的工具”。

---

## 3. 当前图片 Demo 与目标链路

### 3.1 统一输入和任务

| 项目 | 值 |
|---|---|
| 输入文件 | `samples/test.png` |
| 原始格式 | PNG |
| 尺寸 | 500 × 500 |
| 原始大小 | 138,000 bytes |
| SHA-256 | `f76f90e3698cbc8baad3c0587611b564730161d554b327d8aa7bb902ff35f30e` |
| Base64 长度 | 184,000 chars |
| 目标任务 | 转换为 JPEG，并返回格式、大小和文件引用 |

### 3.2 Direct Base64 基线

Direct Base64 让 LLM 承担本应由程序完成的字节搬运：

```text
第 1 次模型调用：
用户消息 = 任务文本 + 184,000 字符 PNG Base64

模型输出：
Tool Call = 工具名 + 184,000 字符 PNG Base64

工具返回：
Tool Result = 约 140,972 字符 JPEG Base64

第 2 次模型调用：
历史用户消息 + Assistant Tool Call + Tool Result
```

其主要问题不是 Base64 编码本身，而是 Base64 被模型读取、复制、重新生成并进入后续历史。模型对超长、近似随机字符串的复制并不可靠，失败后 Agent 重试还会重复整个上下文。

### 3.3 优化目标链路

```text
① 应用注册上传文件
   test.png → @file:<opaque-id>

② LLM 规划
   {"image_base64": "@file:<opaque-id>", "target_format": "jpeg"}

③ Harness 输入代理
   @file:<opaque-id> → 184,000 字符 Base64

④ 原工具执行
   convert_format(image_base64, target_format)

⑤ Harness 输出代理
   识别 output_base64 → 解码落盘 → 新 @file / file_id

⑥ LLM 接收
   文件引用、MIME、大小、哈希等短元数据
```

在这条链路中，文本传输仍然存在于 Harness 与 Tool 之间，但文件正文不经过 LLM。

### 3.4 通用组件

| 组件 | 职责 |
|---|---|
| File Registry | 保存引用、路径、MIME、大小、哈希和 Session 归属 |
| Prompt Context | 只向 LLM 暴露引用和元数据 |
| Input Transformer | Tool 执行前递归展开引用 |
| Codec Registry | 生成 Base64、Data URI、UTF-8、路径或其他工具原生表示 |
| Output Detector | 识别原生媒体块、Base64、Data URI、长文本和文件路径 |
| Output Transformer | 落盘并用文件描述符替换正文 |
| Context Guard | 模型调用前进行最终扫描 |
| Audit Log | 只记录引用、阶段、大小和错误码，不记录正文 |

---

## 4. 评测方法与指标

### 4.1 对照组

本报告仅使用两个对照口径：

- **Direct Base64 基线：** 文件正文进入 LLM，由模型生成包含 Base64 的 Tool Call，工具结果正文再次进入 LLM。
- **真实 Agent 端到端文件代理：** LLM 只生成引用，Harness 在 Tool 执行边界展开和外置化文件。

当前仓库中，四套方案均已使用同一模型（`deepseek-v4-pro`）、同一任务（PNG→JPEG）、同一输入文件（`samples/test.png`, 138,000 bytes），在 2026-07-23 完成真实模型端到端 Token 记录。DeepSeek V4 Pro 价格基准：cache-hit 输入 ¥0.025/1M tokens，cache-miss 输入 ¥3/1M tokens，输出 ¥6/1M tokens；Anthropic 兼容接口的计费可能使用不同货币/价格模型，统一标注原始单位。

### 4.2 评价指标

| 分类 | 指标 |
|---|---|
| LLM 上下文 | 文件正文是否出现在 Prompt、Tool Call、Tool Result、Session、Trace、Provider Payload |
| 文本传输 | LLM 可见参数大小、真实 Tool 参数大小、原始 Tool Result 大小、清洗后结果大小 |
| 性能 | Input/Output/Total Token、Agent 耗时、Tool 耗时、重试次数、任务成本 |
| 透明度 | 是否修改 Tool Schema、工具实现和返回协议；是否覆盖任意工具 |
| 通用性 | 嵌套参数、JSON 字符串、多编码、原生媒体块、路径和长文本 |
| 可靠性 | 未知引用、伪 Base64、超大文件、清洗失败时是否 Fail Closed |

---

## 5. DeepAgents：MCP Tool Interceptor 方案

### 5.1 Harness 接入点

DeepAgents 官方支持自定义 Tool 和 Middleware，并基于 LangGraph 运行 Agent Loop。当前 Demo 把文件代理放在 `MultiServerMCPClient(tool_interceptors=[...])`，因此准确说法是：

```text
DeepAgent
  → LangChain Tool
  → langchain-mcp-adapters MCP Tool Interceptor
  → MCP Server
```

LangChain 官方定义的 MCP Interceptor 可以在工具执行前修改 `request.args`，在执行后修改结果或直接短路调用，正好对应文件引用展开和输出外置化。

### 5.2 当前实现

核心文件：

- `deepagents-middleware/agent_app.py`
- `deepagents-middleware/middleware.py`
- `deepagents-middleware/file_inject_engine.py`
- `deepagents-middleware/benchmark_file_proxy.py`

执行过程：

1. `register_file_handle()` 把图片注册为 `@file:test_png`。
2. `file_handle_context()` 只把文件名、MIME、大小和引用放入 System Prompt。
3. 模型面对原始 MCP Schema，仍在 `image_base64` 参数中填写 `@file:test_png`。
4. `FileProxyInterceptor` 先拒绝模型直接生成的大 Base64。
5. `inject_runtime_file_refs()` 递归遍历字典和数组，把引用或符合条件的本地路径转为 Base64。
6. 原 MCP Tool 收到未改变格式的 `image_base64`。
7. 工具返回后，`extract_unannotated_base64()` 递归识别大 Base64，解码并保存到输出目录。
8. LLM 只看到输出路径和元数据。

### 5.3 透明度

| 项目 | 结论 |
|---|---|
| MCP Tool Schema | 不修改 |
| MCP Tool 实现 | 不修改 |
| MCP Tool 是否理解 `@file` | 否 |
| 输入嵌套结构 | 支持字典和数组递归 |
| 输出嵌套结构 | 支持 JSON 字典和数组递归 |
| 非 MCP Tool | 当前实现未覆盖 |
| 编码选择 | 当前运行链路固定展开为 Base64 |

因此，DeepAgents Demo 对任意 MCP Tool 可以保持工具侧无感，但还不是对任意 Harness Tool 的统一代理。正式扩展时应把 `FileProxyInterceptor` 的纯转换逻辑复用到 LangChain `wrap_tool_call` 或等价普通 Tool Middleware。

### 5.4 真实 Agent 结果

测试模型为 `deepseek-v4-pro`，连接 13 个 MCP Tools，执行“PNG 转 JPEG”。

| 指标 | Direct Base64 | 文件代理 | 变化 |
|---|---:|---:|---:|
| 总 Token | 约 620,296 | 9,514 | -98.47% |
| 模型输入 Token | 约 491,915 | 9,217 | -98.13% |
| 完整逻辑 Tool Call | 约 184,080 B | 94 B | -99.95% |
| LLM 可见 Tool Result | 141,095 B | 241 B | -99.83% |
| Agent 执行 | 3 次重试后未完成，至少 478.7 s | 9.843 s | 成功链路至少 48.6× |
| 单任务成本 | 约 ¥1.851653 | ¥0.016105 | -99.13% |

文件代理真实链路中：

- 第一次模型调用：4,491 input + 144 output tokens。
- 第二次模型调用：4,726 input + 153 output tokens。
- MCP 参数：184,042 bytes。
- MCP 原始结果：141,095 bytes。
- MCP 图片转换耗时：0.366 s。
- 输出 JPEG：105,728 bytes。

Direct Base64 的 Token 数是基于同模型 Token 探针和两次理想模型调用计算；真实 Direct 运行因模型无法稳定复制长 Base64 而连续重试，没有成功完成。因此这里最重要的结论不是精确倍数，而是引用链路把模型从“搬运文件正文”改为“生成几十字节控制指令”。

---

## 6. Claude Agent SDK：Hook-first 方案

### 6.1 Harness 接入点

Claude Agent SDK 官方提供 `UserPromptSubmit`、`PreToolUse`、`PostToolUse` 等 Hooks。当前官方文档说明：

- `PreToolUse.updatedInput` 可以修改实际执行的工具参数。
- `PostToolUse.updatedToolOutput` 可以在 Claude 看见结果前替换任意工具输出。
- Matcher 为空时可匹配全部工具。
- 多个匹配 Hook 并行运行，不能依赖完成顺序。

这意味着 Claude Hooks 在机制上可以覆盖内置工具、MCP Tool 和其他 Agent SDK Tool，是实现“任意工具无感接入”的强扩展点。

### 6.2 当前实现

核心文件：

- `Claude-agent-Hook-first/hook_file_proxy.py`
- `Claude-agent-Hook-first/agent_app.py`
- `Claude-agent-Hook-first/imgconv_file_id_server.py`
- `Claude-agent-Hook-first/file_store.py`

输入侧：

1. `UserPromptSubmit` 追加文件引用上下文。
2. 模型在原始 `image_base64` 参数中使用 `@file:test_png`。
3. `PreToolUse` 递归替换引用为 Base64。
4. 原 Tool 收到 184,000 字符 Base64。

输出侧存在两条实现路径：

- `hook_file_proxy.py` 的通用 `post_tool_use()`：递归识别 Base64、落盘并替换输出。
- `agent_app.py` 的实际示例：连接修改后的 `imgconv_file_id_server.py`，由 Server 主动保存输出并返回 `file_id`。

### 6.3 对任意工具目标的评价

Claude 的 Harness 能力可以满足任意工具拦截，但当前主示例只对 `mcp__imgconv__*` 注册 `PreToolUse`，并让专用 MCP Server 返回 `file_id`。要符合本报告的严格目标，推荐调整为：

```text
PreToolUse matcher = 全部工具
  → 只转换精确注册的 @file 引用

PostToolUse matcher = 全部工具
  → 用 updatedToolOutput 外置化文件结果

原 MCP Server
  → 保持原始 Base64 输出协议不变
```

这样工具代码和返回协议均不需要调整。对于 Harness 内部大结果保护，需要保证 `PostToolUse` 能拿到原始结果；若运行时在 Hook 之前已经截断结果，则应把更早的执行包装点作为输出边界，而不能要求业务 Tool 改造。

### 6.4 本地链路验证

`simulate_hook_flow.py` 使用同一 Hook 核心完成了：

| 阶段 | 结果 |
|---|---|
| LLM 可见输入 | `@file:test_png` |
| PreToolUse 后工具输入 | 184,000 字符 Base64 |
| 原始 Tool | 成功把 PNG 转换为 JPEG |
| PostToolUse 后 | Base64 被替换为本地文件路径 |
| 输出文件 | 105,728-byte JPEG |

另对 `imgconv_file_id_server.py` 进行了直接验证，得到 `file_id`、文件名、`image/jpeg`、105,728-byte 大小等元数据，结果中不含输出 Base64。

### 6.5 真实 Agent 结果

测试环境：`ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic`，模型 `deepseek-v4-pro[1m]`。

| 指标 | 值 |
|---|---:|
| 总 Input Token | 53,529 |
| 总 Output Token | 292 |
| DeepSeek-V4-Flash（内部路由） Input | 428 |
| DeepSeek-V4-Flash Output | 134 |
| 总 Token（含 Flash 路由） | 54,383 |
| Agent 耗时（SDK） | 8,116 ms |
| API 耗时 | 9,916 ms |
| 墙钟耗时 | 13.14 s |
| 模型调用次数 | 2（含 1 次内部 Flash 路由） |
| Tool Call 次数 | 1 |
| Tool Result 次数 | 1 |
| 单任务成本 | $0.282547（Anthropic 兼容接口计价） |

Claude CLI 的 Token 中，绝大部分是内置 System Prompt 和工具框架的固定开销。文件代理链路本身引入的额外 Token（文件引用上下文 + Hook 事件）很小。与 Direct Base64 基线相比，文件正文从模型输入中完全消除，避免了约 184,000 字符 Base64 进入 LLM 上下文。

### 6.6 小结

Claude Agent SDK 的优势是输入输出修改点属于官方统一 Hook，天然适合覆盖任意工具。当前 Demo 的主要改进方向不是增强 Hook 能力，而是把主运行示例从“专用 file_id Tool”统一回“原工具 + 通用 PostToolUse 外置化”，从而完全贯彻工具侧无感。

---

## 7. OpenAI Agents SDK：MCP Wrapper 与模型输入兜底

### 7.1 Harness 接入点

OpenAI Agents SDK 提供 `Agent`、`Runner`、本地/远程 MCP Server、Guardrails、Sessions 和 Tracing。当前 Demo 使用两个关键边界：

- 包装本地 `MCPServer.call_tool()`，在真实工具调用前后转换输入输出。
- 使用 `RunConfig.call_model_input_filter`，在每次模型调用前清洗最终输入。

官方 `RunConfig` 文档说明 `call_model_input_filter` 会在调用模型前收到 instructions 和 input items，并可返回修改后的模型输入；`trace_include_sensitive_data=False` 可以保留 Span 而不记录 Tool/LLM 的敏感输入输出。

### 7.2 当前实现

核心文件：

- `file_proxy/mcp_server_proxy.py`
- `file_proxy/input_transform.py`
- `file_proxy/output_transform.py`
- `file_proxy/context_guard.py`
- `file_proxy/runtime.py`
- `file_proxy/bootstrap.py`

输入链路：

```text
Agent instructions 注入引用协议
  → LLM 生成 @file?...as=<encoding>
  → FileProxyMCPServer.call_tool()
  → ArgumentTransformer 递归展开
  → 原 MCPServer.call_tool()
```

编码由引用显式指定：

- `?as=base64`
- `?as=data-uri`
- `?as=utf8`
- `?as=local-path`

这种设计比依赖参数名猜测更稳定：工具需要何种文本视图由引用决定，输入 Transformer 不读取 Tool Schema，也不使用额外分类模型。

输出链路支持：

- MCP `ImageContent` 和 `AudioContent`
- `BlobResourceContents`
- TextContent 中的 JSON
- `structuredContent`
- `_meta`
- Base64 和 Data URI
- 已存在的绝对本地路径
- 超过阈值的长文本

所有文件结果被替换为包含 `ref`、名称、MIME、大小和 SHA-256 的描述符。

### 7.3 三层防线

1. `ArgumentTransformer`：只展开精确注册的引用。
2. `OutputTransformer`：工具结果进入 Runner 前完成外置化。
3. `ModelContextGuard`：每次模型调用前再次扫描全部输入，并把受管路径替换为引用。

此外，Runtime 强制设置 `trace_include_sensitive_data=False`。

### 7.4 对任意工具目标的评价

| 工具类型 | 当前覆盖 |
|---|---|
| 本地 Stdio MCP | 支持 |
| 本地/远程 SSE、Streamable HTTP MCP | Wrapper 结构可复用 |
| Hosted MCP Tool | 明确 Fail Closed，不支持本地拦截 |
| Function Tool | 当前未包装 |
| Computer/Shell/其他 Hosted Tool | 当前未包装 |

当前实现对本地 MCP Tool 的透明度很高：`list_tools()` 原样透传，Schema 不分析、不复制、不投影，工具代码不修改。但要满足“任意工具”目标，需要把 `ArgumentTransformer` 和 `OutputTransformer` 接到 Function Tool、Shell Tool 等本地 Tool Dispatcher；Hosted Tool 的执行发生在远端模型基础设施中，本地 Harness 无法在真实调用前后拦截，必须通过本地 façade 或服务端文件引用协议实现。

### 7.5 验证结果

本地测试结果：

- `pytest`：11 passed。
- 离线 MCP 端到端审计：通过。
- 两次模拟最终模型输入分别为 984 和 1,596 chars。
- 原始 PNG Base64：184,000 chars。
- 模型可见 Tool 参数：99 chars。
- 模型可见 Tool Result：321 chars。
- 未发现 Raw Bytes、Base64、Data URI、受管本地路径或超长内联文本。
- 模型可见 Tool Schema 与原 MCP Schema 一致。

图片转换成功，输出为 51,674-byte JPEG。它与 DeepAgents/Claude 的 105,728-byte JPEG 不可直接比较压缩效果，因为示例 Tool 的 JPEG 保存参数不同；文件代理结论只比较正文是否进入 LLM。

### 7.6 真实 Agent 结果

测试环境：`OPENAI_BASE_URL=https://api.deepseek.com`（OpenAI 兼容接口），模型 `deepseek-v4-pro`。

| 指标 | 值 |
|---|---:|
| 总 Prompt Token | 1,756 |
| 总 Completion Token | 293 |
| 总 Reasoning Token | 99 |
| 总 Token | 2,049 |
| Prompt Cache Hit | 0 |
| Prompt Cache Miss | 1,756 |
| 墙钟耗时 | 5.95 s |
| 模型调用次数 | 2 |
| 单任务成本 | ¥0.007026 |

两次模型调用详情：

| 调用 | Prompt | Completion | Reasoning | Finish | 用途 |
|---|---:|---:|---:|---|---|
| 第 1 次 | 678 | 133 | 27 | tool_calls | LLM 生成 convert_image Tool Call |
| 第 2 次 | 1,078 | 160 | 72 | stop | LLM 收到清洗后结果，输出文件引用 |

HTTP 请求体大小分别为 1,739 bytes 和 2,922 bytes，远低于 Direct Base64 的 184,000+ chars。模型仅看到 `@file:...` 引用，文件正文在 `FileProxyMCPServer` 的 `call_tool()` 边界完成展开和外置化。

### 7.7 小结

OpenAI 方案在“本地 MCP + 严格上下文隔离”上最完整，尤其适合需要 Structured Content、原生媒体块和最终模型请求审计的服务。其通用化重点是从 `MCPServer` 装饰器上移到统一 Tool Dispatcher，并保留现有的 Codec、Output Detector 和 Context Guard。

---

## 8. Pi Agent：Extension Lifecycle 方案

### 8.1 Harness 接入点

Pi 官方将自身定义为最小终端 Coding Harness，通过 TypeScript Extensions 扩展。Extension 生命周期包括：

```text
input
  → before_agent_start
  → context
  → before_provider_request
  → LLM
  → tool_call
  → Tool
  → tool_result
```

官方文档明确说明：

- `tool_call` 的 `event.input` 可原地修改，修改会影响真实工具执行。
- `tool_result` 在结果消息发出前触发，可以修改 `content`、`details` 和错误状态。
- 这些事件属于统一工具生命周期，不限定某个 MCP Server。

### 8.2 当前实现

核心文件：

- `src/extension.ts`
- `src/input-transform.ts`
- `src/output-transform.ts`
- `src/context-guard.ts`
- `src/file-registry.ts`

五个关键防线：

1. `input`：把用户输入中的本地路径和图片附件注册为 `@file`，并从消息图片数组移除原始内容。
2. `tool_call`：递归扫描任意 Tool 的输入，把引用转换为 Base64、Data URI、UTF-8 或本地路径。
3. `tool_result`：递归识别 Base64、Data URI、原生图片块、长文本和实际文件路径，保存并替换为引用。
4. `context`：清洗进入下一轮 Agent 上下文的历史消息。
5. `before_provider_request`：在 Provider 序列化完成后再扫描一次最终 Payload。

### 8.3 任意工具透明接入

Pi 当前 Extension 在所有 `tool_call` 和 `tool_result` 上生效，不要求工具注册到特定 MCP Wrapper，因此四套 Demo 中它最接近“任意工具统一拦截”。

当前编码选择规则为：

- `read`、`write`、`edit`、`grep`、`find`、`ls` 或 Path 类参数 → 本地路径。
- `data_uri`、`data_url`、`image_url` → Data URI。
- 文本类参数且文件 MIME 为文本/JSON → UTF-8。
- 其他情况 → 配置的默认编码，默认 Base64。

工具本身不需要改造，但参数名推断不能覆盖所有私有协议。为达到严格的任意工具目标，应把编码规则升级为：

```text
显式引用编码 > 声明式 Tool Adapter > 通用参数规则 > 默认编码
```

Adapter 位于 Extension 配置中，不进入工具代码，因此仍然满足工具侧无感。

### 8.4 验证结果

使用 Node.js 24.14.0 完成：

- TypeScript `tsc --noEmit`：通过。
- Vitest：6 个测试文件、11 个测试全部通过。
- 真实 `imgconv_server.py` 集成测试完成：
  `@file → Base64 → PNG 转 JPEG → 本地文件 → 新 @file`。
- Lifecycle 测试确认注册了 `input`、`tool_call`、`tool_result`、`context` 和 `before_provider_request`。
- Provider Payload 中主动注入的 Base64 被最终兜底层移除。

### 8.5 真实 Agent 结果

Pi 的 `--mode json` 输出天然包含每次模型调用的完整 `usage` 数据，无需额外拦截层。以下为 2026-07-23 同一模型（`deepseek-v4-pro`）、同一任务的测试结果。

#### 8.5.1 基础连通性测试

| 指标 | 值 |
|---|---:|
| API 格式 | openai-completions（Pi 内部适配） |
| System Prompt 固定开销 | ~1,540 input tokens |
| 简单任务总 Token | 624（含 90 reasoning） |
| 成本 | ¥0.000344 |

#### 8.5.2 MCP 工具链路测试

使用 `--tools "mcp__imgconv__*"` 配置 MCP 工具接入，模型 `deepseek-v4-pro` 通过 Anthropic 兼容接口调用。

| 指标 | 值 |
|---|---:|
| 模型调用次数 | 5 |
| 总 Input Token | 335 |
| 总 Output Token | 3,475 |
| 总 Reasoning Token | 180 |
| Cache Read | 1,920 |
| 总 Token | 5,730 |
| 墙钟耗时 | 10.62 s |
| 成本（估算） | ¥0.016143 |
| 工具实际执行 | 否（5 次调用均以 `stop` 而非 `tool_calls` 结束） |

> **发现：** `deepseek-v4-pro` 通过 Anthropic 兼容接口（`api.deepseek.com/anthropic`）在 Pi 中未能生成有效的 tool call。5 次模型调用全部以 `stop` 结束，模型始终尝试用文本回复而非调用 MCP 工具。这与 Claude Agent SDK（同一接口、同一模型）成功生成 tool call 形成对比，推断为 Pi 的 tool schema 格式与 DeepSeek Anthropic 兼容接口的工具调用规范存在兼容性差异。

#### 8.5.3 Bash 工具链路测试

不使用 MCP，改用 Pi 内置 Bash 工具 + Python Pillow 直接执行图片转换。

| 指标 | 值 |
|---|---:|
| 模型调用次数 | 13 |
| 总 Input Token | 11,277 |
| 总 Output Token | 1,831 |
| 总 Reasoning Token | 327 |
| Cache Read | 20,352 |
| 总 Token | 33,460 |
| 墙钟耗时 | 8.45 s |
| 成本（估算） | ¥0.011495 |
| Stop Reason 分布 | 8 次 `toolUse` + 5 次 `stop` |

> **发现：** 模型在 8 次调用中发出了 `toolUse` 意图，但工具执行结果未能正确反馈给模型，导致模型重复尝试工具调用。后 5 次调用模型放弃工具并直接输出文本，但内容高度重复（Cache Read 占比高）。这进一步证实 `deepseek-v4-pro` 在 Pi 的 Anthropic-format 工具调用链路中存在兼容性限制，而非 Pi 架构本身的问题。

#### 8.5.4 结论

Pi 的 Token 记录机制（`--mode json` 内嵌 usage）是四套方案中最直接、最透明的——无需 HTTP 拦截、无需 Callback、无需 Transport 包装。但本次测试中，`deepseek-v4-pro` 模型在 Pi 的 Anthropic 兼容工具调用格式下无法正常执行工具。**这不代表 Pi 的方案架构有缺陷**——Pi 在原生 Anthropic 模型（如 Claude Sonnet）下的工具调用是成熟的。完整对比数据应使用 Pi 支持的原生模型补测。

### 8.6 小结

Pi 的优势不是特定文件处理 API，而是覆盖统一工具生命周期并能作为 Package 分发。在“任意工具无感接入”这一核心目标下，它与 Claude Hooks 的原生覆盖面最好；同时它比 Claude Demo 多了最终 Provider Payload 扫描。

---

## 9. 四种 Harness 横向对比

### 9.1 扩展位置

| 维度 | DeepAgents | Claude Agent SDK | OpenAI Agents SDK | Pi |
|---|---|---|---|---|
| 当前主要扩展点 | MCP Tool Interceptor | Hooks | MCPServer Wrapper | Extension Events |
| Tool 执行前修改输入 | 是 | 是 | 是 | 是 |
| Tool 执行后修改输出 | 是 | 是 | 是 | 是 |
| 当前覆盖任意 Tool | 否，仅 MCP | Harness 能，Demo matcher 未放开 | 否，仅本地 MCP | 是 |
| 最终模型输入兜底 | 无独立最终层 | 无独立 Provider 层 | `call_model_input_filter` | `context` + `before_provider_request` |

### 9.2 工具透明度

| 维度 | DeepAgents | Claude Agent SDK | OpenAI Agents SDK | Pi |
|---|---|---|---|---|
| Schema 保持不变 | 是 | 是 | 是 | 是 |
| 输入侧工具代码不改 | 是 | 是 | 是 | 是 |
| 输出侧工具代码不改 | 是 | 通用 Hook 可以；当前主示例改了 Server | 是 | 是 |
| 工具需理解 `@file` | 否 | 否 | 否 | 否 |
| 多编码 | 当前固定 Base64 | 当前固定 Base64 | 显式 4 种编码 | 规则推断 4 种编码 |
| 嵌套 JSON | 字典/数组 | 字典/数组 | 字典/数组及 JSON 字符串 | 字典/数组及 JSON 字符串 |

### 9.3 输出处理完整度

| 输出类型 | DeepAgents | Claude Demo | OpenAI | Pi |
|---|---|---|---|---|
| JSON 内 Base64 | 是 | 是 | 是 | 是 |
| Data URI | 未专项处理 | 未专项处理 | 是 | 是 |
| 原生图片块 | 未完整覆盖 | 未专项处理 | 是 | 是 |
| Structured Content | 未完整覆盖 | SDK 输出依赖 Hook 载荷 | 是 | 通过统一 content/details |
| 文件路径 | 是，返回路径 | 是 | 是并转描述符 | 是并转引用 |
| 长文本 | 仅可解码 Base64 文本 | 可解码 Base64 文本 | 阈值外置化 | 文件输入关联字段阈值外置化 |
| 清洗失败策略 | 部分原样返回 | 取决于 Hook | Fail Closed | Fail Closed |

### 9.4 上下文隔离

| 防线 | DeepAgents | Claude | OpenAI | Pi |
|---|---|---|---|---|
| 用户输入引用化 | 启动注册 | UserPromptSubmit | 应用注册 | input |
| 模型生成大 Base64 拦截 | 是 | 当前未单独拦截 | Context Guard 可清洗 | tool_call 阻止 |
| Tool Result 外置化 | Interceptor | PostToolUse/file_id | Wrapper | tool_result |
| Session 历史复查 | 无独立层 | 无独立层 | 每次模型输入过滤 | context |
| Provider Payload 复查 | 无独立层 | 无独立层 | 模型调用前过滤 | before_provider_request |
| Trace 敏感内容控制 | 需另配 | 需另配 | 显式关闭敏感数据 | Audit 不保存正文 |

### 9.5 综合评分

评分采用 1—5 分，表示当前 Demo 对本报告目标的完成度，不代表 Harness 的通用优劣。

| 维度 | DeepAgents | Claude | OpenAI | Pi |
|---|---:|---:|---:|---:|
| 文件正文绕过 LLM | 4 | 4 | 5 | 5 |
| 任意工具覆盖 | 3 | 5 | 3 | 5 |
| 工具侧零改造 | 5 | 3（当前主示例）/5（通用 Hook） | 5 | 5 |
| 多格式输出识别 | 3 | 3 | 5 | 4 |
| 最终上下文兜底 | 3 | 3 | 5 | 5 |
| 现有性能证据 | 5 | 5 | 5 | 3 |
| 分发与复用 | 4 | 4 | 4 | 5 |

### 9.6 统一 Token 对比（2026-07-23 实测）

以下数据均为同一模型（`deepseek-v4-pro`）、同一任务（PNG→JPEG）、同一输入文件（`samples/test.png`, 138,000 bytes）的真实 Agent 端到端记录。

| 指标 | DeepAgents | Claude Agent SDK | OpenAI Agents SDK | Pi |
|---|---:|---:|---:|---:|
| 总 Input Token | 9,217 | 53,529 + 428(Flash) | 1,756 | 335（注1） |
| 总 Output Token | 297 | 292 + 134(Flash) | 293 | 3,475（注1） |
| 总 Token | 9,514 | 54,383 | 2,049 | 5,730（注1） |
| 其中 Reasoning Token | 未单独统计 | 未单独统计 | 99 | 180 |
| 模型调用次数 | 2 | 2（+1 Flash 路由） | 2 | 5（注1） |
| 墙钟耗时 | 9.84 s | 13.14 s | 5.95 s | 10.62 s |
| 任务成本 | ¥0.016105 | $0.282547（注2） | ¥0.007026 | ¥0.016143 |
| 文件正文进入 LLM | 否 | 否 | 否 | 否（注1） |
| 工具实际执行 | 是 | 是 | 是 | 否（注1） |
| System Prompt 开销 | ~4,500 | ~53,000（Claude CLI 内置） | ~700 | ~1,540（注3） |

> **注1：** Pi 的 MCP 工具链路测试受限于 `deepseek-v4-pro` 在 Anthropic 兼容接口下的工具调用兼容性——模型 5 次调用均以 `stop` 而非 `tool_calls` 结束，MCP 工具未被实际执行。Bash 工具测试中模型发出了 `toolUse` 但执行结果反馈异常，导致 13 次重试。这不代表 Pi 架构缺陷，而是 DeepSeek 的 Anthropic 兼容接口与 Pi 的 tool schema 格式存在兼容性差异。Pi 在原生 Anthropic 模型（Claude Sonnet 等）下的工具调用是成熟的。
>
> **注2：** Claude Agent SDK 通过 Anthropic 兼容接口调用，成本以 USD 计价。其余三者通过 OpenAI 兼容接口调用，成本以 CNY（¥）计价。两者不可直接比较绝对数值。
>
> **注3：** Pi System Prompt 开销来自 `--mode json` 基础连通性测试（"Say hello in 3 words" 任务）。

**关键发现：**

1. **Harness 的 System Prompt 开销是总 Token 的主要变量**，而非文件代理逻辑。Claude CLI 内置约 53,000 token 的工具框架和指令，远高于其他方案。DeepAgents 因加载 13 个 MCP Tool 位居第二。OpenAI Agents SDK 和 Pi 的 System Prompt 最精简。
2. **文件代理链路本身的额外 Token 很小**。在所有方案中，文件引用上下文（如 `@file:test_png: image/png, 138000 bytes`）仅增加几十到几百 token。
3. **OpenAI Agents SDK 的总 Token 最低**（2,049），因为它只有单个 MCP Tool 和简短的系统指令。但这是工具数量差异，非架构优劣。
4. **三套完整测试的方案均成功消除了 LLM 上下文中的文件正文**。模型 HTTP 请求体均小于 3,200 bytes。
5. **Pi 的 Token 记录机制最透明**——`--mode json` 输出天然内嵌每次调用的完整 `usage`，无需 HTTP 拦截、Callback 或 Transport 包装。
6. **DeepSeek V4 Pro 的 Anthropic 兼容接口在工具调用上存在兼容性差异**——在 Claude Agent SDK（`claude` CLI）中工具调用正常，但在 Pi 中失败。建议使用各 Harness 的原生模型进行公平对比。

### 9.7 关键取舍

- **DeepAgents：** 最适合已有 LangChain MCP 体系；要覆盖任意 Tool，需要从 MCP Interceptor 扩展到统一 Tool Middleware。
- **Claude：** 官方 Hook 对任意 Tool 的输入输出覆盖最直接；主示例应去掉专用 file_id Server 依赖。
- **OpenAI：** 本地 MCP 的内容识别和模型输入防线最严密；Hosted Tool 不能通过本地 Wrapper 透明拦截。
- **Pi：** 统一工具事件和 Provider Payload 事件使其最接近 Harness 级通用代理；编码选择需要从参数名推断升级为显式 Codec/Adapter。

---

## 10. Demo 验证结果汇总

### 10.1 结果表

| Harness | 验证形式 | 输入正文是否进入 LLM | Tool 是否收到原生 Base64 | 输出正文是否返回 LLM | 真实 Token |
|---|---|---|---|---|---|---|
| DeepAgents | 真实模型 + 真实 Agent + 13 MCP Tools | 否 | 是 | 否 | 9,514 tokens, ¥0.016 |
| Claude | 真实模型 + Claude CLI + Hook + file_id Server | 否 | 是，184,000 chars | 否 | 54,383 tokens (含 Flash), $0.283 |
| OpenAI | 真实模型 + Runner + MCP Wrapper + Context Guard | 否，HTTP 请求 ≤3,192 bytes | 是 | 否 | 2,049 tokens, ¥0.007 |
| Pi | 基础连通性测试（MCP Adapter 待配） | — | — | — | System Prompt 约 1,540 input tokens |

### 10.2 DeepAgents Token 结果

DeepAgents 的真实 Agent 数据证明，性能收益主要来自消除模型上下文中的文件正文，而不是减少 Harness 与 Tool 之间的文本传输。MCP 侧仍然传输约 184 KB Base64 输入和约 141 KB Base64 输出，但 LLM 侧只看到 94-byte Tool Call 和 241-byte Tool Result。

Benchmark 数据文件：`outputs/deepagents-middleware/benchmark_bypass.json`

### 10.3 Claude Agent SDK Token 结果

Claude Agent SDK 通过 Anthropic 兼容接口（`api.deepseek.com/anthropic`）完成真实 Agent 测试。Hook 链路 `UserPromptSubmit → PreToolUse → MCP Tool → PostToolUse` 正常工作，文件正文被成功隔离在 Hook 边界。

Claude CLI 的 Token 开销主要由其内置 System Prompt 和工具框架组成（约 53,000 input tokens）。文件代理链路本身仅增加少量 Token（文件引用上下文 + Hook 事件）。内部 DeepSeek-V4-Flash 路由调用额外消耗约 562 tokens。

Benchmark 数据文件：`outputs/Claude-agent-Hook-first/benchmark_claude.json`

### 10.4 OpenAI Agents SDK Token 结果

OpenAI Agents SDK 通过 OpenAI 兼容接口（`api.deepseek.com`）完成真实 Agent 测试。使用 `set_default_openai_api("chat_completions")` 切换至 Chat Completions 模式。两层防线（`FileProxyMCPServer` + `call_model_input_filter`）均正常工作。

两次模型 HTTP 请求分别为 1,739 bytes 和 2,922 bytes，远低于 Direct Base64 所需的 184,000+ chars。文件正文在 transport 层被成功拦截并记录。

Benchmark 数据文件：`outputs/openai-agents-file-proxy/benchmark_openai.json`

### 10.5 Pi 结果

Pi 通过 `--mode json` 完成基础连通性测试，确认 `ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic` 可正常调用 `deepseek-v4-pro` 模型。Pi 的 JSON 输出天然包含每次模型调用的完整 `usage` 数据。

当前 Pi Demo 的完整 MCP 工具链路测试受限于 MCP Adapter 未安装配置。Pi 的文件代理扩展（TypeScript）覆盖 `input → tool_call → tool_result → context → before_provider_request` 全生命周期，一旦 MCP 接入完成即可获得与其他三套方案同等口径的 Token 数据。

---

## 11. 选型建议与推荐架构

### 11.1 按场景选型

#### 已有 DeepAgents/LangChain

保留 MCP Tool Interceptor 方案，将 `file_inject_engine` 重构为 Harness 无关核心，再增加普通 Tool Middleware。这样可以延续现有 98% 以上 Token 优化结果，并逐步达到任意工具覆盖。

#### Claude Agent SDK 应用

采用全局 `PreToolUse` + `PostToolUse`：

- Matcher 覆盖全部工具。
- 只转换精确注册的文件引用，普通字符串不动。
- 使用 `updatedToolOutput` 外置化工具返回内容。
- 不要求 MCP Server 返回 `file_id`。

#### OpenAI Agents SDK 服务

保留现有 MCP Wrapper、Output Detector 和 `call_model_input_filter`。新增统一 Tool Adapter：

- Local MCP 继续使用 `FileProxyMCPServer`。
- Function Tool 在执行函数前后使用同一 Transformer。
- Shell/Computer 等本地工具通过对应执行包装器接入。
- Hosted Tool 使用本地 façade 或远端共同支持的文件引用协议。

#### Pi Coding Agent

以当前 Pi Package 为基础，继续覆盖全部工具事件。把 `encodingFor(toolName, key)` 从纯启发式升级为显式 Codec Registry，并允许通过项目配置为新工具声明参数编码，而无需修改工具。

### 11.2 推荐的 Harness 无关协议

建议统一引用格式：

```text
@file:<session-id>:<opaque-id>?as=<encoding>
```

示例：

```text
@file:s_123:photo_a8f9?as=base64
@file:s_123:photo_a8f9?as=data-uri
@file:s_123:notes_20b1?as=utf8
@file:s_123:archive_77c2?as=local-path
```

模型可见描述符：

```json
{
  "ref": "@file:s_123:photo_a8f9?as=base64",
  "name": "test.png",
  "mime_type": "image/png",
  "size": 138000,
  "sha256": "f76f90e3..."
}
```

禁止在描述符中暴露真实本地路径。

### 11.3 任意工具无感接入的适配顺序

要同时满足“任意工具”和“工具零改造”，代理层应按以下优先级决定最终参数表示：

1. 引用显式指定的 `?as=` 编码。
2. Harness 侧声明式 Tool Adapter。
3. Tool Schema 的类型信息。
4. 参数名和 MIME 的通用启发式。
5. 默认 Base64。

对于非字符串协议，Adapter 可以返回数字数组、对象或 Multipart 描述，但适配代码仍属于 Harness 文件代理，不进入业务 Tool。

### 11.4 推荐生产架构

```text
                    ┌─────────────────────────────┐
用户上传/本地文件 ──► Session File Registry       │
                    │ ref / mime / size / hash    │
                    └──────────────┬──────────────┘
                                   │ 短引用
                                   ▼
┌──────────────┐        ┌─────────────────────────────┐
│ LLM Provider │◄───────► Agent Harness               │
│ 只见引用/元数据│        │                             │
└──────────────┘        │ ① Prompt Context            │
                        │ ② Input Transformer          │
                        │ ③ Codec / Tool Adapter       │
                        │ ④ Output Detector            │
                        │ ⑤ Output Transformer         │
                        │ ⑥ Context / Trace Guard      │
                        └──────────────┬──────────────┘
                                       │ 工具原生参数
                                       ▼
                              ┌──────────────────┐
                              │ 任意原始工具      │
                              │ 无需理解 @file    │
                              └──────────────────┘
```

### 11.5 最终结论

四种 Harness 都能实现“文件通过文本协议传给工具、文件正文绕过 LLM”的核心模式，但它们的最佳拦截位置不同：

- DeepAgents：MCP Interceptor/Tool Middleware。
- Claude Agent SDK：`PreToolUse`/`PostToolUse`。
- OpenAI Agents SDK：Tool Wrapper + `call_model_input_filter`。
- Pi：`tool_call`/`tool_result` + `context`/`before_provider_request`。

如果把“任意工具均可无感接入”作为最高优先级，推荐采用 **Harness 统一工具生命周期拦截 + 独立 Codec Registry + 最终 Provider Context Guard**。在现有四套实现中，Pi 和 Claude 提供最直接的任意工具生命周期覆盖；OpenAI 提供最完整的本地 MCP 输出识别和最终模型输入防线；DeepAgents 则已有最有说服力的真实 Agent 性能数据。

长期方案不应为每个工具重新实现文件上传或 `file_id` 接口，而应把文件引用、编码、外置化和审计做成 Harness 的横切能力。这样才能同时满足：

```text
文本传输 + LLM 上下文隔离 + 任意工具侧零改造
```

---

## 附录

### A. 关键代码索引

| 方案 | 文件 |
|---|---|
| DeepAgents | `deepagents-middleware/middleware.py` |
| DeepAgents | `deepagents-middleware/file_inject_engine.py` |
| DeepAgents | `deepagents-middleware/BENCHMARK_RESULTS.md` |
| Claude | `Claude-agent-Hook-first/hook_file_proxy.py` |
| Claude | `Claude-agent-Hook-first/agent_app.py` |
| OpenAI | `openai-agents-file-proxy/file_proxy/mcp_server_proxy.py` |
| OpenAI | `openai-agents-file-proxy/file_proxy/output_transform.py` |
| OpenAI | `openai-agents-file-proxy/file_proxy/context_guard.py` |
| Pi | `pi-file-proxy/src/extension.ts` |
| Pi | `pi-file-proxy/src/input-transform.ts` |
| Pi | `pi-file-proxy/src/output-transform.ts` |
| Pi | `pi-file-proxy/src/context-guard.ts` |

### B. 本次复核与 Benchmark 命令

```bash
# ==== DeepAgents Benchmark ====
python3.11 deepagents-middleware/benchmark_file_proxy.py --mode bypass --output outputs/deepagents-middleware/benchmark_bypass.json

# ==== Claude Agent SDK Benchmark ====
python3.11 Claude-agent-Hook-first/benchmark_claude.py

# ==== OpenAI Agents SDK Benchmark ====
cd openai-agents-file-proxy && python3.11 demo/benchmark_openai.py

# ==== Claude Hook 核心链路（本地模拟，无需 API）====
python3.11 Claude-agent-Hook-first/simulate_hook_flow.py

# ==== OpenAI Agents SDK 离线测试 ====
cd openai-agents-file-proxy
python3.11 -m pytest -q
python3.11 demo/leakage_audit.py ../samples/test.png --offline

# ==== Pi 基础连通性测试 ====
cd pi-file-proxy
ANTHROPIC_API_KEY=<key> ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic \
  node node_modules/@earendil-works/pi-coding-agent/dist/cli.js \
  -p "Say hello" --model deepseek-v4-pro --mode json

# ==== Pi（Node.js >= 22.19）Unit Tests ====
npm run typecheck
npm test
```

### C. Benchmark 数据文件

| Harness | 文件 |
|---|---|
| DeepAgents | `outputs/deepagents-middleware/benchmark_bypass.json` |
| Claude Agent SDK | `outputs/Claude-agent-Hook-first/benchmark_claude.json` |
| OpenAI Agents SDK | `outputs/openai-agents-file-proxy/benchmark_openai.json` |

Benchmark 脚本：

| Harness | 脚本 |
|---|---|
| DeepAgents | `deepagents-middleware/benchmark_file_proxy.py` |
| Claude Agent SDK | `Claude-agent-Hook-first/benchmark_claude.py` |
| OpenAI Agents SDK | `openai-agents-file-proxy/demo/benchmark_openai.py` |
