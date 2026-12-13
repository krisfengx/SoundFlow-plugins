"""Start the complete vendored Karaoke Studio workbench from source.

Follows the upstream ``app.py`` / ``cli.run_gui()`` bootstrap order verbatim and
then shows the requested workflow.  No upstream source file is modified.  Any
Skia sidecar the user supplies is accepted: the client is re-pinned to the
protocol version that binary reports, so no version whitelist applies.

Usage::

    python <plugin>/scripts/launch_studio.py [--workflow video_download] [project.yurika|project.sug]
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
VENDOR_ROOT = PLUGIN_ROOT / "vendor"
# ``strange_uta_game`` has a single home under StrangeUtaGame-main/src.
SUG_SRC = VENDOR_ROOT / "StrangeUtaGame-main" / "src"
for _root in (str(PLUGIN_ROOT), str(VENDOR_ROOT), str(SUG_SRC)):
    if _root not in sys.path:
        sys.path.insert(0, _root)

from backend import bridge

EXPECTED_SKIA_PROTOCOL = 34  # vendor v5.0.1.1: kSkiaProtocolVersion / SKIA_PROTOCOL
WORKFLOWS = (
    "video_download", "waveform_align", "lyrics_search",
    "lyrics_timing", "subtitle_render", "hires_mix",
)
_NOTICE_PATTERNS = (
    "Skia 字幕 sidecar", "Skia sidecar", "KROK_SUBTITLE_SKIA_RENDERER",
    "无法加载预览画布", 'module "Krok.SubtitleSkia" is not installed',
)


def _prepend_qt_bin() -> None:
    try:
        import PyQt6
    except ImportError:
        return
    qt_bin = Path(PyQt6.__file__).resolve().parent / "Qt6" / "bin"
    if qt_bin.is_dir() and str(qt_bin) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(qt_bin) + os.pathsep + os.environ.get("PATH", "")


def _probe_sidecar(executable: Path) -> dict[str, object] | None:
    try:
        process = subprocess.Popen(
            [str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            errors="replace", bufsize=1, env=os.environ.copy(),
        )
    except OSError:
        return None
    lines: queue.Queue[str] = queue.Queue()

    def _reader() -> None:
        try:
            assert process.stdout is not None
            for line in process.stdout:
                lines.put(line.strip())
        except Exception:
            pass

    threading.Thread(target=_reader, daemon=True).start()
    ready: dict[str, object] | None = None
    try:
        payload = json.loads(lines.get(timeout=8.0))
        if isinstance(payload, dict) and payload.get("backend") == "skia" and payload.get("ok"):
            ready = payload
    except (queue.Empty, ValueError, TypeError):
        pass
    try:
        if process.stdin:
            process.stdin.write('{"cmd":"shutdown"}\n')
            process.stdin.flush()
    except (OSError, ValueError):
        pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
    return ready


def _patch_qml_import_dir() -> None:
    """Make source-mode find a *packaged* sidecar's QML preview plugin.

    A released Karaoke Studio keeps Krok.SubtitleSkia at
    ``<sidecar>/_internal/krok_helper/qml``, while upstream source mode looks
    only at ``<sidecar>/qml``.  Apply this for every sidecar (not only protocol
    mismatches): it probes the packaged location first and falls back to the
    original logic, so source-built sidecars are unaffected.
    """
    from krok_helper.subtitle_render.native import skia_process

    original = skia_process.skia_qml_import_dir

    def _qml_dir(binary: Path) -> Path:
        packaged = Path(binary).resolve().parent / "_internal" / "krok_helper" / "qml"
        if (packaged / "Krok" / "SubtitleSkia" / "qmldir").is_file():
            return packaged
        return original(binary)

    skia_process.skia_qml_import_dir = _qml_dir
    quick = sys.modules.get("krok_helper.subtitle_render.frontend.preview.skia_quick_preview")
    if quick is not None:
        quick.skia_qml_import_dir = _qml_dir


def _patch_compatibility(protocol: int) -> None:
    """Re-pin the Python client to the sidecar's own protocol version.

    Called for every accepted sidecar, so a binary from any release can pair
    with this source tree without being refused.
    """
    from krok_helper.subtitle_render.native import skia_process

    skia_process.SKIA_PROTOCOL = protocol
    try:
        from krok_helper.subtitle_render.native import skia_text
    except ImportError:  # module absent in some releases
        return
    skia_text.SKIA_PROTOCOL = protocol


def configure_skia() -> Path | None:
    custom_paths: dict[str, str] = {}
    cache_dir = os.environ.get("PYMSS_KS_CACHE_DIR", "").strip()
    sidecar_dir = os.environ.get("PYMSS_KS_SIDECAR_DIR", "").strip()
    if cache_dir:
        custom_paths["cacheDir"] = cache_dir
    if sidecar_dir:
        custom_paths["sidecarDir"] = sidecar_dir
    candidates = bridge.sidecar_candidates(custom_paths)
    for variable in bridge.SIDECAR_ENV_VARS:
        os.environ.pop(variable, None)
    _prepend_qt_bin()
    seen: set[Path] = set()
    for candidate in candidates:
        if not candidate.is_file():
            continue
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        ready = _probe_sidecar(resolved)
        if ready is None:
            continue
        protocol = ready.get("skia_protocol")
        if not isinstance(protocol, int):
            continue
        os.environ["KROK_SUBTITLE_SKIA_RENDERER"] = str(resolved)
        # The QML preview module must be locatable even when this is a packaged
        # (protocol-matching) sidecar whose module lives under _internal/.
        _patch_qml_import_dir()
        # No protocol whitelist: any sidecar the user supplies is accepted and
        # the client is re-pinned to whatever it reports.  A version the vendor
        # tree predates may still differ in message details, so it is logged as
        # unverified rather than refused.
        _patch_compatibility(protocol)
        if protocol != EXPECTED_SKIA_PROTOCOL:
            print(f"Skia sidecar 兼容模式: {resolved} (protocol {protocol}，"
                  f"本插件源码为 {EXPECTED_SKIA_PROTOCOL}，未经完整验证)", flush=True)
        else:
            print(f"Skia sidecar (源码构建): {resolved}", flush=True)
        return resolved
    print("未找到 Skia sidecar：请在插件页「加载现有渲染器」指定 exe，或「一键从源码构建」生成。", flush=True)
    return None


def _suppress_sidecar_notices() -> None:
    import krok_helper.gui_qt as gui_qt
    import krok_helper.subtitle_render.frontend.main_window as main_window

    def _is_notice(text: str) -> bool:
        return any(pattern in text for pattern in _NOTICE_PATTERNS)

    original_info = main_window.SubtitleRenderWindow._show_error_info_bar

    def _info(self, title, message, *args, **kwargs):
        if _is_notice(f"{title} {message}"):
            return None
        return original_info(self, title, message, *args, **kwargs)

    main_window.SubtitleRenderWindow._show_error_info_bar = _info
    original_error = gui_qt.show_fluent_error

    def _error(parent, message, *args, **kwargs):
        if _is_notice(str(message)):
            return None
        return original_error(parent, message, *args, **kwargs)

    gui_qt.show_fluent_error = _error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch full Karaoke Studio from source")
    parser.add_argument("--workflow", choices=WORKFLOWS, default="video_download")
    parser.add_argument("project", nargs="?")
    args = parser.parse_args(argv)

    sidecar = configure_skia()

    from multiprocessing import freeze_support
    freeze_support()
    from krok_helper.linux_environment import restore_linux_library_path
    restore_linux_library_path()
    from krok_helper.startup_trace import mark as trace
    trace("boot.enter")
    from krok_helper.runtime_profile import configure_source_debug_settings_profile
    from krok_helper.stdio import configure_utf8_stdio
    configure_source_debug_settings_profile()
    configure_utf8_stdio()
    from krok_helper.app_paths import migrate_app_data_dir
    migrate_app_data_dir()
    from krok_helper.logging_config import configure_application_logging
    configure_application_logging()

    from krok_helper.cli import DEFAULT_OFF_NAME_TEMPLATE, DEFAULT_ON_NAME_TEMPLATE, parse_args
    from krok_helper.windows import enable_high_dpi_awareness, set_explicit_app_user_model_id
    from krok_helper.startup_trace import install_qt_message_capture
    from krok_helper.logging_config import install_font_diagnostics
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    upstream_args = parse_args([str(args.project)] if args.project else [])
    log = __import__("logging").getLogger(__name__)
    log.info("插件以源码启动完整工作台, workflow=%s", args.workflow)
    enable_high_dpi_awareness()
    set_explicit_app_user_model_id("KaraokeStudio.Desktop")
    install_qt_message_capture()
    from krok_helper.subtitle_render.frontend.preview.quick_graphics_api import select_quick_graphics_api
    install_font_diagnostics()
    select_quick_graphics_api()
    app = QApplication.instance() or QApplication(sys.argv)
    from strange_uta_game.frontend.dialog_policy import install_frameless_native_sibling_guard
    install_frameless_native_sibling_guard(app)
    install_font_diagnostics(app)
    from krok_helper.localization import apply_language
    from krok_helper.settings import load_app_settings
    from krok_helper.ui_kit import workbench_ui_fonts
    from krok_helper.startup_splash import StartupSplashWindow
    settings = load_app_settings()
    apply_language(settings.ui_language)
    workbench_ui_fonts().set_family(settings.ui_font_family)
    splash = StartupSplashWindow()
    splash.show()
    app.processEvents()

    def progress(percent: int, stage: str) -> None:
        splash.set_progress(percent, stage)
        app.processEvents()

    try:
        progress(4, "正在应用界面主题")
        from krok_helper.theme_workbench import apply_settings_theme
        apply_settings_theme(settings)
        progress(12, "正在加载界面框架")
        from krok_helper.gui_qt import KrokHelperQtApp, _install_global_excepthook, load_taskbar_icon
        if sidecar is None:
            _suppress_sidecar_notices()
        _install_global_excepthook()
        icon = load_taskbar_icon()
        if icon is not None and not (sys.platform == "darwin" and getattr(sys, "frozen", False)):
            app.setWindowIcon(icon)
        window = KrokHelperQtApp(startup_progress=progress)
        if upstream_args.video:
            window.set_video_path(upstream_args.video.expanduser())
        if upstream_args.on_audio:
            window.set_on_vocal_path(upstream_args.on_audio.expanduser())
        if upstream_args.off_audio:
            window.set_off_vocal_path(upstream_args.off_audio.expanduser())
        window.show()
        progress(100, "启动完成")
        splash.finish()

        from krok_helper.workflow import (
            WORKFLOW_HIRES_MIX, WORKFLOW_LYRICS_SEARCH, WORKFLOW_LYRICS_TIMING,
            WORKFLOW_SUBTITLE_RENDER, WORKFLOW_VIDEO_DOWNLOAD, WORKFLOW_WAVEFORM_ALIGN,
        )
        workflow_map = {
            "video_download": WORKFLOW_VIDEO_DOWNLOAD,
            "waveform_align": WORKFLOW_WAVEFORM_ALIGN,
            "lyrics_search": WORKFLOW_LYRICS_SEARCH,
            "lyrics_timing": WORKFLOW_LYRICS_TIMING,
            "subtitle_render": WORKFLOW_SUBTITLE_RENDER,
            "hires_mix": WORKFLOW_HIRES_MIX,
        }

        def _open() -> None:
            if args.project:
                window.open_project_file(Path(args.project).expanduser())
            else:
                window._show_module(workflow_map[args.workflow])

        QTimer.singleShot(0, _open)
        return int(app.exec())
    except BaseException:
        log.exception("启动完整工作台失败")
        splash.close()
        raise


if __name__ == "__main__":
    raise SystemExit(main())
