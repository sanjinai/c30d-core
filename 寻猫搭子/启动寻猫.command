#!/bin/zsh
set -eu
cd "${0:A:h}"
echo '松果 CAM · 输入板子密码后即可连接，不会保存密码。'
echo '打开预览会启动摄像头。语音默认关闭，点击开始对话才会使用 MAP。'
echo 'Ctrl+C 退出。重启后如 USB 网卡未启用，先将板子和 Mac 连接到同一 Wi-Fi。'
exec .venv/bin/python -Bu desk.py --open
