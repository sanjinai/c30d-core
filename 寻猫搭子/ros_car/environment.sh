#!/bin/bash
# 在 Bash 或 zsh 中 source ros_car/environment.sh，随后可在同一终端使用 ros2。
# 所有设置都只对当前进程及子进程生效，不修改系统 Python 或 shell 配置。
SONGGUO_DIR="$(cd "$(dirname "${BASH_SOURCE:-$0}")/.." && pwd -P)"
ROS_TOOLS="$(dirname "$SONGGUO_DIR")/tmp/ros-tools"
export MICROMAMBA="$ROS_TOOLS/bin/micromamba"
export MAMBA_ROOT_PREFIX="$ROS_TOOLS/mamba"
export ROS_PREFIX="$SONGGUO_DIR/.ros-env"
export PATH="$ROS_PREFIX/bin:$PATH"
export AMENT_PREFIX_PATH="$ROS_PREFIX" ROS_DISTRO=jazzy ROS_VERSION=2
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
unset PYTHONHOME PYTHONPATH ROS_LOCALHOST_ONLY ROS_STATIC_PEERS

# 限制 ROS 通信走本机环回网卡。ESP32 的独立连接由网关按需建立。
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-68}"
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CYCLONEDDS_URI='<CycloneDDS><Domain><General><Interfaces><NetworkInterface name="lo0"/></Interfaces><AllowMulticast>false</AllowMulticast></General></Domain></CycloneDDS>'
