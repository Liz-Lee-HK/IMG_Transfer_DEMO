# 图片 Demo

`image_mcp_server.py` 模拟不可修改的第三方 MCP：输入字段为
`image_base64`，返回 JSON 中的 `output_base64`。

`direct_mcp_demo.py` 不调用 LLM，直接验证 Agents SDK 使用的同一
`MCPServer.list_tools()/call_tool()` 边界。

`agent_app.py` 在相同边界上增加真实 `Runner.run()`，需要
`OPENAI_API_KEY`。

`benchmark.py` 对比原始 base64 参数和模型可见引用的字符体积。

两种客户端都没有图片专用的代理 Tool，也没有文件服务器。
