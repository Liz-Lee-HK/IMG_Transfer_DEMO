# pi-file-proxy

`pi-file-proxy` 是一个可安装、可共享的 Pi package。它向 Pi 注册一个 extension；extension
再通过 Pi 的 lifecycle hooks 在 agent loop 内代理文件输入输出。它不是一个固定装配的
Agent SDK harness，也不会替换或包裹某一组指定工具。

目标是让模型和工具看到不同的表示：

- LLM 始终使用短引用，例如 `@file:test.png_a13f29c0`。
- 工具执行前，`tool_call` handler 才把引用展开成工具需要的 base64、data URI、UTF-8
  文本或本地路径。
- 工具执行后，`tool_result` handler 立即把 base64、data URI、原生图片块或大段文件文本
  写到本地，并把结果改成引用和元数据。
- `context` 与 `before_provider_request` 再做两次兜底扫描，防止其他 extension、历史消息
  或 provider 序列化阶段重新引入文件内容。

整个过程没有文件中转服务器。文件字节只存在于本机文件系统，以及调用 MCP 工具时所需的
进程间文本传输中；不会作为模型输入或工具结果回到模型上下文。

## 安装与装载

开发期可以直接从当前目录装载：

```bash
pi --extension ./pi-file-proxy/src/index.ts
```

也可以把 package 链接给 Pi：

```bash
pi install -l ./pi-file-proxy
```

package 的 `pi.extensions` 声明会让 Pi 加载 `src/index.ts`。是否装载由 Pi 启动配置决定，
package 本身不会常驻、不会偷偷启动；一旦 extension 被装载，它的 handlers 会在该 Pi
session 的完整 agent loop 中持续有效。

## 使用

直接在 Pi 的自然语言指令中输入本地路径即可：

```text
/Users/me/pictures/input.png 转换成 JPEG
```

`input` hook 会验证路径、注册文件，并在送入模型前把路径改成 `@file:*`。也可以显式管理：

```text
/file add /absolute/path/to/image.png
/file list
/file info @file:image.png_a13f29c0
/file-proxy
```

也可在启动前自动注册：

```bash
PI_FILE_PROXY_FILES='["/absolute/path/a.png","/absolute/path/b.pdf"]' \
  pi --extension ./pi-file-proxy/src/index.ts
```

图片附件也会在 `input` hook 中立即落盘/注册，并从用户消息的图片数组中移除。模型收到的
只是生成的引用。

如果任意工具把结果写到本地并在结果文本中返回路径，`tool_result` hook 会把该文件复制到
受管 `storageDir`、注册新引用，并把结果文本中的路径改成 `@file:*`。因此使用 bash、
Pi 内置工具或 MCP 工具都不要求用户手工输入转换后的引用。

## 配置

项目可选配置文件为 `.pi/file-proxy.json`：

```json
{
  "storageDir": "outputs/pi-file-proxy",
  "maxFileBytes": 67108864,
  "minBase64Chars": 1024,
  "minDecodedBytes": 512,
  "minTextFileChars": 4096,
  "promptMaxFiles": 30,
  "defaultEncoding": "base64",
  "scanProviderPayload": true,
  "autoRegisterFiles": []
}
```

环境变量 `PI_FILE_PROXY_DIR`、`PI_FILE_PROXY_MAX_BYTES` 和
`PI_FILE_PROXY_FILES` 可覆盖常用配置。

## 本地验证

```bash
cd pi-file-proxy
nvm use 22
npm install
npm run typecheck
npm test
npm run demo
```

`npm run demo` 只是启动标准 Pi CLI 并用 `--extension` 手动装载当前 extension，不创建
固定 AgentSession。真实 imgconv 集成测试会调用工作区中的
`deepagents-middleware/imgconv_server.py`，验证“引用 → base64 → 图片转换 → 本地文件 →
新引用”全链路。

要在 Pi 中接入示例 MCP，可将 `demo/mcp.json` 的配置合并到 pi-mcp-adapter 使用的
`.mcp.json`。详细步骤见 `demo/README.md`。

## 边界

- 可以无感接入任意 Pi tool/MCP tool，但工具参数必须能接受字符串或字符串数组。若工具
  schema 强制要求数字字节数组、复杂 multipart 对象或对字符串有排斥引用的约束，需要为
  该协议增加 encoder，或提供一个窄 façade tool。
- `path`/`file_path` 等参数和 Pi 内置文件工具会得到本地路径；`data_uri`/`data_url`
  得到 data URI；文本型参数可得到 UTF-8；其余默认得到 base64。
- 不会把文件路径放入 LLM 可见描述符或 tool result details。路径只保存在 registry，并可
  通过不参与上下文的 `/file info` custom entry 在本地查看。
- 这是 token 隔离机制，不是针对恶意工具进程的沙箱。MCP 服务本身仍能读取其收到的字节。

更多运行顺序、失败策略和每个文件的责任见 [ARCHITECTURE.md](./ARCHITECTURE.md)。
