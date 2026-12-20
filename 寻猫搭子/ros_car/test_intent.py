import unittest

from ros_car.intent import MODEL, infer


class IntentTests(unittest.TestCase):
    def test_single_relative_adjustments(self):
        groups = {
            ("forward_cm", 3): ["需要走近一点", "凑近点看", "向前一点", "松果，请往前挪一下！",
                                "再靠近一点看看", "往前走一点点", "小车，稍微前进一点"],
            ("back_cm", 3): ["后退一点", "往后挪一点", "稍微向后退一下", "退一点点吧"],
            ("left_deg", 15): ["左转一点", "往左转一点", "向左微转", "松果，稍微向左偏一点", "往左侧转"],
            ("right_deg", 15): ["右转一下", "稍微向右转一下", "往右边转一点", "向右微转", "往右侧转"],
        }
        for (action, value), prompts in groups.items():
            for prompt in prompts:
                with self.subTest(prompt=prompt):
                    self.assertEqual(infer(prompt),
                                     dict(action=action, value=value, model=MODEL))

    def test_target_context(self):
        for prompt in ("再靠近它一点", "离它近点", "有点远，再往它那儿挪一下",
                       "松果，有点远，再往它那里挪一下", "靠近目标一点", "往它那里移动一下"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(infer(prompt)["action"])
                self.assertIsNone(infer(prompt, "false")["action"])
                self.assertEqual(infer(prompt, True),
                                 dict(action="forward_cm", value=3, model=MODEL))

    def test_reject_even_with_target(self):
        for prompt in (
            "别前进一点", "不要走近一点", "不用后退一点", "不能左转", "取消右转",
            "前进一点？", "再靠近它一点吗", "可以往前挪一下吗", "怎么让小车右转",
            "如果安全就往前一点", "看到它就走近一点", "需要走近一点的时候提醒我",
            "前面有点远", "我离它近点了", "离它近", "它向前走了一点", "图片里有只猫",
            "小猫在右边，靠近它一点", "靠近左边的它", "往左挪一点", "往它背后挪一下",
            "有点远，后退一点", "转身", "前进一点再右转", "凑近点看一下然后退一点",
            "前进一点，停车", "向左转一点向右转一下", "后退一点\n前进一点",
            "靠近一点3cm", "向前１０厘米", "后退两步", "前进一米", "左转十五度",
            "前进一点 ½ 米", "向前一点°", "向前一点" * 50, "", None, 12,
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(infer(prompt, True)["action"])


if __name__ == "__main__":
    unittest.main()
