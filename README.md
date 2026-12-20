# C30D 实车遥控与视觉搜寻

手机通过 ESP32-S3 控制四驱底盘。松果 CAM 负责检测，电脑负责按照片或文字比对。遥控可以独立使用，识别结果不会触发电机。

| 目录 | 核心功能 |
| --- | --- |
| [drive](drive/drive.c) | STM32F407VET6 固件 v1.4，四轮编码器反馈、PWM 调速、失联刹车 |
| [esp](esp/main.py) | MicroPython 热点、[手机遥控页](esp/index.html)、WebSocket 与 UART 转发 |
| [cam](cam/main.py) | MaixCAM2 上的 YOLO11n 检测，按需返回同一帧的 JPEG 和检测框 |
| [vision](vision/search.py) | 18765 的人和猫检测筛选、MeowID 猫脸比对、18788 的中文 CLIP 找物 |
| [寻猫搭子](寻猫搭子/) | 松果物业服务工作台、相机预览、手动遥控、模拟驾驶和可选 ROS 2 网关 |

## 在 Mac 上打开工作台

在仓库根目录执行下列命令。用 Python 3.11 及以上版本即可打开工作台，查看待机页和模拟驾驶无需模型或相机。

```sh
cd 寻猫搭子
python3 -B desk.py --open --drive --patrol --on-demand --external-studio
```

- 浏览器打开[小车工作台](http://127.0.0.1:18765/drive)。[模拟驾驶](http://127.0.0.1:18765/simulate)可以单独试用。按 Ctrl+C 退出。打开网页不会自动连接底盘。
- 默认可选 `c30d-car.local` 和备用热点地址 `192.168.4.1`。若使用手机热点，在启动前用环境变量 `C30D_HOST` 指定 ESP32 的私网 IPv4 地址。可选的 [ROS 2 网关](寻猫搭子/ros_car/README.md) 请使用相同配置。
- 图传按需打开。设置环境变量 `CAM_HOST` 为松果 CAM 的局域网 IP，`CAM_MAC` 为其无线网卡地址，格式为冒号分隔的六组十六进制数。先通过可信渠道核对设备 SSH 主机密钥指纹，并在本机 `known_hosts` 中将该密钥绑定到别名 `songguo-cam`。工作台严格验证主机密钥，巡检模式还会核对板端网卡地址。设备需要 MaixPy 和板载 YOLO 模型。
- 在该目录运行 `python3 -m venv .venv` 和 `.venv/bin/python -m pip install -r requirements.txt` 安装视觉依赖。猫脸比对运行 `.venv/bin/python fetch_models.py`，中文找物运行 `.venv/bin/python semantic.py`，均会联网下载并校验模型。随后用上面的启动命令，改用 `.venv/bin/python` 并去掉 `--external-studio`。
- 可选文字聊天读取本机 `DEEPSEEK_API_KEY`，会将对话文字发送给 DeepSeek。板端语音和视觉服务需另行配置。仓库不含账号、密钥、实拍样例、二维码或模型权重。

### 离线测试

从仓库根目录运行。Python 测试使用模拟数据，无需连接设备。浏览器测试另需 Node.js、Playwright 和 Chrome。

```sh
python3 -B -m unittest test_boost test_telemetry
(cd 寻猫搭子 && python3 -B -m unittest discover)
```

## 实车遥控

1. 用 Clang 和 ARM GNU Binutils 执行 `./drive/build.sh` 生成 `drive/drive.bin`。本仓库不含刷机工具。轮位为 A 右后、B 左后、C 右前、D 左前。
2. ESP32 GPIO17 TX 接底盘 H3 D6 RX，GPIO18 RX 接 D5 TX，共地，115200 8N1。先保持 Motor OFF 检查通信。
3. 复制 `esp/config.example.py` 为 `esp/config.py`，填写自己的热点密码。将 `config.py`、`index.html`、`main.py` 放入 ESP32 根目录并重启。请勿提交实际配置。
4. 手机连接热点，打开 `http://192.168.4.1/`，检查底部遥测时间戳持续更新。仅在可信局域网使用，保持单端操作。按住方向键每 100 ms 续发，松手发停车。ESP32 的指令超时为 500 ms，底盘自身的超时为 300 ms。

当 `GET /status` 返回 `telemetry: query-v2`，表示 ESP32 会在回传停顿或运行状态切换后通过 UART 发送只读 `Q` 查询。查询不会续发运动指令。WebSocket 只推送变化的遥测行，首次收到的可能是缓存帧，连接后要等时间戳持续更新。

### 五分钟手动提速

[ESP32 源码](esp/main.py) 默认双侧限幅 80。只有网页直连手动遥控可申请五分钟提速。ROS、自动搜寻和短动作继续各自限速。板端依据会话与命令判断，无法验证浏览器按钮来源，仅在可信私网使用。

| 发往 `/ws` 的文本 | 行为 |
| --- | --- |
| `b 1` | 仅一个连接，有连续两次时间递增的 STOP 回传，四轮目标、轮速、PWM 全零，最近帧不超过 1.5 秒才可开启。重复请求不续期。 |
| `b ?` | 查询剩余时间，不延长行驶指令有效期。 |
| `b 0` | 关闭已开启的提速模式并请求停车。 |

仅上述请求会返回一条 `b 100 <剩余毫秒>` 或 `b 80 0`。只有收到前者且剩余时间有效才表示已开启。旧固件无答复，网页应保留 80。原有 `v 左 右`、`s` 和 `t T ...` 格式不变。左右均非零且同向时可达 100，单侧为零或反向各限 80。日常松手发 `s` 停车，计时继续。

ESP32 以单调时钟计时。到期、第二客户端接入、断连、行驶指令中断达 500 毫秒或底控回传异常均请求停车并降限。运动中超过 650 毫秒无 RUN 也会退出。看门狗约每 20 毫秒检查一次，新动作进入时也会检查。退出提速后，原连接发来的 `v` 均被忽略，必须松开按键或手柄并发 `s` 才可重新起步。新连接从普通模式开始。

按未标定的 0.093 毫米 / 计数，目标 100 计数 / 50 毫秒约为 0.186 米 / 秒。[底控代码](drive/drive.c#L55-L59) 上限 120，直行 PWM 上限 800/1600，原地旋转 1040/1600。本次未修改底控。电机 7.4 V 仅见于代码注释，铭牌、电流、温升、实速和制动距离尚未验证。五分钟是软件时限，不能作为额定连续运行时长。

在本目录运行 `python3 -B test_boost.py -v` 可用模拟时钟、UART 与 WebSocket 字节流复测，无需设备。

### 使用手机热点

将手机热点设置为 2.4 GHz，电脑和松果 CAM 加入同一热点。仅在可信私人网络中使用，设备间需要允许互访。关闭电机和底盘电源，断开底盘到 ESP32 的 5V 连接，再给 ESP32 接 USB。不要同时接两路电源。

ESP32 使用原来的 MicroPython、原来的 `index.html` 和底控程序。保留 `config.py` 作为备用热点配置。将手机热点名和密码分别保存为板上 `hotspot.py` 中的 `WIFI_NAME` 和 `WIFI_PASSWORD` 两个字符串。不要上传包含密码的文件。更新 `main.py` 后重启，串口会输出 `C30D_READY STA <IP>`。浏览器打开 `http://<IP>/`。改用手机热点后，请根据实际分配的 IP 设置图传页的 ESP32 地址。

连接等待约 15 秒，失败后恢复原热点。断网或更换 IP 会触发停车和重新启动，再次上电会重新尝试手机热点。回退模式中使用原来的 `192.168.4.1`。恢复底盘供电前需先拔掉 USB。保持 Motor OFF 验证遥测，任何时候只开一个遥控页。

## 找人、找猫、找物

在仓库根目录用 Python 3.11+ 和 curl 准备环境。模型可按需下载，也可用环境变量 `C30D_MODELS` 指向已有模型目录。

```sh
python -m pip install -r requirements.txt
python -m vision.models cat
python -m vision.models clip
python -m vision.search --target 猫 --ref cat.jpg scene.jpg
python -m vision.search --target 棕色花盆 scene.jpg
python -m vision.search --ref backpack.jpg scene.jpg
```

相机上运行 `cam/main.py`，需要 MaixPy 和板载 `/root/models/yolo11n.mud`。把下面的主机名换成相机地址。如已有 18765 工作台，可直接用 `http://127.0.0.1:18765/frame`，无需另开相机程序。

```sh
python -m vision.search --camera http://CAM_IP:8000/snap --label person --live
python -m vision.search --camera http://CAM_IP:8000/snap --label cat --live
```

类别检测按帧返回置信度达到 45% 的框。猫脸连续比对时，当前帧和最近三帧中的至少另一帧都要匹配才提示候选。找物比较整图及最多四个检测区域。相似度只供人工复核，找人只检测人员类别。
