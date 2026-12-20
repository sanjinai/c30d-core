"""Restricted stdio entry point for the official robotmcp/ros-mcp-server."""

import asyncio
import json
from threading import Event
from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field
from ros_mcp import WebSocketManager, mcp

# FastMCP 2.14.7 enforces include_tags on both discovery and direct calls.
# Hide all upstream tools, resources and prompts, including connection changes.
TOOLS = {"songguo"}
mcp.include_tags = TOOLS
STRING = "std_msgs/msg/String"
CM = Annotated[int, Field(strict=True, ge=1, le=20)]
DEG = Annotated[int, Field(strict=True, ge=10, le=180)]
_pending = None
_stopping = 0


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Forward(Step):
    forward_cm: CM


class Back(Step):
    back_cm: CM


class Left(Step):
    left_deg: DEG


class Right(Step):
    right_deg: DEG


def _bridge():
    # Give every call its own socket so a pending read cannot block a stop.
    return WebSocketManager("127.0.0.1", 18791, default_timeout=2.0)


def _exchange(ws, message):
    error = ws.send(message)
    if error:
        raise ToolError(f"本地 ROS 网关发送失败。{error}")
    raw = ws.receive()
    if not raw:
        raise ToolError("网关未应答。请查询状态，勿重复下发动作。")
    reply = json.loads(raw)
    if reply.get("op") == "status" and reply.get("level") == "error":
        raise ToolError(str(reply.get("msg") or "网关拒绝请求"))
    return reply


def _publish(topic, msg_type, msg, cancelled=None):
    # Upstream publish_once rejects Empty {} and accepts missing responses.
    # Require two acknowledgements and close the socket after one publication.
    with _bridge() as ws:
        for packet in (
            {"op": "advertise", "topic": topic, "type": msg_type},
            {"op": "publish", "topic": topic, "msg": msg},
        ):
            if cancelled is not None and cancelled.is_set():
                raise ToolError("动作已取消")
            reply = _exchange(ws, packet)
            if reply.get("op") != "status" or reply.get("level") != "info":
                raise ToolError("网关未确认请求。请查询状态，勿重复下发动作。")
        ws.send({"op": "unadvertise", "topic": topic})
        return {"gateway_ack": True, "message": reply.get("msg", "")}


@mcp.tool(tags=TOOLS, annotations={"destructiveHint": True, "idempotentHint": False})
async def songguo_request(
    id: Annotated[str, Field(strict=True, pattern=r"^[a-zA-Z0-9_-]{1,48}$")],
    steps: Annotated[list[Forward | Back | Left | Right], Field(min_length=1, max_length=2)],
) -> dict:
    """按用户明确指令提交短动作提案。每次使用唯一 id，每步只填一个动作。总计最多 20 厘米和 180 度。
    例如 [{"forward_cm":10},{"right_deg":30}]。网关回执仅表示收到，请查询状态确认执行结果，勿自动重发。
    """
    global _pending
    if _pending is not None or _stopping:
        raise ToolError("正在处理上一条请求，请先查询状态")
    moves = [step.model_dump() for step in steps]
    for suffix, limit in (("_cm", 20), ("_deg", 180)):
        if sum(v for step in moves for k, v in step.items() if k.endswith(suffix)) > limit:
            raise ToolError("累计移动不得超过 20 厘米，累计转角不得超过 180 度")
    msg = {"data": json.dumps({"id": id, "steps": moves})}
    _pending = Event()
    try:
        ack = await asyncio.to_thread(_publish, "/songguo/request", STRING, msg, _pending)
        return {"id": id, **ack}
    finally:
        _pending.set()
        _pending = None


@mcp.tool(tags=TOOLS, annotations={"destructiveHint": True, "idempotentHint": True})
async def songguo_stop() -> dict:
    """请求停车一次。收到网关回执后仍需查询状态核实。"""
    global _stopping
    _stopping += 1
    if _pending is not None:
        _pending.set()
    try:
        return await asyncio.to_thread(_publish, "/songguo/stop", "std_msgs/msg/Empty", {})
    finally:
        _stopping -= 1


def _status():
    topic = "/songguo/status"
    with _bridge() as ws:
        reply = _exchange(ws, {"op": "subscribe", "topic": topic, "type": STRING, "queue_length": 1})
        if reply.get("op") != "publish" or reply.get("topic") != topic:
            raise ToolError("未收到松果状态")
        ws.send({"op": "unsubscribe", "topic": topic})
        return json.loads(reply["msg"]["data"])


@mcp.tool(tags=TOOLS, annotations={"readOnlyHint": True})
async def songguo_status() -> dict:
    """读取松果本地网关当前状态一次，核对任务和执行结果。"""
    return await asyncio.to_thread(_status)


if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False)
