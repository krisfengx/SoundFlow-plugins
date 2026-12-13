"""Paths and lightweight helpers for the vendored full Karaoke Studio source.

Everything under ``vendor/`` is a verbatim copy of the upstream karaoke-studio
and StrangeUtaGame repositories.  This module never edits vendor code: it only
prepares ``sys.path``, supplies a Qt-free ``QColor`` fallback for the Worker
process, and resolves platform/toolchain paths used by the source-build and
workbench launchers.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import sys
import types
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
VENDOR_ROOT = PLUGIN_ROOT / "vendor"
KARAOKE_ROOT = VENDOR_ROOT
SUG_ROOT = VENDOR_ROOT / "StrangeUtaGame-main"
# The single StrangeUtaGame source tree; ``strange_uta_game`` imports resolve here.
SUG_SRC = SUG_ROOT / "src"
SCRIPTS_ROOT = VENDOR_ROOT / "scripts"
NATIVE_ROOT = VENDOR_ROOT / "native" / "subtitle_renderer"

# Default runtime environment (venv) and the subdirectory holding the renderer.
DEFAULT_ENV_DIR = Path.home() / ".pymss" / "karaoke-studio-source"
SIDECAR_DIRNAME = "skia-renderer"

_BOOTSTRAPPED = False

_COLOR_NAMES = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000",
    "green": "#008000", "blue": "#0000ff", "yellow": "#ffff00",
    "cyan": "#00ffff", "magenta": "#ff00ff", "transparent": "#000000",
}


class _FallbackQColor:
    """Minimal QColor used only when PyQt6 is absent in the Worker."""

    def __init__(self, value: object = None) -> None:
        self._hex = ""
        if isinstance(value, _FallbackQColor):
            self._hex = value._hex
            return
        text = str(value or "").strip().lstrip("#")
        if len(text) == 6:
            try:
                int(text, 16)
                self._hex = "#" + text.lower()
            except ValueError:
                pass
        elif len(text) == 3:
            try:
                int(text, 16)
                self._hex = "#" + "".join(char * 2 for char in text.lower())
            except ValueError:
                pass
        else:
            self._hex = _COLOR_NAMES.get(text.lower(), "")

    def isValid(self) -> bool:
        return bool(self._hex)

    def name(self) -> str:
        return self._hex or "#000000"

    def getRgb(self) -> tuple[int, int, int, int]:
        value = self.name()[1:]
        return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), 255


def _install_qt_fallback() -> None:
    """Provide QColor when PyQt6 is absent; never replace a real PyQt6."""
    try:
        if importlib.util.find_spec("PyQt6") is not None:
            return
    except (ImportError, ValueError):
        return
    qt = types.ModuleType("PyQt6")
    qt.__path__ = []
    gui = types.ModuleType("PyQt6.QtGui")
    gui.QColor = _FallbackQColor
    qt.QtGui = gui
    sys.modules.setdefault("PyQt6", qt)
    sys.modules.setdefault("PyQt6.QtGui", gui)


def _install_application_shim() -> None:
    """Avoid eager SUG AI-timing imports when Worker only needs path helpers."""
    name = "strange_uta_game.backend.application"
    if name in sys.modules:
        return
    package_dir = SUG_SRC / "strange_uta_game" / "backend" / "application"
    if not package_dir.is_dir():
        return
    package = types.ModuleType(name)
    package.__path__ = [str(package_dir)]
    package.__package__ = name
    sys.modules[name] = package


def bootstrap() -> None:
    """Prepare sys.path and optional fallbacks. Idempotent."""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return
    # ``strange_uta_game`` lives only in StrangeUtaGame-main/src — there is no
    # second copy at the vendor root, so this entry is what makes the import work.
    for path in (str(VENDOR_ROOT), str(SUG_SRC)):
        if path not in sys.path:
            sys.path.insert(0, path)
    _install_qt_fallback()
    _install_application_shim()
    _BOOTSTRAPPED = True


def has_qt() -> bool:
    try:
        return importlib.util.find_spec("PyQt6") is not None
    except (ImportError, ValueError):
        return False


SIDECAR_ENV_VARS = (
    "KROK_SUBTITLE_SKIA_RENDERER",
    "PYMSS_SUBTITLE_SKIA_RENDERER",
    "KROK_SKIA_RENDERER",
)


def sidecar_name() -> str:
    return "krok_skia_subtitle_renderer.exe" if os.name == "nt" else "krok_skia_subtitle_renderer"


def native_key() -> str:
    """Build-output key for this host; matches ``operations.native_key()``."""
    return f"{platform_key()}-{arch_key()}-{gpu_api_default()}"


def default_sidecar_dir(env_dir: object = None) -> Path:
    """Renderer home, kept *inside* the runtime environment.

    The Skia sidecar and its QML module belong to one specific environment, so
    they live beside it rather than in a global location: switching env switches
    renderer with it, and deleting an env removes its binaries too.  Nothing
    binary ever lands in the plugin package.
    """
    text = str(env_dir or "").strip()
    base = Path(text).expanduser() if text else DEFAULT_ENV_DIR
    return base / SIDECAR_DIRNAME


def sidecar_candidates(paths: dict[str, object] | None = None) -> list[Path]:
    """Explicit sidecar locations only — the plugin never scans the machine.

    Order: renderer env vars set by the host/launcher, the user-chosen renderer
    output directory, the default output dir under the user's home, then the
    exact path this plugin's own source build writes to.  Installed Karaoke
    Studio copies are deliberately *not* searched: the user points at a binary
    or a bundle in the UI, or fetches one from the official GitHub release.
    """
    name = sidecar_name()
    out: list[Path] = []
    for variable in SIDECAR_ENV_VARS:
        value = os.environ.get(variable, "").strip()
        if value:
            out.append(Path(value).expanduser())
    paths = paths or {}
    custom_dir = str(paths.get("sidecarDir") or "").strip()
    out.append((Path(custom_dir).expanduser() if custom_dir
                else default_sidecar_dir(paths.get("envDir"))) / name)
    cache_root = str(paths.get("cacheDir") or "").strip()
    cache = (Path(cache_root).expanduser() if cache_root
             else Path.home() / ".cache" / "krok-helper" / "skia-deps")
    out.append(cache / "native" / native_key() / name)
    return out


def sidecar_path(paths: dict[str, object] | None = None) -> Path | None:
    for candidate in sidecar_candidates(paths):
        if candidate.is_file():
            return candidate.resolve()
    return None


def platform_key() -> str:
    """Upstream build_skia_renderer.py --platform value for this host."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


# Keep in sync with scripts/extract_skia_bundle.py (a test asserts they agree).
PREVIEW_LIBRARIES = {
    "windows": "subtitle_skia_preview.dll",
    "macos": "libsubtitle_skia_preview.dylib",
    "linux": "libsubtitle_skia_preview.so",
}


def preview_library() -> str:
    """QML plugin library file name on this host."""
    return PREVIEW_LIBRARIES[platform_key()]


def release_asset() -> str:
    """Official release archive for this host (used by the Release extractor)."""
    return f"KaraokeStudio-{platform_key()}.zip"


def arch_key() -> str:
    machine = platform.machine().lower()
    return "arm64" if machine in {"arm64", "aarch64"} else "x64"


def gpu_api_default() -> str:
    return "metal" if sys.platform == "darwin" else "vulkan"


def runtime_report() -> dict[str, object]:
    sidecar = sidecar_path()
    return {
        "platform": platform_key(),
        "arch": arch_key(),
        "gpuApi": gpu_api_default(),
        "qt": has_qt(),
        "sidecar": str(sidecar) if sidecar else "",
    }
