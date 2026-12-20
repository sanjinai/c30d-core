#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
if [ ! -x .ros-mcp/bin/python ]; then
    echo '请先运行 ros_car/mcp-install.command' >&2
    exit 1
fi
export FASTMCP_ENV_FILE=/dev/null FASTMCP_CHECK_FOR_UPDATES=off FASTMCP_STRICT_INPUT_VALIDATION=true
export NO_PROXY=127.0.0.1 no_proxy=127.0.0.1
exec .ros-mcp/bin/python -I -B ros_car/mcp_server.py
