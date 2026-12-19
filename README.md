# C30D 实车遥控与视觉搜寻

手机通过 ESP32-S3 控制四驱底盘。松果 CAM 负责检测，电脑负责按照片或文字比对。遥控可以独立使用，识别结果不会触发电机。

| 目录 | 核心功能 |
| --- | --- |
| [drive](drive/drive.c) | STM32F407VET6 固件 v1.4，四轮编码器反馈、PWM 调速、失联刹车 |
| [esp](esp/main.py) | MicroPython 热点、[手机遥控页](esp/index.html)、WebSocket 与 UART 转发 |
| [cam](cam/main.py) | MaixCAM2 上的 YOLO11n 检测，按需返回同一帧的 JPEG 和检测框 |
| [vision](vision/search.py) | 18765 的人和猫检测筛选、MeowID 猫脸比对、18788 的中文 CLIP 找物 |

## 实车遥控

1. 用 Clang 和 ARM GNU Binutils 执行 `./drive/build.sh` 生成 `drive/drive.bin`。本仓库不含刷机工具。轮位为 A 右后、B 左后、C 右前、D 左前。
2. ESP32 GPIO17 TX 接底盘 H3 D6 RX，GPIO18 RX 接 D5 TX，共地，115200 8N1。先保持 Motor OFF 检查通信。
3. 复制 `esp/config.example.py` 为 `esp/config.py`，填写自己的热点密码。将 `config.py`、`index.html`、`main.py` 放入 ESP32 根目录并重启。请勿提交实际配置。
4. 手机连接热点，打开 `http://192.168.4.1/`，检查底部遥测时间戳持续更新。仅在可信局域网使用，保持单端操作。按住方向键每 100 ms 续发，松手发停车。ESP32 的指令超时为 500 ms，底盘自身的超时为 300 ms。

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
