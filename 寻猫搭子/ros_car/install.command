#!/bin/bash
# Apple 芯片 Mac，首次安装需要联网。已有环境只做导入检查，不升级、不覆盖。
set -euo pipefail
cd "$(dirname "$0")/.."
source ros_car/environment.sh
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
    echo '此安装脚本适用于 Apple 芯片 Mac，请使用原生 arm64 终端。' >&2
    exit 1
fi

if [[ ! -x "$MICROMAMBA" ]]; then
    echo '正在下载项目专用的 micromamba 2.10.0。'
    mkdir -p "$ROS_TOOLS/bin"
    archive="$(mktemp "$ROS_TOOLS/micromamba.XXXXXXXX")"
    trap 'rm -f "$archive"' EXIT
    curl --fail --location --retry 3 --output "$archive" \
        'https://conda.anaconda.org/conda-forge/osx-arm64/micromamba-2.10.0-0.tar.bz2'
    checksum=acef4eaab19ec2174ad5a449e5aad981ca326270db819502ff096a92fc31caa6
    echo "$checksum  $archive" | shasum -a 256 --check
    tar -xjf "$archive" -C "$ROS_TOOLS" bin/micromamba
fi

if [[ -e "$ROS_PREFIX" ]]; then
    echo "已保留现有环境 ${ROS_PREFIX}，将检查依赖。"
else
    echo "正在安装 ROS 2 Jazzy 到 ${ROS_PREFIX}。"
    "$MICROMAMBA" create -y -p "$ROS_PREFIX" --no-rc --override-channels \
        --channel-priority flexible -c robostack-jazzy -c conda-forge \
        python=3.12.16 websockets=17.4 ros-jazzy-rclpy=7.1.12 \
        ros-jazzy-diff-drive-controller=4.43.0 ros-jazzy-controller-manager=4.49.0 \
        ros-jazzy-topic-based-ros2-control=0.3.0 ros-jazzy-robot-state-publisher=3.3.4 \
        ros-jazzy-ros2controlcli=4.49.0 ros-jazzy-ros2topic=0.32.13 \
        ros-jazzy-ros2run=0.32.13 ros-jazzy-ros2service=0.32.13 ros-jazzy-ros2node=0.32.13 \
        ros-jazzy-rosbridge-server=2.7.1 ros-jazzy-rmw-cyclonedds-cpp=2.2.4 ros-jazzy-nav-msgs=5.3.8
fi

if [[ ! -x "$ROS_PREFIX/bin/python" ]]; then
    echo '现有 .ros-env 不完整，请先检查该目录。脚本不会覆盖它。' >&2
    exit 1
fi
"$ROS_PREFIX/bin/python" -B - <<'PY'
import rclpy
from ament_index_python.packages import get_package_prefix
from geometry_msgs.msg import TwistStamped
from nav_msgs.msg import Odometry
from sensor_msgs.msg import JointState
from websockets.asyncio.server import serve

for package in ("controller_manager", "diff_drive_controller", "topic_based_ros2_control",
                "robot_state_publisher", "rmw_cyclonedds_cpp"):
    get_package_prefix(package)
print("ROS 2 依赖检查通过。请运行「启动ROS小车.command」启动网关。")
PY
