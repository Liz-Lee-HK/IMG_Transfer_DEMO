# Demo

这个 demo 不创建固定 Agent SDK harness。`agent-app.ts` 只是调用用户本机的标准 `pi`
命令，并显式装载 `src/index.ts`；所有工具仍由 Pi 和其他 packages/extensions 正常提供。

## 只验证 extension

```bash
cd pi-file-proxy
nvm use 22
npm install
npm run demo
```

launcher 不预装样例或固定工具。进入 Pi 后可以直接输入：

```text
把 /path/to/samples/test.png 转换成 JPEG
```

extension 会在 `input` hook 中把路径自动注册并改写成引用。转换工具若输出本地文件路径，
extension 会把文件复制到 `outputs/pi-file-proxy/`，再把路径改写成新的引用。可用以下
命令查看：

```text
/file list
/file info @file:输出引用
/file-proxy
```

## 加入 imgconv MCP

示例 `mcp.json` 使用工作区已有的
`deepagents-middleware/imgconv_server.py`。先确保 `python3.11` 环境已安装该目录
`requirements.txt` 中的 MCP 与 Pillow 依赖，再安装/启用你使用的 Pi MCP adapter，并把
`mcp.json` 内容合并到它读取的项目 `.mcp.json`。

启动 Pi 后要求模型：

```text
把 /path/to/samples/test.png 转成 JPEG。
```

应观察到：

1. 模型生成的 tool call 参数仍是短引用。
2. `tool_call` handler 在执行前把 `image_base64` 改为真实 base64。
3. MCP 返回 `output_base64` 后，`tool_result` handler 将其保存到
   `outputs/pi-file-proxy/`。
4. 模型只看到新的 `@file:*` descriptor。
5. `/file-proxy` 显示安全审计计数，不显示文件内容。

自动验证同一闭环：

```bash
npm run test:integration
```
