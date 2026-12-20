# 松果小车联调

先在[模拟底盘](http://127.0.0.1:18765/drive#bench)验证「前进 10 cm，再右转 30 度」。网页负责确认和分步执行，[ROS 2 Jazzy 差速控制器](https://github.com/ros-controls/ros2_controllers/tree/jazzy/diff_drive_controller)计算轮速并接收编码器反馈。[ROS MCP Server](https://github.com/robotmcp/ros-mcp-server) 让外部 Agent 提交动作提案、查询进度和请求停车。

## 安装与启动

以下命令均在 `寻猫搭子` 目录执行。安装脚本适用于 Apple 芯片 Mac。首次安装需联网，MCP 需要 `uv`。已有环境可直接启动。

```bash
./ros_car/install.command       # ROS 2，项目内 .ros-env
./ros_car/mcp-install.command   # 外部 Agent 需要，项目内 .ros-mcp
./启动ROS小车.command            # 保持终端打开，Ctrl+C 退出
```

若工作台尚未运行，另开终端执行 `./启动寻猫.command`，它使用项目原有的 `.venv`。打开[控制台](http://127.0.0.1:18765/drive)，在「设备设置 → 控制方式」选择模式，返回工作台后点连接。启动网关或打开网页都不会自动连接实车。

| 模式 | 用途 |
| --- | --- |
| [ESP32 直连](http://127.0.0.1:18765/drive) | 浏览器直接控制实车，绕过 ROS 网关。外部 MCP 的提案和停车对直连无效。 |
| [ROS 2 · 模拟底盘](http://127.0.0.1:18765/drive#bench) | 模拟四轮回传和里程，支持 MCP，无需连接车。手动开启图传时仍使用现场相机。 |
| [ROS 2 · 实车](http://127.0.0.1:18765/drive#ros) | 关闭其他遥控页，选对 ESP32 地址，连接后等底盘就绪。首次测试先架稳车身，让四轮悬空。 |

同一时间网关只接一个工作台。切换模式前先停车、断开。网页里写明距离或角度的指令可直接执行，「走近一点」等模糊指令会先显示建议值。按 **Esc** 中止，若实车未停立即关闭 Motor。

## 接入外部 Agent

把下面配置合并到支持 `mcpServers` 的客户端，用本机绝对路径替换示例路径。客户端通过 stdio 启动服务，使用项目的受限入口。安装脚本不会修改客户端设置。

```json
{
  "mcpServers": {
    "songguo": {
      "command": "/绝对路径/寻猫搭子/ros_car/mcp-server.command",
      "args": []
    }
  }
}
```

1. 调用 `songguo_status()`。首次测试确认 `mode=bench`，且 `controller`、`ready`、`stopped` 均为真。
2. 调用 `songguo_request`，参数可用 `{"id":"demo-001","steps":[{"forward_cm":10},{"right_deg":30}]}`。每次用新 ID，限 1–48 个英文字母、数字、下划线或短横线。
3. `gateway_ack` 仅表示网关收到提案。保持网页在前台，30 秒内核对动作并点「确认执行」。按 `requestId` 查询 `stage`，从 `pending` 到 `running`，以 `completed` 且 `stopped=true` 确认结束。取消或过期会显示 `cancelled` 或 `expired`。回执不明时先查状态，避免重复下发。
4. `songguo_stop()` 可直接请求停车并取消剩余动作，无需等待确认。随后核对 `stopped`。

网关只监听本机回环地址。`127.0.0.1:18790` 接受来自工作台的连接，`127.0.0.1:18791` 只允许单次读取 `/songguo/status`、发布 `/songguo/request` 和 `/songguo/stop`。MCP 客户端不能更改目标地址或直接发布 `cmd_vel`。本机进程仍可访问这些接口，请勿转发端口。

## 单位与实车限制

- MCP 每次 1–2 步，每步一个整数动作。`forward_cm`、`back_cm` 分别为前进、后退，每步 1–20 厘米，总计最多 20 厘米。`left_deg`、`right_deg` 为原地转向，每步 10–180 度，总计最多 180 度。相反方向也累计。
- 手动滑杆默认 10，上限 80，单位为编码器计数 / 50 毫秒。里程以本次连接起点为原点，X 向前、Y 向左，单位为米。状态中的 `yaw` 用弧度，网页显示角度。
- 每计数距离和有效轮距尚未实车标定。轮胎打滑会使里程和转角估算偏离实际。模拟测试无法验证实车精度、通行空间或避障能力。

## 验证

```bash
.ros-mcp/bin/python -I -B ros_car/mcp_test.py  # 离线验证权限和消息
.ros-mcp/bin/python -I ros_car/mcp_smoke.py    # 仅列出三个工具
.ros-mcp/bin/python -I ros_car/mcp_smoke.py --status  # 网关启动后只读状态
```

端到端测试需要 Node.js 22+、Playwright 和 Chrome。保持工作台与 ROS 网关运行，先断开所有底盘会话。下列命令已在模拟底盘通过，使用真实网页和 MCP 进程，摄像头及识别结果由测试模拟。

```bash
TEST_DESK=1 TEST_MCP=1 node ros_car/test_console.cjs
```
