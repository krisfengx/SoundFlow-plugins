"""Extract the Skia sidecar + QML preview plugin from an installed Karaoke Studio.

Produces a self-contained, movable bundle that the karaoke_studio plugin can
load directly via its "load existing renderer" action::

    <output>/krok_skia_subtitle_renderer.exe
    <output>/_internal/krok_helper/qml/Krok/SubtitleSkia/{qmldir,dll,icudtl.dat,...}

Both the sidecar and the QML module are required: the exe renders/measures
subtitles, the QML plugin draws the in-process preview canvas.

Usage::

    python extract_skia_bundle.py --source "<KaraokeStudio install dir>" --output "<bundle dir>"

When --source is omitted the tool fails: it never scans the machine for an
installed copy.  Use --from-release to fetch from the official GitHub release
instead of a local install.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

QML_REL = Path("_internal") / "krok_helper" / "qml" / "Krok" / "SubtitleSkia"
LEGACY_QML_REL = Path("qml") / "Krok" / "SubtitleSkia"
# The QML plugin is a loadable MODULE library, so its file name is per-platform.
PREVIEW_LIBRARIES = {
    "windows": "subtitle_skia_preview.dll",
    "macos": "libsubtitle_skia_preview.dylib",
    "linux": "libsubtitle_skia_preview.so",
}


_PLATFORM_ALIASES = {
    "win32": "windows", "nt": "windows", "windows": "windows",
    "darwin": "macos", "macos": "macos",
    "linux": "linux", "linux2": "linux",
}


def platform_key(platform: str | None = None) -> str:
    """Host key used for asset and module-library names (overridable for tests)."""
    if platform:
        return _PLATFORM_ALIASES.get(platform.lower(), platform.lower())
    if os.name == "nt":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def preview_library(platform: str | None = None) -> str:
    return PREVIEW_LIBRARIES[platform_key(platform)]


def qml_files(platform: str | None = None) -> tuple[str, ...]:
    """Files the Krok.SubtitleSkia module must ship on this platform.

    ``icudtl.dat`` is Windows-only: the upstream CMake only copies it there, so
    requiring it elsewhere would fail every non-Windows extraction.
    """
    key = platform_key(platform)
    files = ["qmldir", "subtitle_skia_preview.qmltypes", PREVIEW_LIBRARIES[key]]
    if key == "windows":
        files.append("icudtl.dat")
    return tuple(files)


def optional_qml_files(platform: str | None = None) -> tuple[str, ...]:
    """Module data carried along only when the module directory itself has it.

    ``icudtl.dat`` is required on Windows. On macOS the bundle contains a
    *different* icudtl.dat (QtWebEngine's), so a bare filename match would copy
    the wrong file — callers must scope the search to ``Krok/SubtitleSkia``.
    """
    return () if platform_key(platform) == "windows" else ("icudtl.dat",)


def sidecar_name(platform: str | None = None) -> str:
    """Sidecar file name for a platform (only Windows carries an extension)."""
    if platform_key(platform) == "windows":
        return "krok_skia_subtitle_renderer.exe"
    return "krok_skia_subtitle_renderer"


SIDECAR = sidecar_name()


def find_qml_module(source: Path, platform: str | None = None) -> Path | None:
    """Locate the QML preview module inside the directory the user pointed at."""
    library = preview_library(platform)
    candidates = [
        source / QML_REL,          # Windows packaged layout
        source / LEGACY_QML_REL,   # source build / Linux layout
        # macOS app bundle: the loadable module lives under Contents/Frameworks
        source / "Contents" / "Frameworks" / "qml" / "Krok" / "SubtitleSkia",
    ]
    for candidate in candidates:
        if (candidate / "qmldir").is_file() and (candidate / library).is_file():
            return candidate
    # Search one level down in case the install dir is the parent.
    for child in source.iterdir() if source.is_dir() else ():
        if not child.is_dir():
            continue
        for rel in (QML_REL, LEGACY_QML_REL,
                    Path("Contents") / "Frameworks" / "qml" / "Krok" / "SubtitleSkia"):
            candidate = child / rel
            if (candidate / "qmldir").is_file() and (candidate / library).is_file():
                return candidate
    return None


def extract(source: Path, output: Path) -> int:
    exe = source / SIDECAR
    if not exe.is_file():
        print(f"ERROR: sidecar not found at {exe}", file=sys.stderr)
        return 2
    qml = find_qml_module(source)
    if qml is None:
        print(f"ERROR: QML preview module (Krok/SubtitleSkia) not found under {source}", file=sys.stderr)
        return 3

    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(exe, output / SIDECAR)
    target_qml = output / QML_REL
    target_qml.mkdir(parents=True, exist_ok=True)
    copied = 0
    for item in qml.iterdir():
        if item.is_file():
            shutil.copy2(item, target_qml / item.name)
            copied += 1
    print(f"EXE:  {output / name}")
    print(f"QML:  {target_qml} ({copied} files)")
    total = sum(p.stat().st_size for p in output.rglob("*") if p.is_file())
    print(f"BUNDLE_SIZE: {total / 1024**2:.1f} MB")
    print(f"READY: 在插件页「加载现有渲染器」选择 {output / name}")
    return 0


RELEASE_API = "https://api.github.com/repos/karaoke-studio/karaoke-studio/releases/latest"
# No hard-coded version fallback: if we cannot resolve a version we fail loudly.


def _platform_asset(platform: str | None = None) -> str:
    return f"KaraokeStudio-{platform_key(platform)}.zip"


def _http(url: str, *, start: int | None = None, end: int | None = None, timeout: int = 90) -> bytes:
    import urllib.request

    headers = {"User-Agent": "pymss-karaoke-studio/1.0"}
    if start is not None:
        end = end if end is not None else start
        headers["Range"] = f"bytes={start}-{end}"
    last: Exception | None = None
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except Exception as error:  # network is flaky; retry
            last = error
    raise RuntimeError(f"download failed: {last}")


def _zip_index(tail: bytes, file_size: int, tail_start: int):
    """Parse the ZIP central directory into {name: (method, comp, uncomp, local_off, attrs)}."""
    import struct

    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise RuntimeError("ZIP end-of-central-directory not found")
    cd_size, cd_off = struct.unpack_from("<II", tail, eocd + 12)
    cd_start = cd_off - tail_start
    cd = tail[cd_start:cd_start + cd_size]
    entries: dict[str, tuple[int, int, int, int, int]] = {}
    i = 0
    while i < len(cd) - 4:
        if cd[i:i + 4] != b"PK\x01\x02":
            i += 1
            continue
        method = struct.unpack_from("<H", cd, i + 10)[0]
        comp, uncomp = struct.unpack_from("<II", cd, i + 20)
        name_len, extra_len, comment_len = struct.unpack_from("<HHH", cd, i + 28)
        # External attributes carry the Unix mode in the high 16 bits; a macOS
        # bundle stores module data as symlinks and relies on them.
        attrs = struct.unpack_from("<I", cd, i + 38)[0]
        local_off = struct.unpack_from("<I", cd, i + 42)[0]
        name = cd[i + 46:i + 46 + name_len].decode("utf-8", "replace")
        entries[name] = (method, comp, uncomp, local_off, attrs)
        i += 46 + name_len + extra_len + comment_len
    return entries


def _entry_mode(entry: tuple[int, ...]) -> int:
    return (entry[4] >> 16) & 0xFFFF


def _is_symlink(entry: tuple[int, ...]) -> bool:
    import stat

    return stat.S_ISLNK(_entry_mode(entry))


def _extract_entry(url: str, entry: tuple[int, ...]) -> bytes:
    import struct
    import zlib

    method, comp, _uncomp, local_off = entry[0], entry[1], entry[2], entry[3]
    head = _http(url, start=local_off, end=local_off + 200)
    if head[:4] != b"PK\x03\x04":
        raise RuntimeError("ZIP local header not found")
    name_len, extra_len = struct.unpack_from("<HH", head, 26)
    data_off = local_off + 30 + name_len + extra_len
    if comp <= 0:
        return b""
    payload = _http(url, start=data_off, end=data_off + comp - 1, timeout=180)
    if method == 0:  # stored — symlink targets and already-compressed payloads
        return payload
    if method == 8:  # deflate
        return zlib.decompress(payload, -15)
    raise RuntimeError(f"unsupported ZIP compression method: {method}")


def _resolve_symlink(index: dict[str, tuple], key: str, payload: bytes) -> str:
    """Follow one symlink entry to the real file it points at."""
    import posixpath

    target = payload.decode("utf-8", "replace").strip()
    if not target:
        raise RuntimeError(f"empty symlink target: {key}")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(key), target))
    if resolved in index:
        return resolved
    name = posixpath.basename(resolved)
    for candidate in index:
        if candidate == name or candidate.endswith("/" + name):
            return candidate
    raise RuntimeError(f"symlink target missing from release: {key} -> {target}")


def _read_member(url: str, index: dict[str, tuple], key: str) -> tuple[bytes, int]:
    """Read an entry, following a symlink when the bundle stores one."""
    entry = index[key]
    data = _extract_entry(url, entry)
    if _is_symlink(entry):
        key = _resolve_symlink(index, key, data)
        entry = index[key]
        data = _extract_entry(url, entry)
    return data, _entry_mode(entry)


def extract_from_release(output: Path, tag: str | None = None, asset: str | None = None,
                         platform: str | None = None) -> int:
    """Fetch the sidecar + QML plugin straight from the official GitHub release.

    Downloads only the compressed slices of the needed files via HTTP Range
    (≈15 MB total) instead of the full 600 MB package. No install, no build.
    """
    target = platform_key(platform)
    asset = asset or _platform_asset(target)
    sidecar_file = sidecar_name(target)
    tag = str(tag).strip() if tag else ""
    source = "specified"
    if not tag:
        # No version supplied: resolve the latest release via the GitHub API.
        # Failure to resolve is an error — never silently pin an old version.
        source = "latest"
        try:
            import json

            meta = json.loads(_http(RELEASE_API, timeout=30))
            tag = str(meta.get("tag_name") or "").strip()
            if not tag:
                raise RuntimeError("latest release has no tag_name")
        except Exception as error:
            raise RuntimeError(
                f"无法获取最新版本（GitHub API 失败）：{error}。请检查网络，或在版本号输入框指定确切版本。"
            ) from error
    download_url = (
        f"https://github.com/karaoke-studio/karaoke-studio/releases/download/{tag}/{asset}"
    )
    print(f"RELEASE: {tag} / {asset} ({source})", flush=True)

    # HEAD the total size, then read the last 1 MiB for the central directory.
    import urllib.request

    request = urllib.request.Request(download_url, method="HEAD", headers={"User-Agent": "pymss-karaoke-studio/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        file_size = int(response.headers["Content-Length"])
    tail_len = min(1 << 20, file_size)
    tail_start = file_size - tail_len
    tail = _http(download_url, start=tail_start, end=file_size - 1)
    index = _zip_index(tail, file_size, tail_start)

    # Locate the sidecar and the QML module by suffix (paths differ per release).
    sidecar_key = next((k for k in index if k.endswith("/" + sidecar_file) or k == sidecar_file), None)
    if sidecar_key is None:
        raise RuntimeError(f"{sidecar_file} not found in {asset}")
    qml_names: dict[str, str | None] = {wanted: None for wanted in qml_files(target)}
    for entry_key in index:
        for wanted in qml_names:
            if entry_key.endswith("/" + wanted) or entry_key == wanted:
                # Prefer the one under .../Krok/SubtitleSkia
                if "Krok/SubtitleSkia" in entry_key or qml_names[wanted] is None:
                    qml_names[wanted] = entry_key
    missing = [name for name, found in qml_names.items() if found is None]
    if missing:
        raise RuntimeError(f"QML module files not found in release: {missing}")
    # Carry optional data files along, but only from the module's own directory:
    # a bare filename match would pick up QtWebEngine's icudtl.dat on macOS.
    for optional in optional_qml_files(target):
        if optional in qml_names:
            continue
        found = next((k for k in index
                      if (k.endswith("/" + optional) or k == optional)
                      and "Krok/SubtitleSkia" in k), None)
        if found is not None:
            qml_names[optional] = found

    output.mkdir(parents=True, exist_ok=True)
    sidecar_bytes, _sidecar_mode = _read_member(download_url, index, sidecar_key)
    sidecar_target = output / sidecar_file
    sidecar_target.write_bytes(sidecar_bytes)
    if target != "windows":
        # A zip round-trip drops the mode; macOS/Linux need the sidecar executable.
        sidecar_target.chmod(0o755)
    target_qml = output / QML_REL
    target_qml.mkdir(parents=True, exist_ok=True)
    for name, entry_key in qml_names.items():
        assert entry_key is not None
        data, mode = _read_member(download_url, index, entry_key)
        member = target_qml / name
        member.write_bytes(data)
        if target != "windows" and mode & 0o111:
            member.chmod(0o755)
        print(f"  + {name}", flush=True)
    total = sum(p.stat().st_size for p in output.rglob("*") if p.is_file())
    print(f"EXE:  {output / sidecar_file}")
    print(f"QML:  {target_qml} ({len(qml_names)} files)")
    print(f"BUNDLE_SIZE: {total / 1024**2:.1f} MB")
    print(f"READY: 在插件页「加载现有渲染器」选择 {output / sidecar_file}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Karaoke Studio install dir (required unless --from-release)")
    parser.add_argument("--output", default=str(Path.cwd() / "ks-skia-bundle"), help="output bundle dir")
    parser.add_argument("--from-release", action="store_true",
                        help="fetch from official GitHub release via HTTP Range (no local install needed)")
    parser.add_argument("--tag", help="release tag for --from-release (default: latest)")
    args = parser.parse_args()
    output = Path(args.output).expanduser().resolve()
    if args.from_release:
        try:
            return extract_from_release(output, tag=args.tag)
        except Exception as error:
            print(f"ERROR: release extraction failed: {error}", file=sys.stderr)
            return 4
    if not args.source:
        print("ERROR: --source <install dir> is required (this tool never scans the machine); "
              "or use --from-release", file=sys.stderr)
        return 1
    source = Path(args.source).expanduser()
    if not source.is_dir():
        print(f"ERROR: source directory not found: {source}", file=sys.stderr)
        return 1
    print(f"SOURCE: {source}")
    return extract(source.resolve(), output)


if __name__ == "__main__":
    raise SystemExit(main())
