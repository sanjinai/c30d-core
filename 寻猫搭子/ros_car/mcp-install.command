#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export UV_CACHE_DIR="${UV_CACHE_DIR:-$PWD/../tmp/ros-tools/uv-mcp}"
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$PWD/../tmp/ros-tools/python}"
if [ ! -x .ros-mcp/bin/python ]; then
    uv venv --python 3.12 .ros-mcp
fi
uv pip install --python .ros-mcp/bin/python -r ros_car/mcp-requirements.txt
uv pip check --python .ros-mcp/bin/python
