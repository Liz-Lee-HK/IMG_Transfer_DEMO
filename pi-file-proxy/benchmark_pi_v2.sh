#!/bin/bash
# Pi Coding Agent benchmark v2: use Bash + Python to convert PNG to JPEG
# Usage: bash benchmark_pi_v2.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$SCRIPT_DIR"

export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh" && nvm use 22

export ANTHROPIC_API_KEY="${ANTHROPIC_API_KEY:-sk-c9dcf0f1955a4695a73fca00e54e7c74}"
export ANTHROPIC_BASE_URL="${ANTHROPIC_BASE_URL:-https://api.deepseek.com/anthropic}"

echo "===== Pi Benchmark v2: Bash + Python Pillow ====="
echo "Task: samples/test.png -> JPEG"
echo ""

node node_modules/@earendil-works/pi-coding-agent/dist/cli.js \
  -p "用 python3.11 写一段代码把 ${ROOT}/samples/test.png 转成 JPEG 并保存到 /tmp/pi_test_output.jpg，然后输出 JPEG 文件的格式和大小。用 Bash 工具运行这段 Python 代码。不要读文件内容。" \
  --model deepseek-v4-pro \
  --provider deepseek \
  --mode json \
  --no-skills --no-context-files \
  2>&1 | python3 -c "
import sys, json, time
from datetime import datetime, timezone

total = {'input':0,'output':0,'cacheRead':0,'cacheWrite':0,'reasoning':0,'totalTokens':0}
calls = []
start = time.time()

for line in sys.stdin:
    try:
        msg = json.loads(line)
    except:
        continue

    t = msg.get('type','')

    # Log tool calls/results
    content = msg.get('message',{}).get('content',[])
    for c in content:
        ct = c.get('type','')
        if ct == 'tool_use':
            inp = json.dumps(c.get('input',{}), ensure_ascii=False)
            print(f'[Tool Call] {c.get(\"name\",\"?\")}: {inp[:200]}')
        elif ct == 'tool_result':
            # tool_result content is the raw output
            res = c.get('content','') if isinstance(c, dict) else str(c)
            print(f'[Tool Result] {str(res)[:300]}')

    # Usage
    u = msg.get('message',{}).get('usage',{})
    if u.get('totalTokens',0) > 0:
        idx = len(calls) + 1
        calls.append(dict(u))
        finish = msg['message'].get('stopReason','?')
        print(f'[Call {idx}] input={u[\"input\"]:,} output={u[\"output\"]:,} reasoning={u[\"reasoning\"]:,} cacheRead={u[\"cacheRead\"]:,} total={u[\"totalTokens\"]:,} stop={finish}')
        for k in total:
            total[k] += u.get(k,0)

elapsed = time.time() - start
miss = max(total['input'] - total['cacheRead'], 0)

print(f'\n===== RESULT =====')
print(f'Elapsed:    {elapsed:.2f}s')
print(f'Model calls: {len(calls)}')
print(f'')
print(f'Input tokens:    {total[\"input\"]:>10,}')
print(f'Output tokens:   {total[\"output\"]:>10,}')
print(f'Reasoning:       {total[\"reasoning\"]:>10,}')
print(f'Cache read:      {total[\"cacheRead\"]:>10,}')
print(f'Total tokens:    {total[\"totalTokens\"]:>10,}')
cost = (miss * 3.0 + total['cacheRead'] * 0.025 + total['output'] * 6.0) / 1_000_000
print(f'Est. cost (CNY): ¥{cost:.6f}')
"
