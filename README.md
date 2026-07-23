# img_transfer_demo

四种 Agent Harness 的文件传输优化机制 Demo，统一任务：PNG → JPEG。

## 方案

| 方案 | 目录 | 语言 | 拦截位置 |
|------|------|------|----------|
| DeepAgents | `deepagents-middleware/` | Python | MCP Tool Interceptor |
| Claude Agent SDK | `Claude-agent-Hook-first/` | Python | PreToolUse / PostToolUse Hooks |
| OpenAI Agents SDK | `openai-agents-file-proxy/` | Python | MCPServer Wrapper + call_model_input_filter |
| Pi Coding Agent | `pi-file-proxy/` | TypeScript | Extension Lifecycle (tool_call / tool_result) |

每个方案都实现了相同的核心链路：LLM 只处理 `@file:` 短引用，Harness 在工具执行边界完成引用 ↔ 文件正文的转换，工具本身不修改。

## 目录结构

```
img_transfer_demo/
├── samples/                           # 测试样本
│   ├── test.png                       # 138,000-byte PNG
│   ├── test.txt
│   └── test.pdf
├── outputs/                           # 运行时输出 (gitignored)
├── deepagents-middleware/             # DeepAgents MCP Interceptor 方案
├── Claude-agent-Hook-first/           # Claude Agent SDK Hook-first 方案
├── openai-agents-file-proxy/          # OpenAI Agents SDK MCP Wrapper 方案
├── pi-file-proxy/                     # Pi Coding Agent Extension 方案
├── .env.example                       # 环境变量模板
├── Agent_Harness_文件传输优化调研报告.md   # 详细架构对比报告
└── Agent_Harness_文件传输优化调研报告.html # HTML 导出版
```

## 快速开始

```bash
cd img_transfer_demo
cp .env.example .env
# 编辑 .env，填入 API Key
```

### DeepAgents

```bash
python3.11 -m pip install -r deepagents-middleware/requirements.txt
python3.11 deepagents-middleware/agent_app.py
```

### Claude Agent SDK

```bash
python3.11 -m pip install -r Claude-agent-Hook-first/requirements.txt
python3.11 Claude-agent-Hook-first/agent_app.py
```

### OpenAI Agents SDK

```bash
python3.11 -m pip install -r openai-agents-file-proxy/requirements.txt
python3.11 openai-agents-file-proxy/demo/agent_app.py
```

### Pi Coding Agent

```bash
cd pi-file-proxy
nvm use 22
npm install
npm run demo
```

## 验证

```bash
# Claude Hook 核心链路模拟
python3.11 Claude-agent-Hook-first/simulate_hook_flow.py

# OpenAI Agents SDK 测试
cd openai-agents-file-proxy
python3.11 -m pytest -q

# Pi 测试
cd pi-file-proxy
npm run typecheck
npm test
```

## 报告

详细架构对比见 [Agent_Harness_文件传输优化调研报告](Agent_Harness_文件传输优化调研报告.md)。
