"""本机中文微调建议。没有网络、设备接口或执行权限。

启动时把下方人工标注的短语转成 1–3 字符片段集合，作为最近邻分类器的
训练样本。用每类最高 Dice 相似度比较，低分、近似并列或方向不符就弃权。
分数只用于筛选，未经实车语料校准，不能解释为概率。

只接受单个微调请求。整句语法限制了可识别的口语，陌生说法可能被拒绝。
带代词时 has_target 只表示对话里有搜寻对象，不证明它在车前或路径畅通。
forward_cm 始终沿车头前进。所有返回值仅供上层展示给用户确认。
"""
import re
import unicodedata


MODEL = "songguo-zh-ngram-v1"
_VALUE = {"forward_cm": 3, "back_cm": 3, "left_deg": 15, "right_deg": 15}
_EXAMPLES = {
    "forward_cm": "走近一点 凑近点 靠近些 挪近一点 靠近它一点 离它近点 接近一点 "
                  "往它那儿挪一下 向前一点 往前走一点 前进 前行 向前挪一下 往前开一点 往前移一点",
    "back_cm": "后退 往后走一点 向后挪一下 退一点 倒车 往后退点 向后一点 往后开一点 往后移一点",
    "left_deg": "左转一点 往左转点 向左微转 向左偏一点 往左边转一下",
    "right_deg": "右转一点 往右转点 向右微转 向右偏一点 往右边转一下",
}

# Match the whole utterance. In particular, do not extract a valid substring
# from a prohibition, question, description, condition or action sequence.
_AMOUNT = r"(?:一点点?儿?|点点?儿?|一下|些|一些|一小步|一小段)"
_REQUEST = re.compile(
    r"(?:(?:松果(?:助手)?|小车),?)?"
    r"(?:(?P<far>有点儿?远了?|太远了|离得有点远),?)?"
    r"(?:请你?|麻烦你?|帮我|需要|让小车)?再?(?:稍微|稍稍|微微|慢慢地?)?"
    r"(?P<move>"
    r"(?:[往向][前后](?:走|挪|移动?|开|行驶)?|往后退|向后退|前进|前行|后退|退|倒车"
    r"|(?:靠近|走近|凑近|挪近|接近)它?|离它近|[往向]它那[里儿]?(?:走|挪|移动?)"
    r"|[向往]?[左右](?:边|侧)?(?:微转|转|转动|转向|偏))"
    rf"{_AMOUNT}?"
    r")"
    r"(?:看(?:看|一下|一看)?)?吧?[。!]*"
)


def _grams(text):
    # Keep the direction and verb prominent for short, highly similar phrases.
    text = re.sub("^向", "往", text)
    text = text.replace("那里", "那儿").replace("移动", "移")
    text = re.sub(_AMOUNT + "$", "", text)
    return {text[i:i+n] for n in (1, 2, 3) for i in range(len(text) - n + 1)}


_TRAIN = {action: [_grams(p) for p in examples.split()]
          for action, examples in _EXAMPLES.items()}


def _classify(move):
    features = _grams(move)
    scores = {}
    for action, examples in _TRAIN.items():
        scores[action] = max(2 * len(features & sample) / (len(features) + len(sample))
                             for sample in examples)
    best, second = sorted(scores, key=scores.get, reverse=True)[:2]
    if scores[best] < .52 or scores[best] - scores[second] < .08:
        return None
    # A one-character change can reverse direction. Require explicit agreement.
    marker = {"left_deg": "左", "right_deg": "右", "back_cm": "后退倒",
              "forward_cm": "前近那"}[best]
    return best if any(c in move for c in marker) else None


def infer(text: str, has_target: bool = False) -> dict:
    """Suggest a relative motion for confirmation, or return action=None."""
    rejected = {"action": None, "value": None, "model": MODEL}
    if not isinstance(text, str) or not 0 < len(text) <= 96:
        return rejected
    line = unicodedata.normalize("NFKC", text).replace(" ", "")
    line = re.sub("目标|他|她", "它", line)
    match = _REQUEST.fullmatch(line)
    if not match or match["move"] == "离它近" or ("它" in line and has_target is not True):
        return rejected
    action = _classify(match["move"])
    if not action or (match["far"] and action != "forward_cm"):
        return rejected
    return {"action": action, "value": _VALUE[action], "model": MODEL}
