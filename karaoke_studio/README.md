# Karaoke Studio — full-source PyMSS plugin

The complete Karaoke Studio workbench (all six workflows) packaged as source,
plus a one-click **from-source build** of the native Skia subtitle renderer.
Nothing is precompiled into the plugin: on any platform, given a Python
environment and toolchain, the workbench and its renderer are built/run from
the vendored upstream sources.

## What is inside

- `vendor/` — verbatim upstream `karaoke-studio` (all of `krok_helper/`,
  `native/subtitle_renderer/` C++ sources, `scripts/` including
  `build_skia_renderer.py` + `skia_build/`, `assets/`, `app.py`) and the full
  `StrangeUtaGame-main/` repository. SUG exists once, at
  `StrangeUtaGame-main/src/strange_uta_game`, reached through `sys.path`; there
  is no duplicate copy at the vendor root. No upstream source file is modified.
- `backend/bridge.py` — import paths, a Qt-free `QColor` fallback for the
  Worker, platform/toolchain detection and sidecar path resolution only.
- `backend/operations.py` — environment management, Qt SDK install,
  from-source sidecar build (drives the unmodified upstream
  `build_skia_renderer.py`), and workbench launch.
- `scripts/launch_studio.py` — starts the real `KrokHelperQtApp` from source
  with a selectable starting workflow.
- `ui/dist/index.html` — native Studio SDK page (environment / build / launch).

## Six workflows

`video_download`, `waveform_align`, `lyrics_search`, `lyrics_timing`,
`subtitle_render`, `hires_mix`. The window is the same upstream Qt workbench;
Studio views are iframes and cannot host Qt widgets, so it runs as a separate
process.

## Install & use

Install via Studio → Plugins → Install from source → select this directory, or:

```sh
pymss install ./plugins/karaoke_studio
```

1. **① Environment** — pick a directory and click "一键建立环境". Creates a
   venv with the full runtime pinned to **PyQt6 / Qt 6.11.0** (the version in
   `skia.lock.json`, so source-built glyph metrics match) plus cmake/ninja/aqt.
2. **② Build renderer (optional)** — "安装 Qt SDK" then "一键从源码构建".
   The upstream script fetches Skia + its pinned dependencies (GB-scale) and
   builds the protocol-34 sidecar, which the plugin discovers automatically.
   Without a GPU it falls back to Skia Raster (CPU). If no sidecar exists, a
   prebuilt one can still be used through a runtime-only compatibility bridge,
   but the plugin never edits `vendor/`.

   **All download/build directories are configurable** (four inputs in section
   ②, empty = default, choices persist in Studio settings):

   | Input | Upstream flag | Default | Controls |
   |---|---|---|---|
   | Build cache | `--cache-dir` | `~/.cache/krok-helper/skia-deps` | Skia source, 12 deps, gn/ninja, LLVM download, GN objects, `native/` output |
   | Qt SDK root | `--qt-root` | `%LOCALAPPDATA%/krok-helper/qt/6.11.0/<target>` | aqt-installed Qt 6.11 SDK with Qt Quick |
   | LLVM root | `--llvm-root` | auto-download into cache `tools/` | custom LLVM 21 (Win) / clang (Linux) |
   | Renderer output | (post-build copy) | `<env>/skia-renderer` | where the final `krok_skia_subtitle_renderer` is stored |

   On Windows keep the build cache path ASCII-only (upstream GN restriction).
3. **③ Workbench** — choose the starting module (optionally a `.yurika`/`.sug`
   project) and click "打开完整工作台".

Pip mirrors are tried in order: official PyPI → Tsinghua → Aliyun → USTC.

## Operation

- ID: `pymss.karaoke_studio.tool`
- Actions (`request` object): `environmentInfo`, `createEnvironment`,
  `installQtSdk`, `buildSidecar`, `launchWorkbench`.

## Renderer lookup (no machine scanning)

The plugin **never searches the disk** for an installed Karaoke Studio.
`krok_skia_subtitle_renderer` is taken only from explicit locations:

1. renderer env vars passed by the host/launcher (`KROK_SUBTITLE_SKIA_RENDERER` …)
2. the configured renderer output directory
3. the default output dir `<env>/skia-renderer` — it follows the selected runtime
   environment, so switching env switches renderer; never the plugin dir
4. the exact `native/<platform-arch-gpu>/` path this plugin's own source build writes

So either pick an exe with "选择文件…", pick an install directory and use
"从所选目录提取", or use "从官方 Release 在线提取" — the only remaining
automatic path, which downloads from GitHub and touches nothing locally. No
machine-specific absolute path, no registry lookup, no common-install probing.

Extraction **moves** rather than copies: the script writes into a temporary
directory, then the exe is moved to the root of the destination and the QML
module to `<destination>/qml/Krok/SubtitleSkia/`, and the temporary directory is
deleted. Only one copy exists, no `_internal/` tree is left behind, and the
renderer is live without a second "加载" click. An empty destination means the
renderer output directory (default `<env>/skia-renderer`). Running
`extract_skia_bundle.py --output <dir>` from the CLI still produces a portable
bundle as before.

**The platform is auto-detected, never selected by hand**: the asset is
`KaraokeStudio-windows.zip` / `KaraokeStudio-macos.zip` /
`KaraokeStudio-linux.zip`, and the QML plugin library name follows
(`subtitle_skia_preview.dll` / `libsubtitle_skia_preview.dylib` /
`libsubtitle_skia_preview.so`). `icudtl.dat` is required on Windows only and is
carried along elsewhere when the release ships it. The sidecar never bundles Qt
itself: it borrows it from the runtime environment through `PATH` (Windows),
`DYLD_FRAMEWORK_PATH` (macOS) or `LD_LIBRARY_PATH` (Linux).

## Notes

The from-source build is heavy by design: first build downloads Skia and Qt SDK
and may take tens of minutes. This is the price of being independent of any
precompiled binary and portable across platforms. All downloads are pinned by
upstream `skia.lock.json` and verified by SHA-256 by the upstream scripts.
