"""Bounded rectangle search. Geometry in half-metres, commands are proposals only."""
import heapq
import math
import re

# x is the initial forward axis, y is left. All planning is relative to the start.
VECTORS = [(1, 0), (0, 1), (-1, 0), (0, -1)]
NUM = r"(?:\d+(?:\.\d+)?|[一二两三四五六七八九十]+|半)"
M = r"(?:米|m)"
STRIDE = rf"每(?:隔|前进|走|移动|行驶)?\s*({NUM})\s*{M}"
RECT = rf"({NUM})\s*{M}?\s*[*×x乘]\s*({NUM})\s*{M}?"


def number(s):
    if s == "半":
        return .5
    if re.fullmatch("[一二两三四五六七八九十]+", s):
        lookup = dict(zip("一二三四五六七八九两", [1,2,3,4,5,6,7,8,9,2]))
        if s.count("十") == 1:
            a, b = s.split("十")
            return (lookup.get(a, 1) * 10 + lookup.get(b, 0)) if len(a+b) < 3 else 999
        return lookup.get(s, 999)
    return float(s)


def dimensions(cfg):
    try:
        values = tuple(float(cfg.get(k, d)) for k, d in (("length", 10), ("width", 3), ("step", 1)))
    except (TypeError, ValueError, AttributeError) as e:
        raise ValueError("请检查搜索尺寸") from e
    length, width, step = values
    if not (length.is_integer() and 2 <= length <= 30 and width.is_integer() and 1 <= width <= 10
            and step in (.5, 1, 1.5, 2, 2.5, 3)):
        raise ValueError("长 2–30 米、宽 1–10 米，均取整数。每 0.5–3 米拍照，按半米调整。")
    return dict(length=int(length), width=int(width), step=step)


def intent(prompt, image, defaults=None):
    if not isinstance(prompt, str) or len(prompt) > 360:
        raise ValueError("指令最长 360 字")
    cfg = dict(defaults) if isinstance(defaults, dict) else {}
    text = prompt.strip().lower()
    rect = re.search(RECT, text)
    if rect:
        cfg.update(length=number(rect[1]), width=number(rect[2]))
        text = text.replace(rect[0], "")
    for key, reg in (("length", rf"长(?:度)?(?:是|为|约)?\s*({NUM})\s*{M}"),
                     ("width", rf"宽(?:度)?(?:是|为|约)?\s*({NUM})\s*{M}"), ("step", STRIDE)):
        match = re.search(reg, text)
        if match:
            cfg[key] = number(match[1])
            text = text.replace(match[0], "")
    # Only interpret a target and a constrained search area, never accept motor bytes.
    text = re.split(r"(?:寻找|搜寻|搜一下|搜索|查找|找一找|找找|找到|找下|找一下|找|搜|看看有没有|看看有没)", text)[-1]
    text = re.split(r"[，,。！!？?；;\n]|(?:在|以)(?:你|小车|松果|我|为中心)|每(?:隔|前进|走)|拍照|拍一张|发现后|并且|然后", text)[0]
    text = re.sub(r"^(?:松果[，, ]*|请|帮我|给我|一[个只台把辆张部件条双]|一下|这[个只张]|那[个只张]|我的|[\s、：:])+", "", text)
    text = re.sub(r"^(?:参考|上传的)?(?:图片|照片|图像|图)(?:里面|中|里|上)?的?", "", text).strip(" 的呢吧啊")
    if text in ("东西", "物品", "物体", "目标", "这个", "它", "这只", "图片里的物品", "马上开始", "开始", "开始任务", "开始搜寻", "开始搜索"):
        text = ""
    if not text and not image:
        raise ValueError("请上传参考图，或告诉我想找什么，比如一只蓝色水杯。")
    return {**dimensions(cfg), "target": text[:80] or "参考图中的目标"}


def limits(cfg):
    return cfg["length"] - 1, cfg["width"] - 1


def anchors(cfg):
    """Visit the middle strip, then both sides. Never assume photos cover an unseen gap."""
    x, y = limits(cfg)
    # Dense obligations on every strip. The planner skips only excluded cells,
    # then returns to the first reachable part of the interrupted strip.
    goals = [(k, 0) for k in range(1, x+1)]
    def sweep(row, side):
        goals.extend((k, row) for k in range(side*x, -side*(x+1), -side))
    side = 1
    rows = sorted({*range(2, y+1, 2), *([y] if y else [])})
    for row in rows:
        sweep(row, side)
        side *= -1
    if side == 1:
        goals.extend((k, 0) for k in range(x, 0, -1))
        goals.extend((k, 0) for k in range(-1, -x-1, -1))
    else:
        goals.extend((k, 0) for k in range(-x, 1))
        if y:
            goals.extend((k, 0) for k in range(-1, -x-1, -1))
    side = -1
    for row in rows:
        sweep(-row, side)
        side *= -1
    return goals


def within(p, bounds):
    return all(abs(k) <= b for k, b in zip(p, bounds))


def grid_point(xy, bounds):
    if not isinstance(xy, (list, tuple)) or len(xy) != 2 or not all(
        type(k) in (int, float) and math.isfinite(k) and abs(k) <= 30 and float(k*2).is_integer() for k in xy
    ):
        raise ValueError("点位必须落在半米网格上")
    pos = tuple(int(k*2) for k in xy)
    if not within(pos, bounds):
        raise ValueError("点位超出搜索范围")
    return pos


def metres(p):
    return [i / 2 for i in p]


def detour(start, heading, goal, blocked, bounds):
    """A* with turn cost, no diagonal corner cutting. Obstacles denote excluded robot-centre cells."""
    def h(p):
        return abs(goal[0]-p[0]) + abs(goal[1]-p[1])
    first = (start, heading)
    todo, cost, prev = [(h(start), 0, first)], {first: 0}, {}
    while todo:
        _, g, node = heapq.heappop(todo)
        p, yaw = node
        if g != cost[node]:
            continue
        if p == goal:
            chain = []
            while node != first:
                chain.append(node)
                node = prev[node]
            return list(reversed(chain))
        for direc, (dx, dy) in enumerate(VECTORS):
            q = p[0]+dx, p[1]+dy
            if not within(q, bounds) or q in blocked:
                continue
            new = (q, direc)
            val = g + 1 + (.4 if direc != yaw else 0)
            if val < cost.get(new, math.inf):
                prev[new], cost[new] = node, val
                heapq.heappush(todo, (val + h(q), val, new))
    return None


def signal(op, value=0):
    vx = .10 if op == "FORWARD" else 0
    wz = math.copysign(.35, value) if op == "TURN" else 0
    cmd = dict(op=op, vx=vx, wz=wz)
    if op == "FORWARD":
        cmd["metres"] = value
    if op == "TURN":
        cmd["degrees"] = value
    return cmd


def route(data):
    cfg = dimensions(data)
    bounds = limits(cfg)
    start = grid_point(data.get("at", [0, 0]), bounds)
    blocks = data.get("blocks", [])
    if not isinstance(blocks, list) or len(blocks) > 40:
        raise ValueError("最多可放置 40 个障碍")
    obstacles = {grid_point(p, bounds) for p in blocks}
    if start in obstacles:
        raise ValueError("请在当前位置以外放置障碍")
    # Each marked cell represents a forbidden area, inflated by one half-metre cell.
    blocked = {(x+dx, y+dy) for x, y in obstacles for dx in (-1,0,1) for dy in (-1,0,1)}
    blocked.discard(start)
    goals = anchors(cfg)
    yaw, index = data.get("yaw", 0), data.get("index", 0)
    if type(yaw) != int or yaw not in range(4) or type(index) != int or not 0 <= index <= len(goals):
        raise ValueError("起始方向或进度无效")
    nodes, pos, prev_yaw, gaps = [], start, yaw, []
    for i in range(index, len(goals)):
        goal = goals[i]
        if goal in blocked:
            gaps.append(metres(goal))
            continue
        segment = detour(pos, prev_yaw, goal, blocked, bounds)
        if segment is None:
            return {"blocked": True, "gaps": gaps + [metres(goal)], "steps": [], "stop": signal("STOP")}
        for k, (pt, d) in enumerate(segment):
            nodes.append((pt, d, i + int(k == len(segment)-1)))
            pos, prev_yaw = pt, d
    steps, cells = [], []
    for j, (pt, direction, progress) in enumerate(nodes):
        cells.append(metres(pt))
        if (len(cells) < cfg["step"]*2 and j + 1 < len(nodes) and nodes[j+1][1] == direction):
            continue
        turn = (direction - yaw) % 4
        cmds = [signal("TURN", (turn if turn <= 2 else -1)*90), signal("STOP")] if turn else []
        cmds.extend([signal("FORWARD", len(cells)/2), signal("STOP"), signal("SNAP")])
        steps.append(dict(at=metres(pt), yaw=direction, index=progress, cells=cells, signals=cmds))
        cells, yaw = [], direction
    return {"steps": steps, "blocked": False, "gaps": gaps, "stop": signal("STOP")}
