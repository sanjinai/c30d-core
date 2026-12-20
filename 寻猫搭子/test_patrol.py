"""Offline tests for bounded search, no camera, network, payments or serial port."""
import unittest
from patrol import intent, route


class TestPatrol(unittest.TestCase):
    def test_intent(self):
        self.assertEqual(intent("以你为中心，长十米宽三米找一只橘白猫，每前进半米拍照", True),
                         dict(length=10, width=3, target="橘白猫", step=.5))
        self.assertEqual(intent("帮我找一个红色背包", False)["target"], "红色背包")
        self.assertEqual(intent("", True)["target"], "参考图中的目标")
        for req in ["找一个东西", "长31米宽2米找猫", "找猫，每4米拍照"]:
            with self.assertRaises(ValueError):
                intent(req, False)

    def test_route(self):
        plan = route({})
        self.assertFalse(plan["blocked"])
        self.assertEqual(plan["steps"][0]["at"], [1, 0])
        cells = set()
        last = (0, 0)
        for step in plan["steps"]:
            for x, y in step["cells"]:
                self.assertEqual(abs(x-last[0])+abs(y-last[1]), .5)
                self.assertLessEqual(abs(x), 4.5)
                self.assertLessEqual(abs(y), 1.0)
                last = (x, y)
                cells.add(last)
            ops = step["signals"]
            self.assertEqual([op["op"] for op in ops][-3:], ["FORWARD", "STOP", "SNAP"])
            self.assertLessEqual(ops[-3]["metres"], 1)
            self.assertEqual(ops[-2], plan["stop"])
        for y in [-1, 0, 1]:
            self.assertTrue(all((x/2, y) in cells for x in range(-9,10)))

    def test_detour_and_halt(self):
        task = dict(at=[1,0], index=2, blocks=[[2,0]])
        out = route(task)
        self.assertFalse(out["blocked"])
        self.assertIn([2,0],out["gaps"])
        self.assertEqual(out["steps"][0]["signals"][0]["op"],"TURN")
        for step in out["steps"]:
            for x,y in step["cells"]:
                self.assertGreater(max(abs(x-2),abs(y)),.5)
        barred = route(dict(task, width=1))
        self.assertTrue(barred["blocked"])
        self.assertFalse(barred["steps"])
        self.assertEqual(barred["stop"]["vx"],0)
        self.assertEqual(barred["stop"]["wz"],0)
        for bad in [[0,0],[9,1],[.01,0]]:
            with self.assertRaises(ValueError):
                route({"blocks":[bad]})


if __name__ == "__main__":
    unittest.main()
