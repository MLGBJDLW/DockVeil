# DockVeil

**Windows 11（含 26H2 / Build 26300）星夜浮窗 · 全边缘智能任务栏控制器**

DockVeil 是一款**原生高刷低开销、零 DLL 注入**的 Windows 11 任务栏增强与全边缘（左 / 上 / 右 / 下）自动隐藏工具。界面采用 **逐像素透明 OpenGL 3.30 帧缓冲 + GLSL 实时油画笔触着色器 + Dear ImGui** 打造，配备独立的 C 语言原生 Win32 宿主 `DockVeil.exe`（在任务管理器、开机启动与系统托盘中完整呈现 `DockVeil` 名称与星夜勋章图标）。

> **视觉灵感致谢**：本项目“独立弯月弧线导航 + 有机异形《星夜》悬浮画布”的界面构思受 Bilibili UP 主 **[又是港角日出时](https://space.bilibili.com/357192977)** 的作品 **[《UI设计1》(BV1tBSVztEZa)](https://www.bilibili.com/video/BV1tBSVztEZa/)** 启发，油画母题致敬梵高 1889 年公有领域名作《星月夜》。仓库内所有代码、着色器与图像资源均独立制作，未复用原视频的任何素材或代码。详细归属与免责声明请见 [CREDITS.md](./CREDITS.md)。

---

## 核心特性

- **全边缘自动隐藏 & 桌面工作区释放**：突破 Win11 原生自动隐藏仅限底部的限制，完整支持 **左、上、右、下** 四边停靠；提供“始终隐藏 / 智能避让 / 手动热键”三种策略、开始菜单弹窗保护与全屏游戏防误触。
- **真·悬浮油画胶囊重排 (`DesktopWindowContentBridge`)**：开启悬浮胶囊后，动态重排 Win11 XAML 内容桥尺寸，让**天气、开始按钮、应用图标、系统托盘与时间日期全部优雅收缩进胶囊内**；并采用**双层 GDI 显存预烘焙油画罩层**，以 8-bit 抗锯齿松石青与鎏金厚涂笔触包裹边缘，两端附带飞白笔尖收尾与星芒点缀。
- **高辨识度琉璃材质 & 图标联动**：提供 **原生 / 清透 / 深海亚克力 / 星夜流光 / 自定义色** 五种材质，支持 **图标跟随材质变色 / 保留原色**、**一键切换 Win11 原生深色任务栏底** 以及 **闲置暗化·悬停丝滑点亮**。
- **渐进生长呼吸金边（远暗小 · 近亮大 · 磁吸追随）**：预烘焙 12 级 GDI 硬件图层（每帧 ~12 微秒）；鼠标远离时呈现暗淡短小的微呼吸金芒，靠近时平滑变亮、伸长、加粗并磁吸追随光标。
- **240Hz 满帧性能 & 0% GPU 托盘驻留**：自动适配 60Hz–240Hz 刷新率（高精度内核时钟 + 硬件 VSync）；失焦闲置自动降频至 60Hz；收起至 Win11 原生暗色托盘后渲染完全休眠（**0.00% GPU**）。
- **深度视觉与鼠标交互**：纯矢量弯月 6 页图标导航（悬停展示长段中文详述，支持弯月区滚轮翻页）、“空间”页 **240Hz 零延迟流星彗尾光标映射**、GLSL 鼠标油画漩涡与点击星涟波纹、点击星月触发金色流星雨彩蛋、一键开机自启与收藏预设。
- **原生进程身份 (`DockVeil.exe`)**：通过 GitHub Actions 自动编译的轻量级 C 宿主（[launcher/dockveil_host.c](./launcher/dockveil_host.c)）进程内加载 `.venv` 的 Python 运行时，任务管理器直接显示 `DockVeil` 与定制星夜图标，无额外 `python.exe` 子进程。

---

## 快速安装与使用（跨电脑免 U 盘）

### 方式一：下载 GitHub Release 便携包（推荐，免装 GCC 编译器）

1. 前往本仓库右侧 **[Releases](../../releases)** 页面，下载最新的 **`DockVeil-windows-x64.zip`** 并解压到任意目录。
2. 确保系统已安装 **Python 3.11+**（推荐 Python 3.12–3.14）。
3. 右键或双击运行 **`setup.bat`**（自动创建 `.venv`、安装依赖并生成带星夜图标的 `DockVeil.lnk`）。
4. 双击 **`DockVeil.exe`** 或 **`DockVeil.lnk`** 即可启动！

### 方式二：从源码克隆运行 (`git clone`)

```powershell
git clone https://github.com/MLGBJDLW/DockVeil.git
cd DockVeil
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

- 若本机已安装 MinGW-w64 (`gcc` + `windres`)，`setup.ps1` 会自动编译生成原生 **`DockVeil.exe`**；也可随时单独运行 `launcher\build.bat` 编译。
- 若本机未安装编译器，可从 [Releases](../../releases) 单独下载 `DockVeil.exe` 放入仓库根目录，或直接双击 `launch.vbs` / `start.bat` 无黑框运行。

### 常用命令行参数

```powershell
# 静默启动并直接驻留系统托盘（0% GPU 占用）
.\DockVeil.exe --minimized
```

---

## 目录结构

```text
DockVeil/
├── .github/workflows/build-release.yml  # GitHub Actions 自动编译 DockVeil.exe 与发布 Release
├── assets/                              # 定制星夜油画图层与多尺寸 .ico/.png 勋章图标
├── dockveil/
│   ├── config.py                        # 配置模型与四大场景预设
│   ├── engine.py                        # 零注入高刷 Win32 任务栏与 XAML 胶囊重排引擎
│   ├── edge_glow.py                     # 12 级 GDI 预烘焙渐进呼吸金边
│   ├── taskbar_veil.py                  # 双层 GDI 预烘焙梵高油画风任务栏胶囊罩层
│   ├── tray.py                          # 纯 Win32 原生暗色系统托盘与 TaskbarCreated 自愈
│   ├── native_tweaks.py                 # Win11 26H2 原生注册表项与开机自启管理
│   ├── starry_renderer.py               # OpenGL 3.30 + GLSL 油画流动/视差/漩涡/波纹着色器
│   ├── starry_widgets.py                # 100% 纯矢量弯月图标、240Hz 流星监视台与定制控件
│   ├── starry_art.py                    # 素材解析与纯代码程序化油画回退生成器
│   ├── ui.py                            # 透明异形浮窗主界面与三档省电调度
│   └── win32_api.py                     # Win32 / DWM / 高精度 WaitableTimer 封装
├── launcher/
│   ├── dockveil_host.c                  # 原生 Win32 单进程宿主源码（内嵌图标与版本信息）
│   ├── dockveil.rc                      # Win32 资源脚本 (ICON + VERSIONINFO)
│   └── build.bat                        # MinGW-w64 一键本地编译脚本
├── main.py                              # 单实例入口
├── setup.ps1 / setup.bat                # 新电脑一键初始化环境与快捷方式
├── launch.vbs / start.bat               # 无黑框启动脚本
├── CREDITS.md                           # 详细灵感来源、素材归属与开源致谢
└── LICENSE                              # MIT License
```

---

## 灵感来源、素材引用与开源协议

- **界面灵感**：致谢 Bilibili UP 主 **[又是港角日出时](https://space.bilibili.com/357192977)** 的视频 **[《UI设计1》(BV1tBSVztEZa)](https://www.bilibili.com/video/BV1tBSVztEZa/)**。本项目独立实现全部代码与资源，如有任何署名调整或权益问题欢迎通过 Issue 联系处理。
- **艺术母题**：致敬文森特·梵高《星月夜》(1889，**Public Domain**)。
- **素材与字体**：`assets/` 中全部画布与勋章图标均为本项目独立生成与后处理；**不分发任何商业字体**（运行时仅调用本机 Windows 系统自带字体），UI 图标全部为代码矢量绘制。
- **完整清单与第三方开源许可**：详见 [CREDITS.md](./CREDITS.md)。
- **开源协议**：本项目代码基于 **[MIT License](./LICENSE)** 开源。
