# 架构设计与实现

## 定位

Pi package 是分发和装载单位，extension 是加入 Pi agent loop 的运行时模块，handler 是
extension 对某个 event/hook 注册的回调。本项目的关系是：

```text
pi-file-proxy package
  └─ src/index.ts 导出 extension
       ├─ input handler
       ├─ before_agent_start handler
       ├─ tool_call handler
       ├─ tool_result handler
       ├─ context handler
       └─ before_provider_request handler
```

因此真正执行拦截的是 handlers；package 负责把这一组相关能力作为成熟产物安装和共享。
它不需要拥有 AgentSession，也不要求工具以固定方式装配。

## 运行流程

```mermaid
sequenceDiagram
    participant U as User / attachment
    participant P as Pi agent loop
    participant X as pi-file-proxy hooks
    participant L as LLM
    participant T as Any Pi/MCP tool
    participant D as Local disk

    U->>P: prompt containing local path + optional image
    P->>X: input
    X->>D: validate/register path or save attachment
    X-->>P: prompt + @file ref, images=[]
    P->>X: before_agent_start
    X-->>P: rules + safe file index
    P->>X: context
    X-->>P: sanitized messages
    P->>X: before_provider_request
    X-->>P: final sanitized payload
    P->>L: prompt, schemas, refs only
    L-->>P: tool call with @file ref
    P->>X: tool_call
    X->>D: read bytes only now
    X-->>P: mutate args to base64/data URI/text/path
    P->>T: original tool + original schema
    T-->>P: text/image result containing file bytes
    P->>X: tool_result
    X->>D: externalize bytes and register ref
    X-->>P: descriptor only
    P->>L: @file ref + metadata only
```

关键时序是：tool schema 原样进入模型，模型在字符串参数里填写 `@file:*`；Pi 在实际调用
工具前触发 `tool_call`，handler 原地修改 `event.input`。所以 schema 不需要改写，模型
不需要理解 base64，工具也不需要理解引用。

## 数据与信任边界

- `FileRecord` 是内部数据，含绝对路径；只保存在本地 registry。
- `PublicFileDescriptor` 是模型可见数据，只含 ref、文件名、MIME、大小和哈希。
- 工具调用的展开值是瞬时数据。它存在于 Pi 到工具/MCP stdio 的文本消息中，但
  `tool_call` 之前和 `tool_result` 之后都不应存在于模型上下文。
- custom session entry 不参与模型上下文，可用于本地显示路径；tool `details` 也只保存公开
  descriptor。context/provider guard 仍会扫描任何可能被序列化的对象。
- audit 只记录阶段、动作、引用、计数和截断后的错误，不记录文件内容或完整工具参数。

## 三层防线

1. 主路径：`input-transform` 与 `output-transform` 在执行边界做双向转换。
2. 上下文防线：`context-guard` 清洗消息，包括历史 tool call arguments、tool result 和
   原生图片 content block。
3. 最终防线：`before_provider_request` 扫描 provider 已组装 payload。即使其他 extension
   在较晚阶段引入内容，也会被替换。

输入侧检测到模型直接生成的大 base64/data URI 时会阻止该工具调用。输出侧若保存或清洗
失败，会返回安全错误文本并把工具结果标为错误，采用 fail-closed，绝不回退到原始内容。

## 文件与组块职责

### 根文件

- `package.json`
  - npm 元数据、Node 版本和 peer dependencies。
  - `pi.extensions` 是 Pi package 发现入口。
  - typecheck、unit/integration test 和普通 CLI demo scripts。
- `tsconfig.json`
  - NodeNext/ESM、严格类型检查和测试类型。
- `README.md`
  - 面向使用者的安装、配置、运行、验证和限制。
- `ARCHITECTURE.md`
  - 运行时边界、顺序、失败策略及模块责任。

### `src/`

- `index.ts`
  - 最小公共入口；默认导出 extension，并导出可独立测试/复用的核心类和类型。
- `extension.ts`
  - runtime 组装：按当前 `ctx.cwd` 懒加载 config、store、registry、transformers 和 audit。
  - lifecycle handlers：session 初始化/持久化、附件接管、prompt 注入、工具输入输出代理、
    context/provider 兜底。
  - `/file` 和 `/file-proxy` 命令；不注册面向 LLM 的额外工具，不改变现有 tool list。
- `types.ts`
  - 内部记录、公开描述符、配置、审计和转换结果契约；阻止路径意外进入公开类型。
- `config.ts`
  - 合并默认值、`.pi/file-proxy.json`、环境变量和显式测试覆盖；将相对路径绑定到工作目录。
- `file-registry.ts`
  - `@file:*` 与 `FileRecord` 的双向索引。
  - SHA-256 去重、路径/Buffer 注册、公开描述符和 JSON 持久化。
- `file-store.ts`
  - 文件大小检查、本地读取、内容哈希、安全文件名、权限为 0600 的临时文件和原子 rename。
  - registry 的原子 JSON 读写。
- `content-detector.ts`
  - 引用识别、严格 base64/data URI 解码、magic-byte MIME 推断、文本识别和递归泄漏检测。
  - 从自然语言和工具文本中提取带引号/不带引号的本地路径候选。
- `input-transform.ts`
  - 拒绝 LLM 直接传入的大文件内容。
  - 递归解析对象、数组以及 MCP adapter 常见的 JSON-string `args`。
  - 根据工具名/参数名把引用编码为本地路径、UTF-8、data URI 或 base64。
- `output-transform.ts`
  - 递归清洗 JSON-string、普通对象、details、base64/data URI 和原生 image block。
  - 输出先落盘并注册，再返回公开 descriptor；details 同样不包含本地路径。
  - 捕获 bash/其他工具结果中的已有文件路径，复制到受管存储后返回引用。
- `prompt-context.ts`
  - 生成短、稳定的操作规则和文件索引；不含文件路径或文件内容。
  - 把用户在终端输入的已有本地文件路径注册并改写成引用。
- `context-guard.ts`
  - 深拷贝消息/provider payload，识别残留文件内容。
  - 已注册内容替换为 descriptor，未知内容替换为 redaction marker。
- `audit.ts`
  - 有界内存审计队列和安全计数摘要；避免把参数/结果本体写日志。
- `file-renderer.ts`
  - 把 custom entry 渲染到 Pi TUI；custom entry 不进入模型上下文。

### `demo/`

- `agent-app.ts`
  - 一个方便本地运行的标准 `pi --extension ...` launcher。
  - 不预注册固定样例，也不调用 Pi SDK 创建 AgentSession，因此不是固定 harness 装配。
- `mcp.json`
  - imgconv MCP 的示例配置，可合并到 pi-mcp-adapter 的 `.mcp.json`。
- `README.md`
  - 端到端手动验证步骤和应该观察到的边界。

### `tests/`

- `registry.test.ts`：持久化、哈希去重、引用与公开/内部数据边界。
- `input-transform.test.ts`：引用展开、path 选择、JSON-string 代理和内联 payload 阻断。
- `output-transform.test.ts`：base64/图片块落盘、descriptor 替换与原文消失。
- `context-guard.test.ts`：消息/provider 兜底清洗。
- `pi-lifecycle.test.ts`：使用 fake Pi API 验证 handlers 注册与完整事件顺序。
- `imgconv.integration.test.ts`：调用现有 imgconv MCP tool 实现验证真实图片闭环。

## 与固定 harness / 中间件方案的区别

转换思想确实相同：模型侧是索引，执行侧是内容。差异在控制点和部署形态：

- 固定 harness 拥有 agent loop，天然保证中间件存在，但绑定自己的启动入口和工具装配。
- 本 package 不拥有 loop；由 Pi 装载后，extension handlers 加入 Pi 已有 loop，能覆盖当前及
  后续接入的工具。
- 保证的前提不是“npm package 被安装”，而是“本次 Pi session 已装载 extension”。用
  `pi install -l`、项目 package 配置或显式 `--extension` 可以满足此前提。

这个选择换来标准 Pi 生态复用与任意 tool 接入，同时保留两层末端 guard，降低 hook 顺序或
其他 extension 造成的泄漏风险。
