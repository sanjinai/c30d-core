"""Narrow, one-shot rosbridge interface for the local Songguo MCP server."""

import json
import re

from websockets.exceptions import ConnectionClosed

HOST = "127.0.0.1:18791"
REQUEST = "/songguo/request"
STOP = "/songguo/stop"
STATUS = "/songguo/status"
STRING = "std_msgs/msg/String"
WRITE_TYPES = {REQUEST: STRING, STOP: "std_msgs/msg/Empty"}


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("字段重复")
    return obj


def _decode(raw):
    if not isinstance(raw, str) or len(raw) > 8192:
        raise ValueError("仅接受短 JSON 文本")
    obj = json.loads(raw, object_pairs_hook=_unique_fields)
    if not isinstance(obj, dict):
        raise ValueError("需要 JSON 对象")
    return obj


def validate_request(raw):
    task = _decode(raw)
    if set(task) != {"id", "steps"} or not isinstance(task["id"], str) or not re.fullmatch(
        r"[a-zA-Z0-9_-]{1,48}", task["id"]
    ):
        raise ValueError("任务需提供唯一 id 和 steps")
    steps = task["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 2:
        raise ValueError("每次只接受 1 至 2 步")
    distance = rotation = 0
    for step in steps:
        if not isinstance(step, dict) or len(step) != 1:
            raise ValueError("每步仅限一个动作")
        key, value = next(iter(step.items()))
        if type(value) is not int:
            raise ValueError("动作值必须是整数")
        if key in ("forward_cm", "back_cm") and 1 <= value <= 20:
            distance += value
        elif key in ("left_deg", "right_deg") and 10 <= value <= 180:
            rotation += value
        else:
            raise ValueError("仅支持前后 1 至 20 厘米或左右转 10 至 180 度")
    if distance > 20 or rotation > 180:
        raise ValueError("累计移动不得超过 20 厘米，累计转角不得超过 180 度")
    return task


def _ack(text, level="info"):
    return {"op": "status", "level": level, "msg": text}


def _process(packet, advertised, gateway):
    op, topic = packet.get("op"), packet.get("topic")
    if not isinstance(topic, str):
        raise ValueError("话题格式错误")
    if op == "subscribe" and topic == STATUS:
        if (packet.keys() - {"op", "topic", "type", "queue_length", "throttle_rate"}
                or packet.get("type") != STRING
                or type(packet.get("queue_length", 1)) is not int or packet.get("queue_length", 1) != 1
                or type(packet.get("throttle_rate", 0)) is not int or packet.get("throttle_rate", 0) != 0):
            raise ValueError("仅支持单次状态查询")
        return {"op": "publish", "topic": STATUS, "msg": {"data": json.dumps(gateway.status(), allow_nan=False)}}
    if op == "unsubscribe" and topic == STATUS and set(packet) == {"op", "topic"}:
        return None
    if topic not in WRITE_TYPES:
        raise ValueError("话题或操作未开放")
    if op == "advertise" and packet == {"op": op, "topic": topic, "type": WRITE_TYPES[topic]}:
        advertised.add(topic)
        return _ack("已登记话题")
    if op == "unadvertise" and set(packet) == {"op", "topic"}:
        advertised.discard(topic)
        return None
    if op != "publish" or topic not in advertised or set(packet) != {"op", "topic", "msg"}:
        raise ValueError("操作未开放或未登记话题")
    advertised.remove(topic)
    msg = packet["msg"]
    if topic == STOP and msg == {}:
        gateway.emergency()
        return _ack("已提交停车请求")
    if topic == REQUEST and isinstance(msg, dict) and set(msg) == {"data"}:
        validate_request(msg["data"])
        gateway.propose(msg["data"])
        return _ack("已提交动作提案，请查询状态核实进度")
    raise ValueError("消息格式不匹配")


async def bridge(ws, gateway):
    headers = ws.request.headers
    origins = headers.get_all("Origin")
    if (ws.request.path != "/" or headers.get_all("Host") != [HOST]
            or origins not in ([], ["http://" + HOST])):
        await ws.close(code=1008, reason="Local clients only")
        return

    advertised = set()
    try:
        async for raw in ws:
            try:
                reply = _process(_decode(raw), advertised, gateway)
            except (ValueError, RecursionError) as exc:
                reply = _ack(str(exc), "error")
            if reply is not None:
                await ws.send(json.dumps(reply))
    except ConnectionClosed:
        pass
