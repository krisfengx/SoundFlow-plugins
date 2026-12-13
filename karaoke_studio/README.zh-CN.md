# Karaoke Studio 完整工作台插件（全源码）

把整个 Karaoke Studio **v5.0.1.1**（全部 6 个工作流）以**源码**方式封装成 PyMSS Studio 插件，并支持**一键从源码构建** Skia 字幕渲染器。插件里没有任何预编译二进制：只要有 Python 环境和构建工具链，任意平台都能从 vendor 的上游源码构建并运行，不绑定某台机器。

> vendor 源码对应上游 **v5.0.1.1**：`APP_VERSION=5.0.1.1`、Skia `SKIA_PROTOCOL=34`/`kSkiaProtocolVersion=34`，与官方发行版的 sidecar 二进制天然匹配。SUG 也已更新为配套的 `StrangeUtaGame-main.zip`（含 `host_dir_provider` / `notify_host_dirs_changed`），工作台直接以原生 API 加载，无需适配补丁。

## 包含内容

- `vendor/`：逐字复制的上游 `karaoke-studio`（完整 `krok_helper/`、C++ 源码 `native/subtitle_renderer/`、`scripts/` 含 `build_skia_renderer.py` + `skia_build/`、`assets/`、`app.py`）与完整 `StrangeUtaGame-main/` 仓库。SUG 只有一份，位于 `StrangeUtaGame-main/src/strange_uta_game`，由 `sys.path` 直接指向，vendor 根不再放副本。未修改任何上游源码。
- `backend/bridge.py`：仅 sys.path、无 Qt 时的 `QColor` 回退、平台/工具链探测与 sidecar 路径解析。
- `backend/operations.py`：环境管理、Qt SDK 安装、从源码构建 sidecar（驱动未修改的 `build_skia_renderer.py`）、启动工作台。
- `scripts/launch_studio.py`：以源码启动真实 `KrokHelperQtApp`，可选起始工作流。
- `ui/dist/index.html`：原生 Studio SDK 页面（环境 / 构建 / 启动三区）。

## 六个工作流

`video_download`、`waveform_align`、`lyrics_search`、`lyrics_timing`、`subtitle_render`、`hires_mix`。窗口就是上游工作台；Studio 视图是 iframe，无法承载 Qt 控件，因此以独立进程运行。

## 安装与使用

Studio → 插件 → 从来源安装 → 选择本目录；或：

```sh
pymss install ./plugins/karaoke_studio
```

1. **① 运行环境**：选目录，点「一键建立环境」。创建独立 venv，安装完整运行时（PyQt6 / Qt **6.11.0**、Fluent-Widgets、F-Window、WebEngine、ffmpeg 相关、日语注音等）+ 构建工具（cmake / ninja）。pin 到 Qt 6.11.0 是为了与 `skia.lock.json` 一致，使源码构建的 sidecar 字形度量匹配。
2. **② Skia 渲染器**：
   - **已有现成 exe（推荐，免编译）**：在「加载现有渲染器」点「选择文件…」选 `krok_skia_subtitle_renderer.exe`（约 13 MB，来自已安装软件或官方发行版），再点「加载」。插件会把它复制到「渲染器输出目录」（默认 `<运行环境>/skia-renderer`，**不在插件目录内**），工作台立刻可用。插件不会自动扫描本机，路径必须由你指定。
   - **从源码构建（可选）**：「安装 Qt SDK」→「一键从源码构建」。上游脚本从 googlesource 拉取 pin 版本的 Skia 及依赖（GB 级），编译出 protocol 34 的 sidecar。无 GPU 时自动回退 Skia Raster（CPU）。v5.0.1.1 源码与 protocol 34 sidecar 原生匹配，无需桥接。

   **所有下载与构建目录都可自定义**（页面 ② 区四个输入框，留空即用默认值，选择后自动保存到 Studio 设置）：

   | 输入 | 对应上游参数 | 默认 | 控制内容 |
   |---|---|---|---|
   | 构建缓存目录 | `--cache-dir` | `~/.cache/krok-helper/skia-deps` | Skia 源码、12 个依赖、gn/ninja 工具、LLVM 下载、GN 对象、`native/` 构建产物 |
   | Qt SDK 目录 | `--qt-root` | `%LOCALAPPDATA%/krok-helper/qt/6.11.0/<target>` | aqt 安装的 Qt 6.11 SDK（含 Qt Quick） |
   | LLVM 目录 | `--llvm-root` | 自动下载到缓存 `tools/` | 自定义 LLVM 21（Win）/ clang（Linux），避免重复下载 |
   | 渲染器输出目录 | （构建后复制） | `<运行环境>/skia-renderer` | 最终 `krok_skia_subtitle_renderer` 的存放位置 |

   Windows 下构建缓存目录请用纯 ASCII 路径（上游 GN 的限制，中文路径会报错）。
3. **③ 工作台**：选起始模块（可选 `.yurika`/`.sug` 工程），点「打开完整工作台」。

pip 源顺序：官方 PyPI → 清华 → 阿里 → 中科大。

## Operation

- ID：`pymss.karaoke_studio.tool`
- action：`environmentInfo` / `createEnvironment` / `installQtSdk` / `buildSidecar` / `launchWorkbench`

## 渲染器定位（不扫描本机）

插件**不会自动搜索磁盘**去找已安装的 Karaoke Studio。`krok_skia_subtitle_renderer` 只从以下明确位置取：

1. 宿主/启动器传入的渲染器环境变量（`KROK_SUBTITLE_SKIA_RENDERER` 等）
2. 页面里配置的「渲染器输出目录」
3. 渲染器默认输出目录 `<运行环境>/skia-renderer` —— 跟着①区选的运行环境走，换环境就换渲染器；也可用「渲染器输出目录」改成任意位置
4. 本插件自身源码构建写入的 `native/<平台-架构-GPU>/`

所以要么在页面里「选择文件…」指定一个 exe，要么「选择…」指定安装目录后点「从所选目录提取」，要么走「从官方 Release 在线提取」（这条是唯一保留的自动获取，直接下载 GitHub 最新版，不碰本机磁盘）。源码里没有任何本机绝对路径，也没有注册表/常见安装位置的探测逻辑。

提取是**移动**而非复制：脚本先写进临时目录，再把 exe 移到「提取到」目录根、QML 移到该目录的 `qml/Krok/SubtitleSkia/`，最后删掉临时目录。所以磁盘上只留一份，也不会残留 `_internal/` 树；提取完成即已就位，不需要再点一次「加载」。「提取到」留空就落到渲染器输出目录（默认 `<运行环境>/skia-renderer`）。命令行单独用 `extract_skia_bundle.py --output <dir>` 时仍按原样生成可移动包。

**平台自动识别，无需手选**：按当前系统取 `KaraokeStudio-windows.zip` / `KaraokeStudio-macos.zip` / `KaraokeStudio-linux.zip`；QML 插件的库名随之切换（`subtitle_skia_preview.dll` / `libsubtitle_skia_preview.dylib` / `libsubtitle_skia_preview.so`），`icudtl.dat` 仅 Windows 必需（其他平台有则一并带上）。sidecar 自身不打包 Qt：Windows 走 `PATH`，macOS 走 `DYLD_FRAMEWORK_PATH`，Linux 走 `LD_LIBRARY_PATH`，都由运行环境里的 PyQt6 提供。

## 说明

从源码构建较重是设计使然：首次会下载 Skia 与 Qt SDK，可能耗时数十分钟；这正是摆脱预编译二进制、跨平台自给自足的代价。所有下载由上游 `skia.lock.json` 固定并由上游脚本做 SHA-256 校验。
