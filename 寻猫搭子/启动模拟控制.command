#!/bin/zsh
set -eu
cd "${0:A:h}"
echo '寻迹 · 模拟控制　http://127.0.0.1:18765/simulate'
echo '本地模拟不需要连接相机或小车。'
studio=()
if curl -sS --noproxy '*' -m 1 http://127.0.0.1:18770/ -o /dev/null 2>/dev/null; then
  studio+=(--external-studio)
fi
exec .venv/bin/python -Bu desk.py --open --simulate --on-demand --patrol "${studio[@]}"
