#!/bin/bash
# Pi Coding Agent benchmark: PNG-to-JPEG with deepseek-v4-pro
# Usage: bash benchmark_pi.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Node version
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh" && nvm use 22

# API config
export ANTHROPIC_API_KEY="${ANTHROPIC_API_KEY:-sk-c9dcf0f1955a4695a73fca00e54e7c74}"
export ANTHROPIC_BASE_URL="${ANTHROPIC_BASE_URL:-https://api.deepseek.com/anthropic}"

echo "===== Pi Benchmark: deepseek-v4-pro ====="
echo "Task: samples/test.png -> JPEG"
echo ""

# Run Pi in JSON mode, extract token usage from stream
node node_modules/@earendil-works/pi-coding-agent/dist/cli.js \
  -p "把 samples/test.png 转换成 jpeg 格式，告诉我输出格式和文件大小。" \
  --model deepseek-v4-pro \
  --provider deepseek \
  --mode json \
  --tools "mcp__imgconv__*" \
  -nbt --no-skills --no-context-files \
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

    # Log tool calls
    if t in ('tool_call','turn_end'):
        content = msg.get('message',{}).get('content',[])
        for c in content:
            ct = c.get('type','')
            if ct == 'tool_use':
                print(f'[Tool Call] {c.get(\"name\",\"?\")}: {json.dumps(c.get(\"input\",{}), ensure_ascii=False)[:200]}')
            elif ct == 'tool_result':
                res_str = json.dumps(c, ensure_ascii=False)
                print(f'[Tool Result] {res_str[:200]}')

    # Extract usage from message
    u = msg.get('message',{}).get('usage',{})
    if u.get('totalTokens',0) > 0:
        idx = len(calls) + 1
        calls.append(dict(u))
        finish = msg['message'].get('stopReason','?')
        print(f'[Call {idx}] input={u[\"input\"]:,} output={u[\"output\"]:,} reasoning={u[\"reasoning\"]:,} cacheRead={u[\"cacheRead\"]:,} total={u[\"totalTokens\"]:,} stop={finish}')
        for k in total:
            total[k] += u.get(k,0)

elapsed = time.time() - start

print(f'\n===== RESULT =====')
print(f'Timestamp:  {datetime.now(timezone.utc).isoformat()}')
print(f'Harness:    Pi Coding Agent (Extension Lifecycle)')
print(f'Model:      deepseek-v4-pro')
print(f'Task:       PNG ({138000} bytes) -> JPEG')
print(f'Elapsed:    {elapsed:.2f}s')
print(f'Model calls: {len(calls)}')
print(f'')
print(f'Input tokens:    {total[\"input\"]:>10,}')
print(f'Output tokens:   {total[\"output\"]:>10,}')
print(f'Reasoning:       {total[\"reasoning\"]:>10,}')
print(f'Cache read:      {total[\"cacheRead\"]:>10,}')
print(f'Cache write:     {total[\"cacheWrite\"]:>10,}')
print(f'---')
print(f'Total tokens:    {total[\"totalTokens\"]:>10,}')

miss = total['input'] - total['cacheRead']
cost = (miss * 3.0 + total['cacheRead'] * 0.025 + total['output'] * 6.0) / 1_000_000
print(f'')
print(f'Est. cost (DeepSeek V4 CNY): ¥{cost:.6f}')

# Save JSON report
import os
out_dir = os.path.expanduser('~/Desktop/临转院/img_transfer_demo/outputs/pi-file-proxy')
os.makedirs(out_dir, exist_ok=True)
report = {
    'timestamp_utc': datetime.now(timezone.utc).isoformat(),
    'harness': 'Pi Coding Agent',
    'model': 'deepseek-v4-pro',
    'task': 'PNG to JPEG conversion',
    'sample': {'path': 'samples/test.png', 'bytes': 138000},
    'timing': {'wall_clock_seconds': round(elapsed, 6)},
    'model_calls': calls,
    'token_totals': total,
    'estimated_cost_cny': round(cost, 8),
}
with open(os.path.join(out_dir, 'benchmark_pi.json'), 'w') as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
print(f'\nReport saved to: {out_dir}/benchmark_pi.json')
"
