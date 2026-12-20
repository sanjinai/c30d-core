#!/bin/bash
set -eu
cd "$(dirname "$0")"
source ros_car/environment.sh
export ROS_HOME="$PWD/.ros-state" ROS_LOG_DIR="$PWD/.ros-state/log"
mkdir -p "$ROS_LOG_DIR"
if [[ ! -x "$MICROMAMBA" || ! -x "$ROS_PREFIX/bin/python" || ! -x "$ROS_PREFIX/lib/controller_manager/ros2_control_node" ]]; then
    echo '缺少本地 ROS 2 环境，请先运行 ros_car/install.command。' >&2
    exit 1
fi
echo "正在启动松果小车网关，ROS 2 Jazzy 仅使用本机域 ${ROS_DOMAIN_ID}。"
echo '首次加载可能需要约一分钟。保持此终端打开，按 Ctrl+C 退出。'
exec "$MICROMAMBA" run -p "$ROS_PREFIX" python -Bu -m ros_car.gateway "$@"
