"""PyMSS Operation for the full, source-based Karaoke Studio plugin.

The complete upstream Karaoke Studio tree (all 6 workflows) and the full
StrangeUtaGame repository live verbatim under ``vendor/``.  This module is the
only plugin-specific code: it manages a user-selected Python environment,
builds the Skia subtitle renderer *from source* by driving the unmodified
upstream ``scripts/build_skia_renderer.py``, and launches the real workbench as
a separate process (a Studio view is an iframe and cannot host Qt widgets).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import bridge

OPERATION_ID = "pymss.karaoke_studio.tool"

# Full runtime dependency set for all 6 workflows, taken from upstream
# build_windows.bat / requirements-dev.txt.  PyQt6 is pinned to the version
# required by the native Skia build lock (skia.lock.json qt_version = 6.11.0)
# so a source-built sidecar's glyph metrics match the Python/Qt runtime.
QT_BINDING_VERSION = "6.11.0"
RUNTIME_PACKAGES = (
    f"PyQt6=={QT_BINDING_VERSION}",
    f"PyQt6-Qt6=={QT_BINDING_VERSION}",
    "PyQt6-WebEngine==6.11.0",
    "PyQt6-WebEngine-Qt6==6.11.0",
    "PyQt6-Fluent-Widgets",
    "PyQt6-Frameless-Window",  # import name: qframelesswindow
    "numpy", "charset-normalizer", "fonttools", "requests", "psutil",
    "sounddevice", "soundfile", "pedalboard",
    "pillow", "pykakasi", "jaconv", "pyphen", "sudachipy", "sudachidict_small",
    "jieba==0.42.1", "pypinyin==0.55.0",
    "yt-dlp[default]", "segno==1.6.6",
)
# Toolchain packages needed by build_skia_renderer.py (cmake/gn/ninja are
# resolved by the upstream script itself once cmake is importable).
BUILD_PACKAGES = ("cmake>=3.28", "ninja")
# Upstream ensure_qt_sdk.ps1 pins this exact aqtinstall commit: 3.3.0 from PyPI
# cannot read the Qt 6.11 repository layout.
AQT_REQUIREMENT = "aqtinstall @ git+https://github.com/miurahr/aqtinstall.git@bbfb1f7c0590b9eb3fa91356e75bb64fb15d3643"

PIP_INDEXES = (
    "https://pypi.org/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://mirrors.ustc.edu.cn/pypi/simple/",
)

_ENV_MODULES = (
    "PyQt6", "qfluentwidgets", "qframelesswindow", "numpy", "charset_normalizer",
    "fontTools", "requests", "psutil", "sounddevice", "soundfile", "pedalboard",
    "PIL", "pykakasi", "jaconv", "pyphen", "sudachipy", "sudachidict_small",
    "jieba", "pypinyin", "yt_dlp", "segno", "cmake",
)
_ENV_PROBE = (
    "import json,sys;"
    f"mods={json.dumps(list(_ENV_MODULES))};"
    "out={};"
    "\nfor m in mods:\n"
    " try:\n"
    "  mod=__import__(m); out[m]=getattr(mod,'__version__','ok')\n"
    " except Exception as e: out[m]='MISSING:'+type(e).__name__\n"
    "try:\n"
    " from PyQt6.QtCore import PYQT_VERSION_STR, qVersion\n"
    " out['PYQT_VERSION_STR']=PYQT_VERSION_STR; out['Qt']=qVersion()\n"
    "except Exception as e: out['Qt']='MISSING:'+type(e).__name__\n"
    "print(json.dumps({'version':sys.version.split()[0],'modules':out}))"
)


def default_environment_dir() -> Path:
    """Default env location (system drive, under the user home).

    Just a starting value — the Studio page shows it in an editable field and
    the user can pick any directory via ``envDir`` before creating the env.
    """
    return bridge.DEFAULT_ENV_DIR


def default_build_cache_dir() -> Path:
    return Path.home() / ".cache" / "krok-helper" / "skia-deps"


def default_qt_sdk_root() -> Path:
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return local / "krok-helper" / "qt" / QT_BINDING_VERSION / "msvc2022_64"
    return Path.home() / ".cache" / "krok-helper" / "qt" / QT_BINDING_VERSION / "gcc_64"


def gpu_api_default() -> str:
    return bridge.gpu_api_default()


def native_key() -> str:
    return bridge.native_key()


def native_output_dir(cache_dir: Path | None = None) -> Path:
    return (cache_dir or default_build_cache_dir()) / "native" / native_key()


def resolve_paths(payload: dict[str, Any] | None = None, *, explicit: dict[str, Any] | None = None) -> dict[str, str]:
    """Merge user-defined directories with defaults.

    Every directory that the upstream build downloads into or emits artifacts
    into is configurable here: the Skia source/deps/gn/ninja cache, the Qt SDK,
    the LLVM toolchain, and the final sidecar output.  ``--cache-dir`` is the
    single upstream flag that owns source/externals/tools/GN objects/native
    build output; Qt and LLVM have their own flags.

    ``sidecarDir`` follows ``envDir`` by default: the renderer belongs to one
    environment, so it is stored as ``<envDir>/skia-renderer`` unless the user
    sets an explicit directory.
    """
    values = dict(payload or {})
    if explicit:
        values.update(explicit)

    def pick(key: str, default: Path) -> Path:
        raw = str(values.get(key) or "").strip()
        return Path(raw).expanduser() if raw else default

    env_dir = pick("envDir", bridge.DEFAULT_ENV_DIR)
    cache = pick("cacheDir", default_build_cache_dir())
    qt_sdk = pick("qtSdkRoot", default_qt_sdk_root())
    llvm_raw = str(values.get("llvmRoot") or "").strip()
    sidecar = pick("sidecarDir", bridge.default_sidecar_dir(env_dir))
    return {
        "envDir": str(env_dir),
        "cacheDir": str(cache),
        "qtSdkRoot": str(qt_sdk),
        "llvmRoot": str(Path(llvm_raw).expanduser()) if llvm_raw else "",
        "sidecarDir": str(sidecar),
        "nativeDir": str(native_output_dir(cache)),
        "sourceDir": str(cache / "src" / "skia"),
        "toolsDir": str(cache / "tools"),
        "downloadsDir": str(cache / "downloads"),
    }


# Backwards-compatible aliases used by tests/older callers.
def build_cache_dir() -> Path:
    return default_build_cache_dir()


def _interpreter(env_dir: Path) -> Path:
    if os.name == "nt":
        return env_dir / "Scripts" / "python.exe"
    return env_dir / "bin" / "python"


def _pip_install(python: Path, packages: tuple[str, ...], on_progress: Callable[[str, int, str], None] | None,
                 phase: str, base: int, span: int) -> None:
    """Install packages, trying each configured index in order."""
    failures: list[str] = []
    total = len(PIP_INDEXES)
    for position, index in enumerate(PIP_INDEXES, start=1):
        command = [
            str(python), "-m", "pip", "install", "--disable-pip-version-check",
            "--timeout", "20", "--retries", "3",
            "--index-url", index, *packages,
        ]
        percent = base + int(span * (position - 1) / total)
        if on_progress:
            on_progress(phase, percent, f"正在安装依赖（源 {position}/{total}）…")
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        lines: list[str] = []
        try:
            assert process.stdout is not None
            for line in process.stdout:
                text = line.rstrip()
                if not text:
                    continue
                lines.append(text[-500:])
                if len(lines) > 100:
                    lines.pop(0)
                if any(word in text for word in ("Downloading", "Collecting", "Installing")):
                    if on_progress:
                        on_progress(phase, min(percent + 12, base + span), text[:240])
        finally:
            process.wait(timeout=1800)
        if process.returncode == 0:
            return
        failures.append(f"{index}: " + "\n".join(lines[-6:]))
        if on_progress:
            on_progress(phase, base + int(span * position / total), f"源 {index} 失败，切换下一个")
    raise RuntimeError("所有 pip 源均安装失败:\n" + "\n\n".join(failures[-3:]))


def _sdk_report(paths: dict[str, str]) -> dict[str, Any]:
    qt_root = Path(paths["qtSdkRoot"])
    return {
        "platform": bridge.platform_key(), "arch": bridge.arch_key(),
        # gpuApi is the artifact/build key, not a probe of this machine's GPU.
        "gpuApi": bridge.gpu_api_default(),
        "gpuRuntime": _has_vulkan(),
        # What the Release extractor will actually fetch on this host, so the UI
        # can show that the platform is detected rather than chosen.
        "releaseAsset": bridge.release_asset(),
        "previewLibrary": bridge.preview_library(),
        "sidecarName": bridge.sidecar_name(),
        "qtRoot": str(qt_root),
        "qtReady": (qt_root / "lib" / "cmake" / "Qt6" / "Qt6ConfigVersionImpl.cmake").is_file(),
        "llvmRoot": paths["llvmRoot"],
        "cacheDir": paths["cacheDir"],
        "sourceDir": paths["sourceDir"],
        "toolsDir": paths["toolsDir"],
        "downloadsDir": paths["downloadsDir"],
        "nativeDir": paths["nativeDir"],
        "sidecarDir": paths["sidecarDir"],
        "sidecar": str(bridge.sidecar_path(paths) or ""),
    }


def environment_status(env_dir: Path, *, paths: dict[str, Any] | None = None) -> dict[str, Any]:
    env = Path(env_dir).expanduser()
    python = _interpreter(env)
    resolved = resolve_paths(paths)
    status: dict[str, Any] = {
        "envDir": str(env), "python": str(python), "exists": python.is_file(),
        "version": "", "qtVersion": "", "pyqtBinding": "", "modules": {},
        "ready": False, "message": "",
        "paths": resolved,
        "sdk": _sdk_report(resolved),
    }
    if not status["exists"]:
        status["message"] = "环境尚未创建"
        return status
    try:
        completed = subprocess.run(
            [str(python), "-c", _ENV_PROBE],
            capture_output=True, text=True, timeout=90, check=False,
        )
        if completed.returncode:
            status["message"] = (completed.stderr or "环境探测失败").strip()[-800:]
            return status
        candidates = [
            line.strip() for line in completed.stdout.splitlines()
            if line.strip().startswith("{") and '"modules"' in line
        ]
        if not candidates:
            raise ValueError("Environment probe returned no JSON payload")
        data = json.loads(candidates[-1])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        status["message"] = f"环境探测失败: {error}"
        return status
    status["version"] = str(data.get("version") or "")
    status["modules"] = dict(data.get("modules") or {})
    status["qtVersion"] = str(status["modules"].pop("Qt", ""))
    status["pyqtBinding"] = str(status["modules"].pop("PYQT_VERSION_STR", ""))
    missing = [name for name, value in status["modules"].items() if str(value).startswith("MISSING:")]
    status["ready"] = not missing
    status["message"] = "环境就绪" if not missing else "缺少依赖: " + ", ".join(missing)
    return status


def create_environment(
    env_dir: Path,
    *,
    paths: dict[str, Any] | None = None,
    on_progress: Callable[[str, int, str], None] | None = None,
) -> dict[str, Any]:
    env = Path(env_dir).expanduser()
    if not env.is_absolute():
        raise ValueError("Environment directory must be an absolute path")
    if len(str(env)) > 240:
        raise ValueError("Environment directory path is too long")
    python = _interpreter(env)

    def report(phase: str, percent: int, message: str) -> None:
        if on_progress:
            on_progress(phase, percent, message)

    try:
        env.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ValueError(f"Cannot create environment directory: {error}") from error
    if not python.is_file():
        report("creating_venv", 2, "正在创建 Python 虚拟环境…")
        completed = subprocess.run(
            [sys.executable, "-m", "venv", str(env)],
            capture_output=True, text=True, timeout=600, check=False,
        )
        if completed.returncode or not python.is_file():
            raise RuntimeError((completed.stderr or "venv creation failed").strip()[-1200:])
    report("creating_venv", 10, "虚拟环境已就绪")
    _pip_install(python, RUNTIME_PACKAGES, report, "installing_dependencies", 12, 66)
    report("installing_build_tools", 80, "正在安装构建工具（cmake / ninja / aqt）…")
    _pip_install(python, BUILD_PACKAGES, report, "installing_build_tools", 80, 14)
    status = environment_status(env, paths=paths)
    if not status["ready"]:
        raise RuntimeError(status["message"] or "Environment verification failed")
    report("environment_ready", 100, "环境已就绪")
    return status


def install_qt_sdk(
    python: Path,
    *,
    paths: dict[str, Any] | None = None,
    on_progress: Callable[[str, int, str], None] | None = None,
) -> Path:
    """Install the Qt 6.11 SDK (with Qt Quick) matching PyQt6, cross-platform.

    ``qtSdkRoot`` is the exact SDK root (…/<version>/<target>).  aqt installs
    into <outputdir>/<version>/<target>, so the parent of ``qtSdkRoot`` is used
    as ``--outputdir``; this keeps the checked path equal to the installed path
    even when the user relocates it.
    """
    resolved = resolve_paths(paths)
    qt_root = Path(resolved["qtSdkRoot"])
    config = qt_root / "lib" / "cmake" / "Qt6" / "Qt6ConfigVersionImpl.cmake"
    if config.is_file() and QT_BINDING_VERSION in config.read_text(encoding="utf-8", errors="ignore"):
        return qt_root
    if on_progress:
        on_progress("installing_qt_sdk", 0, "正在安装 Qt SDK（含 Qt Quick，约数百 MB）…")
    # Ensure the pinned aqtinstall is present (PyPI 3.3.0 cannot read Qt 6.11 repo).
    probe = subprocess.run(
        [str(python), "-c", "import aqtinstall"],
        capture_output=True, check=False,
    )
    if probe.returncode:
        for index in PIP_INDEXES:
            install = subprocess.run(
                [str(python), "-m", "pip", "install", "--disable-pip-version-check",
                 "--timeout", "20", "--retries", "2",
                 "--index-url", index, AQT_REQUIREMENT],
                capture_output=True, text=True, check=False,
            )
            if install.returncode == 0:
                break
        else:
            raise RuntimeError("无法安装 aqtinstall（需访问 GitHub 与 pip 源）")
    if os.name == "nt":
        archives = "qtbase qtdeclarative"
        target = "win64_msvc2022_64"
    elif sys.platform == "darwin":
        archives = "qtbase qtdeclarative"
        target = "clang_64"
    else:
        archives = "qtbase qtdeclarative"
        target = "gcc_64"
    # aqt layout: <outputdir>/<version>/<target>. qtSdkRoot already ends with
    # <version>/<target>, so its parent is the correct --outputdir.
    outputdir = qt_root.parent.parent
    outputdir.mkdir(parents=True, exist_ok=True)
    command = [
        str(python), "-m", "aqt", "install-qt",
        bridge.platform_key(), "desktop", QT_BINDING_VERSION, target,
        "--archives", *archives.split(), "--outputdir", str(outputdir),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode:
        raise RuntimeError((completed.stderr or completed.stdout or "aqt failed").strip()[-1200:])
    installed = outputdir / QT_BINDING_VERSION / target
    if installed.is_dir():
        qt_root = installed
    if on_progress:
        on_progress("installing_qt_sdk", 100, "Qt SDK 已就绪")
    return qt_root


def build_sidecar(
    env_dir: Path,
    *,
    paths: dict[str, Any] | None = None,
    on_progress: Callable[[str, int, str], None] | None = None,
) -> dict[str, Any]:
    """Drive the unmodified upstream build_skia_renderer.py to build the sidecar from source."""
    env = Path(env_dir).expanduser()
    python = _interpreter(env)
    if not python.is_file():
        raise ValueError("Environment not created. Click '一键建立环境' first.")
    resolved = resolve_paths(paths)

    def report(phase: str, percent: int, message: str) -> None:
        if on_progress:
            on_progress(phase, percent, message)

    platform_name = bridge.platform_key()
    arch = bridge.arch_key()
    gpu_api = bridge.gpu_api_default()
    cpu_only = gpu_api == "vulkan" and not _has_vulkan()
    qt_root = install_qt_sdk(python, paths=resolved, on_progress=on_progress)

    script = bridge.SCRIPTS_ROOT / "build_skia_renderer.py"
    if not script.is_file():
        raise RuntimeError("Upstream build_skia_renderer.py missing from vendor")
    command = [
        str(python), str(script),
        "--platform", platform_name, "--arch", arch,
        "--cache-dir", resolved["cacheDir"],
        "--qt-root", str(qt_root),
    ]
    if resolved["llvmRoot"]:
        command += ["--llvm-root", resolved["llvmRoot"]]
    if cpu_only:
        command.append("--cpu-only")
    else:
        command += ["--gpu-api", gpu_api]

    report("building_sidecar", 0,
           "正在从源码构建 Skia（首次需下载 Skia 及依赖，GB 级，可能需要数十分钟）…")
    process = subprocess.Popen(
        command, cwd=str(bridge.VENDOR_ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    lines: list[str] = []
    assert process.stdout is not None
    for line in process.stdout:
        text = line.rstrip()
        if not text:
            continue
        lines.append(text[-500:])
        if len(lines) > 200:
            lines.pop(0)
        if any(word in text.lower() for word in ("download", "ninja", "gn gen", "building", "ctest", "passed")):
            report("building_sidecar", min(90, len(lines) // 4), text[:240])
    process.wait(timeout=7200)
    if process.returncode:
        raise RuntimeError("源码构建失败:\n" + "\n".join(lines[-15:]))

    # Prefer the freshly built artifact in the native dir; publish a copy into
    # the user-defined sidecarDir so the launcher discovers it without env vars.
    native = Path(resolved["nativeDir"])
    built = native / bridge.sidecar_name()
    sidecar = built.resolve() if built.is_file() else bridge.sidecar_path(resolved)
    if built.is_file():
        target_dir = Path(resolved["sidecarDir"])
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / bridge.sidecar_name()
            shutil.copy2(built, target)
            sidecar = target.resolve()
        except OSError:
            # Custom output dir may be unwritable; the native build artifact
            # is still valid and remains discoverable via cacheDir.
            pass
    report("build_complete", 100, "Skia sidecar 已从源码构建完成")
    return {
        "operation": "karaoke_studio", "action": "buildSidecar", "built": True,
        "sidecar": str(sidecar or ""), "platform": platform_name, "arch": arch,
        "gpuApi": "raster" if cpu_only else gpu_api,
        "paths": resolved,
        "message": "Skia 字幕渲染器已从源码构建完成",
    }


_QML_MODULE_REL = Path("Krok") / "SubtitleSkia"


def _find_qml_module(sidecar: Path) -> Path | None:
    """Find the Krok.SubtitleSkia QML plugin shipped next to an installed sidecar.

    Packaged apps keep it at ``_internal/krok_helper/qml/Krok/SubtitleSkia``;
    source builds use ``<native>/<key>/qml/Krok/SubtitleSkia``.  The in-process
    preview engine needs this plugin in addition to the sidecar exe.
    """
    library = "subtitle_skia_preview.dll" if os.name == "nt" else (
        "libsubtitle_skia_preview.dylib" if sys.platform == "darwin" else "libsubtitle_skia_preview.so")
    bases: list[Path] = [sidecar.parent]
    base = sidecar.parent
    for _ in range(4):
        base = base.parent
        if base == base.parent or len(base.parts) < 2:
            break
        bases.append(base)
    seen: set[Path] = set()
    for root in bases:
        candidates = [
            root / "qml" / _QML_MODULE_REL,
            root / "_internal" / "krok_helper" / "qml" / _QML_MODULE_REL,
            root / "Contents" / "Frameworks" / "qml" / _QML_MODULE_REL,
            root / "krok_helper" / "qml" / _QML_MODULE_REL,
        ]
        for candidate in candidates:
            resolved = candidate.resolve() if candidate.exists() else candidate
            if resolved in seen:
                continue
            seen.add(resolved)
            if (candidate / "qmldir").is_file() and (candidate / library).is_file():
                return candidate
    return None


def _deploy_qml_module(source_module: Path, sidecar_dir: Path) -> bool:
    """Copy the QML preview plugin to where source-mode expects it: <sidecar>/qml/."""
    try:
        target = sidecar_dir / "qml" / _QML_MODULE_REL
        target.mkdir(parents=True, exist_ok=True)
        for item in source_module.iterdir():
            if item.is_file():
                shutil.copy2(item, target / item.name)
        return True
    except OSError:
        return False


def register_sidecar(sidecar_path: str, *, paths: dict[str, Any] | None = None) -> dict[str, Any]:
    """Register an existing Skia sidecar binary (no local build needed).

    Also deploys the bundled Krok.SubtitleSkia QML preview plugin (when found
    beside the source binary), so the in-process subtitle preview works too —
    not just the export sidecar.
    """
    source = Path(sidecar_path).expanduser()
    if not source.is_file():
        raise ValueError(f"Sidecar file not found: {source}")
    expected = bridge.sidecar_name()
    if source.name.lower() != expected.lower():
        raise ValueError(f"Expected {expected}, got {source.name}")
    resolved = resolve_paths(paths)
    target_dir = Path(resolved["sidecarDir"])
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / expected
    try:
        if source.resolve() != target.resolve():
            shutil.copy2(source, target)
    except OSError as error:
        raise RuntimeError(f"Cannot copy sidecar to {target}: {error}") from error
    qml_source = _find_qml_module(source)
    qml_deployed = bool(qml_source and _deploy_qml_module(qml_source, target_dir))
    return {
        "operation": "karaoke_studio", "action": "registerSidecar", "registered": True,
        "sidecar": str(target.resolve()), "source": str(source.resolve()),
        "qmlModule": str(qml_source.resolve()) if qml_source else "",
        "qmlDeployed": qml_deployed,
        "message": ("已加载 sidecar 和预览模块" if qml_deployed else
                    "已加载 sidecar（未找到预览模块，实时预览可能不可用）"),
        "paths": resolved,
    }


def extract_bundle(source_dir: str, output_dir: str, *, from_release: bool = False, tag: str = "",
                   paths: dict[str, Any] | None = None) -> dict[str, Any]:
    """Extract sidecar + QML module, then *move* them into the renderer directory.

    Calls the shipped extract_skia_bundle.py script so there is a single source
    of truth for the layout.  ``source_dir`` is required unless
    ``from_release`` is set — the plugin never scans the machine for an
    installed Karaoke Studio.  ``from_release`` fetches via HTTP Range and needs
    no local installation.

    The script writes a portable bundle (exe + ``_internal/...`` QML tree) into
    a staging directory; that bundle is then moved into its final layout and the
    staging directory is removed, so no duplicate copy is left on disk.
    """
    script = bridge.PLUGIN_ROOT / "scripts" / "extract_skia_bundle.py"
    if not script.is_file():
        raise RuntimeError("extract_skia_bundle.py missing from plugin package")
    source = str(source_dir or "").strip()
    if not from_release and not source:
        raise ValueError("请选择本机 Karaoke Studio 安装目录，或改用「从官方 Release 在线提取」")
    resolved = resolve_paths(paths)
    requested = str(output_dir or "").strip()
    destination = (Path(requested).expanduser() if requested
                   else Path(resolved["sidecarDir"]).expanduser())
    staging = Path(tempfile.mkdtemp(prefix="pymss-ks-bundle-"))
    command = [sys.executable, str(script), "--output", str(staging)]
    if from_release:
        command.append("--from-release")
        if tag:
            command += ["--tag", tag]
    else:
        command += ["--source", source]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=900)
        # Put stderr (warnings/notes) first so the final READY line stays visible.
        output = (completed.stderr or "") + (completed.stdout or "")
        if completed.returncode != 0:
            raise RuntimeError(output.strip() or f"extract failed (exit {completed.returncode})")
        promoted = _promote_bundle(staging, destination)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    note = ""
    if Path(resolved["sidecarDir"]).expanduser() != destination:
        note = ("\n注意：该目录不是当前「渲染器输出目录」，工作台不会自动使用它；"
                "如需立即生效，请把「渲染器输出目录」改成同一个路径。")
    return {
        "operation": "karaoke_studio", "action": "extractBundle", "ok": True,
        "sidecar": promoted["sidecar"], "qmlModule": promoted["qmlModule"],
        "qmlDeployed": True, "moved": True, "outputDir": str(destination),
        "paths": resolved,
        "message": (
            f"EXE:  {promoted['sidecar']}\n"
            f"QML:  {promoted['qmlModule']} ({promoted['files']} files)\n"
            f"READY: 已移动到渲染器输出目录，可直接打开工作台{note}"
        ),
    }


def _move_with_retry(source: Path, target: Path, attempts: int = 4) -> None:
    """Move a file, retrying briefly — AV scanners can hold a freshly written exe."""
    last: OSError | None = None
    for attempt in range(attempts):
        try:
            if target.exists():
                target.unlink()
            shutil.move(str(source), str(target))
            return
        except OSError as error:
            last = error
            time.sleep(0.15 * (attempt + 1))
    assert last is not None
    raise last


def _promote_bundle(staging: Path, destination: Path) -> dict[str, Any]:
    """Move an extracted bundle into its final layout and leave nothing behind.

    Final layout is what ``register_sidecar`` would produce — the exe at the
    root of the renderer directory and the QML module under ``qml/Krok/`` — so
    the launcher finds both without a second manual step.
    """
    exe = Path(staging) / bridge.sidecar_name()
    if not exe.is_file():
        raise RuntimeError(f"提取结果里缺少 {bridge.sidecar_name()}")
    qml_source = _find_qml_module(exe)
    if qml_source is None:
        raise RuntimeError("提取结果里缺少 Krok/SubtitleSkia 预览模块")
    target_exe = Path(destination) / bridge.sidecar_name()
    target_qml = Path(destination) / "qml" / _QML_MODULE_REL
    try:
        target_qml.mkdir(parents=True, exist_ok=True)
        _move_with_retry(exe, target_exe)
        files = 0
        for item in qml_source.iterdir():
            if not item.is_file():
                continue
            _move_with_retry(item, target_qml / item.name)
            files += 1
    except OSError as error:
        raise RuntimeError(
            f"无法移动到 {destination}：{error}。若工作台正在运行，请先关闭再试。"
        ) from error
    return {
        "sidecar": str(target_exe.resolve()),
        "qmlModule": str(target_qml.resolve()),
        "files": files,
    }


def _has_vulkan() -> bool:
    """Best-effort GPU runtime check; the sidecar falls back to CPU raster anyway.

    This is only a hint for the UI and for choosing ``--cpu-only`` at build time.
    A ``True`` here does not promise a *hardware* adapter: the sidecar decides at
    run time and reports the adapter it actually got.
    """
    if sys.platform == "darwin":
        return True  # Metal is available on every supported macOS version
    if os.name == "nt":
        return Path(os.environ.get("SystemRoot", "C:/Windows")).joinpath("System32", "vulkan-1.dll").is_file()
    return bool(shutil.which("vulkaninfo"))


WORKFLOWS = (
    "video_download", "waveform_align", "lyrics_search",
    "lyrics_timing", "subtitle_render", "hires_mix",
)

_LAUNCHED: dict[int, subprocess.Popen] = {}


def process_alive(pid: int) -> bool:
    """Check whether a launched workbench process is still running."""
    if pid <= 0:
        return False
    process = _LAUNCHED.get(pid)
    if process is not None:
        return process.poll() is None
    # Fall back to an OS-level probe (e.g. after a host/operation restart).
    try:
        if os.name == "nt":
            import ctypes

            kernel32 = ctypes.windll.kernel32
            # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION lets
            # GetExitCodeProcess distinguish a live process from a zombie
            # whose handle is still open.
            handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok) and code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except (OSError, PermissionError, AttributeError):
        return False


def workbench_status(pid: int) -> dict[str, Any]:
    running = process_alive(pid)
    return {
        "operation": "karaoke_studio", "action": "workbenchStatus",
        "pid": pid, "running": running,
        "message": "工作台运行中" if running else "工作台已关闭",
    }


RENDER_BACKENDS = ("auto", "gpu", "cpu")
_RENDER_ENV_KEYS = (
    "KROK_SUBTITLE_SKIA_TARGET",
    "KROK_SUBTITLE_SKIA_FALLBACK",
    "KROK_SUBTITLE_SKIA_REQUIRE_HARDWARE",
)


def apply_render_backend(env: dict[str, str], backend: str | None) -> str:
    """Translate the UI choice into the renderer's own selection env vars.

    ``auto`` leaves everything to upstream, whose defaults already are
    "GPU first, fall back to CPU raster".  ``gpu`` pins the GPU with no
    fallback (a failure is then visible instead of silently slow); ``cpu``
    forces Skia Raster.
    """
    choice = (backend or "auto").strip().lower()
    if choice not in RENDER_BACKENDS:
        raise ValueError(f"Unknown render backend: {backend}")
    for key in _RENDER_ENV_KEYS:
        env.pop(key, None)
    if choice == "gpu":
        env["KROK_SUBTITLE_SKIA_TARGET"] = "gpu"
        env["KROK_SUBTITLE_SKIA_FALLBACK"] = "none"
        env["KROK_SUBTITLE_SKIA_REQUIRE_HARDWARE"] = "1"
    elif choice == "cpu":
        env["KROK_SUBTITLE_SKIA_TARGET"] = "raster"
    return choice


def launch_workbench(
    python_path: str,
    *,
    project_path: str | None = None,
    workflow: str | None = None,
    render_backend: str | None = None,
    paths: dict[str, Any] | None = None,
) -> int:
    interpreter = Path(python_path).expanduser()
    if not interpreter.is_file():
        raise ValueError("Qt Python interpreter not found")
    script = bridge.PLUGIN_ROOT / "scripts" / "launch_studio.py"
    if not script.is_file():
        raise RuntimeError("Workbench launcher missing from plugin package")
    resolved = resolve_paths(paths)
    command = [str(interpreter), str(script)]
    if workflow:
        if workflow not in WORKFLOWS:
            raise ValueError(f"Unknown workflow: {workflow}")
        command += ["--workflow", workflow]
    if project_path:
        command.append(str(Path(project_path).expanduser()))
    env = os.environ.copy()
    for variable in bridge.SIDECAR_ENV_VARS:
        env.pop(variable, None)
    apply_render_backend(env, render_backend)
    # Pass custom directories to the child launcher so it can find the built
    # sidecar even when it lives outside the plugin's default locations.
    env["PYMSS_KS_CACHE_DIR"] = resolved["cacheDir"]
    env["PYMSS_KS_SIDECAR_DIR"] = resolved["sidecarDir"]
    sidecar = bridge.sidecar_path(resolved)
    if sidecar:
        env["PYMSS_SUBTITLE_SKIA_RENDERER"] = str(sidecar)
        # Source mode expects the QML preview plugin at <sidecar>/qml/.  If a
        # previously loaded/auto-discovered sidecar lacks it, deploy it now so
        # the in-process preview canvas loads Krok.SubtitleSkia.
        qml_target = Path(resolved["sidecarDir"]) / "qml" / _QML_MODULE_REL
        if not (qml_target / "qmldir").is_file():
            qml_source = _find_qml_module(sidecar)
            if qml_source:
                _deploy_qml_module(qml_source, Path(resolved["sidecarDir"]))
    kwargs: dict[str, Any] = {"env": env}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    process = subprocess.Popen(command, **kwargs)
    pid = int(process.pid)
    _LAUNCHED[pid] = process
    return pid


def _tool(payload: dict[str, Any]) -> dict[str, Any]:
    """PyMSS request handler: ``request`` from the Studio view is this dict."""
    from pymss.plugins.kit import emit as kit_emit

    return run_operation(payload, emit=kit_emit)


def run_operation(payload: dict[str, Any], *, emit: Callable[..., None] | None = None) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip()

    def progress(phase: str, percent: int, message: str) -> None:
        if emit:
            emit("audio_tool_progress", {
                "operation": "karaoke_studio", "phase": phase,
                "completed": percent, "total": 100, "current": message, "message": message,
            })

    paths = resolve_paths(payload)

    if action == "environmentInfo":
        directory = str(payload.get("envDir") or default_environment_dir()).strip()
        return {"operation": "karaoke_studio", "action": action,
                "environment": environment_status(Path(directory), paths=paths)}
    if action == "createEnvironment":
        directory = str(payload.get("envDir") or default_environment_dir()).strip()
        status = create_environment(Path(directory), on_progress=progress, paths=paths)
        return {"operation": "karaoke_studio", "action": action,
                "environment": status, "message": "环境已就绪"}
    if action == "installQtSdk":
        directory = str(payload.get("envDir") or default_environment_dir()).strip()
        env = Path(directory).expanduser()
        qt_root = install_qt_sdk(_interpreter(env), paths=paths, on_progress=progress)
        return {"operation": "karaoke_studio", "action": action,
                "qtRoot": str(qt_root), "message": "Qt SDK 已就绪"}
    if action == "buildSidecar":
        directory = str(payload.get("envDir") or default_environment_dir()).strip()
        return build_sidecar(Path(directory), paths=paths, on_progress=progress)
    if action == "registerSidecar":
        return register_sidecar(str(payload.get("sidecarPath") or "").strip(), paths=paths)
    if action == "extractBundle":
        return extract_bundle(
            str(payload.get("sourceDir") or "").strip(),
            str(payload.get("outputDir") or "").strip(),
            from_release=bool(payload.get("fromRelease", False)),
            tag=str(payload.get("releaseTag") or "").strip(),
            paths=paths,
        )
    if action == "workbenchStatus":
        try:
            pid = int(payload.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        return workbench_status(pid)
    if action == "launchWorkbench" or bool(payload.get("launchWorkbench", False)):
        interpreter = str(payload.get("qtPython") or "").strip()
        if not interpreter:
            raise ValueError("Select the Python interpreter that has PyQt6 installed")
        project = str(payload.get("projectPath") or "").strip()
        workflow = str(payload.get("workflow") or "video_download").strip()
        backend = str(payload.get("renderBackend") or "auto").strip()
        pid = launch_workbench(interpreter, project_path=project or None, workflow=workflow,
                               render_backend=backend, paths=paths)
        return {"operation": "karaoke_studio", "launched": True, "qtPid": pid,
                "renderBackend": (backend or "auto").lower(),
                "outputPaths": [], "message": "已启动完整 Karaoke Studio 工作台"}
    raise ValueError(f"Unknown action: {action or '(empty)'}")


def setup(plugin: Any) -> None:
    """Register the tool operation with PyMSS."""
    from pymss.plugins.kit import register_tool

    register_tool(
        plugin, OPERATION_ID, _tool,
        title="Karaoke Studio", tool="karaoke_studio",
    )
