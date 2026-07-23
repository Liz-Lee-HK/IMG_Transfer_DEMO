# DeepAgents 文件代理优化对照

测试时间：2026-07-21（Asia/Shanghai）  
模型：`deepseek-v4-pro`  
输入：`samples/test.png`，PNG 500×500，138,000 bytes  
SHA-256：`f76f90e3698cbc8baad3c0587611b564730161d554b327d8aa7bb902ff35f30e`

## 对照定义

- 绕过 LLM（当前优化）：LLM 只生成 `@file:test_png`；middleware 在模型之后、MCP 工具之前注入 base64，并在 MCP 返回后把输出 base64 落盘。
- 不绕过 LLM（基线）：输入 base64 进入模型上下文，并要求模型把它生成到 tool call；工具输出 base64 再进入模型上下文。

两种模式使用相同的 13 个 MCP tools、相同模型和相同任务：把 `test.png` 转成 JPEG 并报告格式与大小。

## 结果

| 指标 | 不绕过 LLM（优化前） | 绕过 LLM（优化后） | 优化效果 |
|---|---:|---:|---:|
| 总 token 数 | 约 620,296 | 9,514 | 减少约 98.47%（65.2×） |
| 模型输入 token 数 | 约 491,915 | 9,217 | 减少约 98.13%（53.4×） |
| 完整逻辑 Tool Call（工具名 + 全部参数） | 约 184,080 bytes | 94 bytes | 减少约 99.95%（1,958×） |
| LLM 可见 Tool Result | 141,095 bytes | 241 bytes | 减少约 99.83%（585.5×） |
| Agent 处理时间（不含 MCP 初始化） | 未完成；连续 3 次重试，主动终止前有效等待至少 478.7 s | 9.843 s | 成功链路至少快 48.6× |
| 单任务成本（按正常 cache 前缀复用） | 约 ¥1.851653 | ¥0.016105 | 节省约 99.13% |
| 单任务成本（输入全部 cache miss） | 约 ¥2.246031 | ¥0.029433 | 节省约 98.69% |

“不绕过”的 token 与成本是按一次成功的理想两次模型调用计算；实跑未成功，因模型复制出的长 base64 不能稳定解码，Agent 连续重试，所以实际消耗会高于表中理想值。

## 绕过链路的原始观测

- 第 1 次模型调用：输入 4,491，输出 144，总计 4,635 tokens。
- 第 2 次模型调用：输入 4,726，输出 153，总计 4,879 tokens。
- 输入 cache hit 4,480，cache miss 4,737 tokens。
- LLM HTTP 请求体：19,264 bytes、19,858 bytes。
- LLM 生成参数经解析后重新序列化为紧凑 JSON：56 bytes；只加上工具名和 `arguments` 的规范化结构：94 bytes。它们不是完整 OpenAI HTTP wire body。
- middleware 注入后的 MCP 参数：184,042 bytes；估算 JSON-RPC 请求：184,136 bytes。
- MCP 原始结果：141,095 bytes；middleware 清洗后实际发给 LLM 的结果字符串：241 bytes。相同结果若重新序列化为紧凑 JSON 是 232 bytes；9-byte 差异来自默认 JSON 分隔空格。
- MCP 图片转换：0.366 s；Agent invoke：9.843 s；含 MCP 初始化：12.882 s。
- 输出 JPEG：105,728 bytes。

完整机器可读记录位于 `outputs/deepagents-middleware/benchmark_bypass.json`（该目录默认被 Git 忽略）。

## 不绕过链路的推算方法

官方 API 的 1-token 输出探针给出：

- 184,000-byte PNG base64：128,084 input tokens。
- 140,972-byte JPEG base64：98,446 input tokens。

以真实绕过链路的固定框架 token 为基线：

```text
第 1 次输入 = 4,491 + 128,084 = 132,575
第 2 次输入 = 4,726 + 2 × 128,084 + 98,446 = 359,340
输入合计     = 491,915
输出估计     = 297 + 128,084 = 128,381
总 token     = 620,296
```

这里第 2 次输入中的两个 `128,084` 分别对应用户消息中的原始 base64，以及 assistant tool call 中再次生成的同一段 base64。

## 成本口径

DeepSeek V4 Pro 在测试日的官方人民币单价（每百万 tokens）为：cache-hit 输入 ¥0.025、cache-miss 输入 ¥3、输出 ¥6。

实测绕过成本：

```text
(4,480 × 0.025 + 4,737 × 3 + 297 × 6) / 1,000,000
= ¥0.016105
```

不绕过理想成本假设第 2 次调用命中第 1 次输入前缀，估计 cache hit 132,564、cache miss 359,351 tokens：

```text
(132,564 × 0.025 + 359,351 × 3 + 128,381 × 6) / 1,000,000
= ¥1.851653
```

## 复现

```bash
python3.11 deepagents-middleware/benchmark_file_proxy.py \
  --mode bypass \
  --output outputs/deepagents-middleware/benchmark_bypass.json
```

`direct` 模式会真实要求模型生成大段 base64，速度慢、费用高且可能失败；脚本默认设置 300 秒硬超时和 6 步 recursion limit，并在失败时保留已完成模型调用的 usage。
