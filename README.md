# SoundFlow Plugins

面向 **PyMSS / Studio** 的插件集合。当前收录一个插件：**Karaoke Studio** —— 把「视频下载 → 音视频处理 → 歌词检索 → 歌词打轴 → 字幕视频生成 → Hi-Res 混流」的完整卡拉OK制作流程，以**纯源码**形态打包成 Studio 里的一个工作台。

<p>
  <img alt="License" src="https://img.shields.io/badge/License-GPL_v3-blue" />
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB" />
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-555" />
  <img alt="PyMSS" src="https://img.shields.io/badge/PyMSS-%E2%89%A5%202.2-8A2BE2" />
</p>

## 目录

- [包含的插件](#包含的插件)
- [快速开始](#快速开始)
- [目录结构](#目录结构)
- [Karaoke Studio 详解](#karaoke-studio-详解)
- [命令行脚本](#命令行脚本)
- [测试](#测试)
- [仓库约定](#仓库约定)
- [许可证与致谢](#许可证与致谢)

## 包含的插件

| 插件 | 目录 | 插件 ID | 分类 | 说明 |
| --- | --- | --- | --- | --- |
| Karaoke Studio | [`karaoke_studio/`](karaoke_studio/) | `pymss.karaoke_studio` | `edit` | 完整六工作流卡拉OK工作台，附带 Skia 字幕渲染器的**源码构建**能力 |

## 快速开始

**安装**（二选一）：

```sh
# 方式一：Studio → 插件 → 从源码安装 → 选择 karaoke_studio 目录
# 方式二：命令行
pymss install ./karaoke_studio
```

**使用**（插件页面上的三步）：

1. **① 环境** —— 选一个目录，点「一键建立环境」。会创建一个独立 venv，装齐全六工作流所需的运行时，PyQt6 固定为 **6.11.0**（与上游 `skia.lock.json` 的 Qt 版本一致，保证源码构建的渲染器字形度量对得上）。
2. **② 构建渲染器（可选）** —— 先「安装 Qt SDK」，再「一键从源码构建」。上游脚本会拉取 Skia 及其锁定的依赖（GB 级）并编译出 protocol-34 的 sidecar。没有 GPU 时自动回退到 Skia Raster（CPU）。已有现成渲染器的话可以跳过这步，用「选择文件 / 从所选目录提取 / 从官方 Release 在线提取」直接挂载。
3. **③ 工作台** —— 选起始模块（可选带一个 `.yurika` / `.sug` 工程），选渲染后端（`自动` / `强制 GPU` / `强制 CPU`），点「打开完整工作台」。

> 首次构建较慢（下载 Skia + Qt SDK，可能几十分钟）。这是「不依赖任何预编译二进制、跨平台可移植」的代价，所有下载都由上游 `skia.lock.json` 锁定版本并做 SHA-256 校验。
>
> 四个下载/构建目录（构建缓存、Qt SDK 根目录、LLVM 根目录、渲染器输出）都可以在页面 ② 里改，留空用默认值，选择会持久化到 Studio 设置里。**Windows 下构建缓存路径请保持纯 ASCII**（上游 GN 的限制）。

## 目录结构

```
SoundFlow-plugins/
├── karaoke_studio/                  # Karaoke Studio 插件
│   ├── __init__.py                  # 入口：from .backend.operations import setup
│   ├── pyproject.toml               # PyMSS 插件清单 + Studio 视图/权限声明
│   ├── config.json                  # 工作台默认配置（音频、打轴、波形、导出…）
│   ├── dictionary.json              # 内置词典数据
│   ├── backend/
│   │   ├── bridge.py                # 导入路径、Qt-free 的 QColor 回退、平台与工具链探测、sidecar 路径解析
│   │   └── operations.py            # 环境管理、Qt SDK 安装、源码构建 sidecar、工作台启动
│   ├── scripts/
│   │   ├── launch_studio.py         # 以源码方式启动上游 KrokHelperQtApp，可指定起始工作流
│   │   └── extract_skia_bundle.py   # 从已安装的 Karaoke Studio 提取可搬运的渲染器 bundle
│   ├── ui/dist/index.html           # Studio 原生页面（环境 / 构建 / 启动）
│   ├── tests/test_karaoke_studio.py # 离线单测（不需要 PyQt、不联网）
│   └── vendor/                      # 上游源码原样内置，未做任何修改
│       ├── krok_helper/             # 上游主程序（六工作流、GUI、渲染引擎）
│       ├── native/subtitle_renderer/# Skia 字幕渲染器 C++ 源码
│       ├── scripts/                 # build_skia_renderer.py、skia_build/ 等
│       ├── assets/  docs/  tests/
│       ├── StrangeUtaGame-main/     # StrangeUtaGame 完整源码（打轴内核）
│       ├── app.py                   # 上游 GUI 入口
│       └── LICENSE  NOTICE  AUTHORS.md  CHANGELOG.md
├── .gitignore
└── README.md
```

## Karaoke Studio 详解

### 六个工作流

| # | 工作流 | 做什么 |
| --- | --- | --- |
| 1 | `video_download` | 下载素材视频（B 站多连接下载，无 aria2c 时退回 yt-dlp 分块下载） |
| 2 | `waveform_align` | 音视频处理与音画对齐，产出可作字幕背景的素材 |
| 3 | `lyrics_search` | 歌词检索与整理 |
| 4 | `lyrics_timing` | 歌词打轴（波形上逐字/逐行标时间，支持 ruby 注音） |
| 5 | `subtitle_render` | 字幕视频生成（Skia GPU 渲染，导唱符、粒子特效） |
| 6 | `hires_mix` | Hi-Res 混流，合成 on vocal / off vocal / 和声版本成品 |

每一步的产物可以一键交接给下一步，不必在文件管理器里来回搬运。

### 为什么是「纯源码」形态

插件目录里**没有任何预编译二进制**（除了 `vendor/` 中上游自己提交的 BASS 音频库）。渲染器在运行时构建到 `~/.pymss/karaoke-studio/sidecar` 或用户指定的输出目录，永远不落在插件目录内。这样做换来的是：跨平台可移植、不绑定某个 release、源码可审计。

### 环境要求

- Python **≥ 3.10**
- Windows 10/11、Linux 或 macOS
- 构建 Skia 渲染器另需：Qt 6.11 SDK（插件可代装）、cmake/ninja（插件可代装）、可用的 C++ 工具链、以及 GB 级磁盘与网络

### 渲染器查找顺序

插件**从不扫描磁盘**去找已安装的 Karaoke Studio，`krok_skia_subtitle_renderer` 只从下面这几处取：

1. 宿主/启动器传入的渲染器环境变量（`KROK_SUBTITLE_SKIA_RENDERER` 等）
2. 配置的渲染器输出目录
3. 默认输出目录 `<env>/skia-renderer`（跟随所选运行环境，切环境即切渲染器）
4. 本插件源码构建写入的 `native/<平台-架构-GPU>/` 精确路径

### 渲染后端与平台识别

渲染后端三选一，插件把它翻译成渲染器自己的选择变量：

| 选项 | 效果 | 实际下发的环境变量 |
| --- | --- | --- |
| `自动` | 沿用上游默认：GPU 优先，失败回退 CPU Raster | 不下发任何变量 |
| `强制 GPU` | 固定 GPU 且**禁止回退**，失败直接报错（不会悄悄变慢） | `KROK_SUBTITLE_SKIA_TARGET=gpu`、`KROK_SUBTITLE_SKIA_FALLBACK=none`、`KROK_SUBTITLE_SKIA_REQUIRE_HARDWARE=1` |
| `强制 CPU` | 强制 Skia Raster | `KROK_SUBTITLE_SKIA_TARGET=raster` |

多显卡时由渲染器自行打分挑选适配器（独显 > 集显 > 其他），不需要手动指定。

平台**全自动识别，无需手选**：Release 包按系统取 `KaraokeStudio-windows.zip` / `-macos.zip` / `-linux.zip`，QML 模块库名随之切换（`subtitle_skia_preview.dll` / `libsubtitle_skia_preview.dylib` / `libsubtitle_skia_preview.so`），`icudtl.dat` 仅 Windows 必需（其他平台有则一并带上）。sidecar 自身不打包 Qt，而是借用运行环境里的 PyQt6（Windows 走 `PATH`，macOS 走 `DYLD_FRAMEWORK_PATH`，Linux 走 `LD_LIBRARY_PATH`）。

GPU 运行时探测只是给 UI 的提示，不是硬性承诺：Windows 看 `vulkan-1.dll`、Linux 看 `vulkaninfo`、macOS 直接认为 Metal 可用（每个受支持的版本都带）。最终拿到哪个适配器由 sidecar 在运行时决定并自行上报。

### 操作接口

- Operation ID：`pymss.karaoke_studio.tool`
- `request` 动作：`environmentInfo`、`createEnvironment`、`installQtSdk`、`buildSidecar`、`launchWorkbench`
- `launchWorkbench` 额外接受 `renderBackend`（`auto` / `gpu` / `cpu`）与 `workflow`、`projectPath`
- `environmentInfo` 回报 `platform`、`arch`、`gpuApi`（构建目标，非硬件探测）、`gpuRuntime`、`releaseAsset`、`previewLibrary`、`sidecarName`
- 所需能力：`app.info`、`files.pickFile`、`files.pickDirectory`、`operations.start`、`operations.cancel`、`settings.read`、`settings.write`

pip 源按顺序尝试：官方 PyPI → 清华 → 阿里云 → 中科大。

## 命令行脚本

```sh
# 以源码方式启动工作台（可指定起始工作流与工程文件）
python karaoke_studio/scripts/launch_studio.py [--workflow video_download] [project.yurika|project.sug]

# 从已安装的 Karaoke Studio 提取可搬运的渲染器 bundle（不扫描磁盘）
python karaoke_studio/scripts/extract_skia_bundle.py --source "<安装目录>" --output "<bundle 目录>"

# 直接从官方 Release 在线提取
python karaoke_studio/scripts/extract_skia_bundle.py --from-release --output "<bundle 目录>"
```

## 测试

离线单测，不需要 PyQt、不联网：

```sh
python -m unittest discover -s karaoke_studio/tests -v
```

## 仓库约定

只提交「让插件能跑起来」所需的内容：

| 入库 | 不入库 |
| --- | --- |
| 插件源码、UI 页面、配置与词典 | `.venv/`、`__pycache__/`、`*.pyc` |
| `vendor/` 上游源码（含其自带资源与 BASS 运行时库） | 编译产物：渲染器 exe、`bin/`、`_internal/` |
| 测试与构建脚本 | `Upstream_source_code/` 下的上游 zip（`vendor/` 已是解包后的完整源码） |
| `README`、`LICENSE`、`NOTICE` | `.workbuddy-ai/` 等本机工作区数据 |

> `vendor/` 内有两类文件是用 `git add -f` 强制纳入的，因为它们虽然被上游自己的 `.gitignore` 忽略，却是运行必需：Linux 版 BASS 音频库（`bass/linux_*/libbass*.so`，上游默认只跟踪 Windows DLL）与 StrangeUtaGame 的内置默认配置（`config/{config,dictionary,singers}.json`，首次启动时会被复制成用户配置）。

## 许可证与致谢

本仓库整体采用 **GNU General Public License v3.0**（见 [LICENSE](LICENSE)），因为它包含并派生自以下 GPL-3.0 项目：

- [karaoke-studio](https://github.com/karaoke-studio/karaoke-studio)（Lin-K Lyrics / 凛K）—— 主程序、六工作流、Skia 字幕渲染器
- [karaoke-helper](https://github.com/Myosotis11037/karaoke-helper) —— Copyright (C) Myosotis11037
- [StrangeUtaGame](https://github.com/Xuan-cc/StrangeUtaGame) —— Copyright (C) Xuan-cc (Hoshiro)，打轴内核

`vendor/` 为上游源码的原样副本，未做任何修改；上游的 `LICENSE`、`NOTICE`、`AUTHORS.md` 一并保留在 `vendor/` 内，第三方组件（aria2、Sparkle、Clipper2、Twemoji 等）的授权与归属详见 [vendor/NOTICE](karaoke_studio/vendor/NOTICE)。

`vendor/StrangeUtaGame-main/src/strange_uta_game/bass/` 下的 `bass*.dll` / `libbass*.so` 是上游仓库自身提交的 BASS 音频运行时库（[un4seen BASS](https://www.un4seen.com/)，非商用免费），打轴与试听依赖它们，故随源码一并保留。

## 免责声明

本插件仅提供音视频与字幕处理工具，不附带任何素材。请仅对你拥有合法权利或已获授权的内容使用它，并遵守来源平台的服务条款与当地法律法规。
