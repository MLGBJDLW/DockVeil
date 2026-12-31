# Credits, Inspiration & Asset Attribution / 灵感来源、素材归属与开源致谢

本文件清晰说明 **DockVeil** 的视觉灵感来源、图像素材生成与版权归属、字体使用方式以及第三方开源依赖许可，确保尊重每一位原作者的创意与权益。

---

## 1. 界面视觉与交互灵感来源 (UI Layout & Visual Inspiration)

- **Bilibili UP 主**：[又是港角日出时](https://space.bilibili.com/357192977)
- **参考视频**：[《UI设计1》 (BV1tBSVztEZa)](https://www.bilibili.com/video/BV1tBSVztEZa/)

**原创性与边界说明**：
- DockVeil 的“左侧独立弯月形弧线导航 + 右侧有机星夜异形浮窗”的布局构思与动态油画感界面风格受到上述视频的视觉启发。
- 本仓库中**未提取、未复制、未包含**原视频或原作品的任何图像文件、纹理素材、着色器代码、字体文件或源代码。
- DockVeil 的全部 Python/C 源码、OpenGL 3.30 GLSL 油画流动着色器、Win32 任务栏全边缘自动隐藏与胶囊重排引擎以及纯矢量 UI 控件均从零独立编写。
- **权益与联络声明**：如上述视频原作者对本项目的视觉致敬、署名方式或任何细节存在异议，请随时通过本仓库的 GitHub Issues 联系作者，我们将在收到消息后第一时间尊重并配合调整或移除相关内容。

---

## 2. 艺术母题与公有领域声明 (Public Domain Artistic Heritage)

- 本项目的油画视觉主题致敬荷兰后印象派画家 **文森特·梵高 (Vincent van Gogh)** 于 1889 年创作的传世名画 **《星月夜》(The Starry Night)**。
- 该画作原件创作于 1889 年（现藏于纽约现代艺术博物馆 MoMA），在包括中国、美国与欧盟在内的全球司法管辖区均已进入**公有领域 (Public Domain)**。

---

## 3. 仓库内图像素材归属 (Repository Visual Assets)

本仓库 `assets/` 目录下的图像与图标文件均属于为 DockVeil 单独创作与处理的衍生视觉素材：

| 路径 | 来源与说明 |
| :--- | :--- |
| `assets/starry_master/layer_main.png` | 基于公有领域《星夜》母题通过 AI 图像生成并经程序化去绿幕、溢色抑制与多层分离后处理得到的原创异形主画布图层 |
| `assets/starry_master/layer_crescent.png` | 同上处理分离得到的左侧独立弯月导航油画图层 |
| `assets/starry_master/hit_mask.npy` | 由上述图层 Alpha 通道自动生成的 2D 点击穿透判定矩阵 |
| `assets/logo.png` / `assets/logo.ico` | 为 DockVeil 定制生成并处理的多尺寸圆形星夜勋章应用图标（运行态） |
| `assets/logo_paused.png` / `assets/logo_paused.ico` | 为 DockVeil 定制生成的银灰星夜勋章图标（暂停态） |

> 注：[dockveil/starry_art.py](./dockveil/starry_art.py) 同样内置了 100% 纯程序化油画笔触画布生成器；若移除了 `assets/starry_master/` 预生成图层，程序会自动无缝回退至纯代码程序化生成画布。

---

## 4. 字体与矢量图标声明 (Fonts & Vector Icons)

- **零第三方商业字体分发**：本仓库**不包含、不打包、不分发**任何商业字体或第三方图标字体文件。
- **运行时读取系统自带字体**：界面文本在运行时动态读取用户本机 Windows 系统目录 `C:\Windows\Fonts\` 中已预装的字体（`Georgia`、`华文中宋 STZHONGS.TTF` 或 `微软雅黑 msyh.ttc`）。
- **100% 纯代码矢量图标**：左侧弯月导航徽章、顶部控制栏、底部收藏星标与按钮图标全部使用 Dear ImGui `ImDrawList` 几何路径实时绘制，不依赖任何外部图标集。

---

## 5. 第三方开源依赖许可 (Third-Party Open-Source Licenses)

感谢以下优秀开源项目为 DockVeil 提供了底层图形与计算能力：

| 库名称 | 用途 | 开源协议 | 项目地址 |
| :--- | :--- | :--- | :--- |
| **Dear ImGui / imgui-bundle** | 硬件加速即时模式 UI 与矢量绘制引擎 | MIT License | https://github.com/pthom/imgui_bundle |
| **GLFW / PyGLFW** | 逐像素透明 OpenGL 窗口与高刷 VSync 管理 | zlib/libpng License | https://github.com/glfw/glfw |
| **PyOpenGL** | OpenGL 3.30 Core 与 GLSL 着色器绑定 | BSD License | https://github.com/mcfletch/pyopengl |
| **NumPy** | 向量化点击穿透矩阵与油画胶囊笔触场计算 | BSD-3-Clause License | https://github.com/numpy/numpy |
| **Pillow (PIL Fork)** | 纹理加载、图标封装与位图后处理 | MIT-CMU / HPND License | https://github.com/python-pillow/Pillow |

---

## 6. 免责声明 (Disclaimer)

- DockVeil 仅通过 Windows 官方公开的 Win32 / DWM / Shell API 及当前用户注册表 (`HKCU`) 实现任务栏全边缘隐藏与样式自定义，**不向 `explorer.exe` 或系统进程注入任何 DLL**，亦不修改系统核心文件。
- 软件按“现状 (AS IS)”基于 [MIT License](./LICENSE) 免费提供学习与个人桌面美化使用；若 Windows 后续系统更新导致部分 26H2 XAML 行为变化，可随时点击界面右上角“安全还原”按钮或直接退出程序恢复系统原生任务栏状态。
