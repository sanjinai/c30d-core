"""Offline checks. Run .ros-mcp/bin/python -I -B ros_car/mcp_test.py."""

import json
import os
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

os.environ.update(FASTMCP_ENV_FILE=os.devnull, FASTMCP_CHECK_FOR_UPDATES="off",
                  FASTMCP_STRICT_INPUT_VALIDATION="true")
from fastmcp import Client
from websockets.datastructures import Headers

folder = Path(__file__).resolve().parent
bridge_mod = runpy.run_path(str(folder / "bridge.py"))
server = runpy.run_path(str(folder / "mcp_server.py"))["mcp"]
task = {"id": "task1", "steps": [{"forward_cm": 10}, {"right_deg": 30}]}
host = "127.0.0.1:18791"


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.gateway = Mock()
        self.gateway.status.return_value = {"mode": "test"}
        self.ws = MagicMock()
        self.ws.request = SimpleNamespace(path="/", headers=Headers(Host=host))
        self.ws.close = AsyncMock()
        self.ws.send = AsyncMock()

    async def test_host_and_origin(self):
        for headers in ([], [("Host", "localhost")], [("Host", host)] * 2,
                        [("Host", host), ("Origin", "http://localhost:8080")],
                        [("Host", host)] + [("Origin", "http://" + host)] * 2):
            self.ws.request.headers = Headers(headers)
            self.ws.close.reset_mock()
            await bridge_mod["bridge"](self.ws, self.gateway)
            self.ws.close.assert_awaited_once()
            self.assertEqual(self.ws.close.await_args.kwargs["code"], 1008)
        self.assertFalse(self.gateway.method_calls)

    async def test_invalid_packets(self):
        self.ws.request.headers["Origin"] = "http://" + host
        frames = [
            "not json", "[]", '{"op":"subscribe","op":"publish"}', b"{}",
            json.dumps({"op": "subscribe", "topic": "/camera"}),
            json.dumps({"op": "advertise", "topic": "/cmd_vel", "type": "geometry_msgs/msg/Twist"}),
            json.dumps({"op": "call_service", "topic": "/songguo/request"}),
            json.dumps({"op": "publish", "topic": "/songguo/stop", "msg": {}}),
            json.dumps({"op": "publish", "topic": "/songguo/request", "msg": {"data": json.dumps(task)}}),
            json.dumps({"op": "advertise", "topic": "/songguo/status", "type": "std_msgs/msg/String"}),
        ]
        self.ws.__aiter__.return_value = frames
        await bridge_mod["bridge"](self.ws, self.gateway)
        self.assertEqual(len(frames), self.ws.send.await_count)
        for sent in self.ws.send.await_args_list:
            self.assertEqual(json.loads(sent.args[0])["level"], "error")
        self.assertFalse(self.gateway.method_calls)

    async def test_request_limits(self):
        validate = bridge_mod["validate_request"]
        self.assertEqual(validate(json.dumps(task)), task)
        for bad in ({"steps": []}, {"steps": [{"forward_cm": 1}] * 3},
                    {"steps": [{"left_deg": 100}, {"right_deg": 90}]},
                    {"steps": [{"forward_cm": 20}, {"back_cm": 1}]},
                    {"steps": [{"forward_cm": True}]}, {"steps": [{"forward_cm": 1.5}]},
                    {"steps": [{"forward_cm": 0}]}, {"steps": [{"left_deg": 9}]},
                    {"steps": [{"right_deg": 181}]}, {"steps": [{"back_cm": -1}]},
                    {"steps": [{"forward_cm": 1, "back_cm": 1}]}, {"steps": [{"speed": 5}]},
                    {"id": "x" * 49}, {"id": " "}, {"id": 1}, {"extra": 0}):
            with self.assertRaises(ValueError):
                validate(json.dumps({**task, **bad}))
        with self.assertRaises(ValueError):
            validate('{"id":"a","steps":[{"back_cm":1,"back_cm":2}]}')

    def fake_connect(self, url, timeout):
        self.assertEqual(url, "ws://" + host)
        advertised = set()
        ws = MagicMock()

        def send(raw):
            packet = json.loads(raw)
            try:
                reply = bridge_mod["_process"](packet, advertised, self.gateway)
            except ValueError as exc:
                reply = {"op": "status", "level": "error", "msg": str(exc)}
            ws.recv.return_value = json.dumps(reply)
        ws.send.side_effect = send
        return ws

    async def test_tools(self):
        with patch("websocket.create_connection", side_effect=self.fake_connect) as connect:
            async with Client(server) as client:
                self.assertEqual({t.name for t in await client.list_tools()},
                                 {"songguo_status", "songguo_request", "songguo_stop"})
                for name, args in [
                    ("get_topics", {}), ("publish_once", {}), ("songguo_status", {"topic": "/other"}),
                    ("songguo_request", {**task, "steps": [{"forward_cm": 15}, {"back_cm": 6}]}),
                    ("songguo_request", {**task, "steps": [{"left_deg": 100}, {"right_deg": 81}]}),
                    ("songguo_request", {**task, "steps": [{"forward_cm": 21}]}),
                ]:
                    self.assertTrue((await client.call_tool(name, args, raise_on_error=False)).is_error)
                connect.assert_not_called()
                self.assertEqual((await client.call_tool("songguo_status")).data, {"mode": "test"})
                result = await client.call_tool("songguo_request", task)
                self.assertTrue(result.data["gateway_ack"])
                self.gateway.propose.assert_called_once()
                self.assertEqual(json.loads(self.gateway.propose.call_args.args[0]), task)
                self.gateway.propose.side_effect = ValueError("重复 id")
                self.assertTrue((await client.call_tool("songguo_request", task, raise_on_error=False)).is_error)
                self.assertTrue((await client.call_tool("songguo_stop")).data["gateway_ack"])
                self.gateway.emergency.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
