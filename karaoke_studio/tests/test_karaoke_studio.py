"""Offline checks for the full-source Karaoke Studio plugin adapter."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend import bridge, operations  # noqa: E402

bridge.bootstrap()


def _kit_stub() -> dict[str, types.ModuleType]:
    kit = types.ModuleType("pymss.plugins.kit")
    kit.register_tool = lambda plugin, op, handler, **kw: plugin.operations.append((op, handler))
    kit.emit = lambda *a, **kw: None
    pymss = types.ModuleType("pymss")
    plugins = types.ModuleType("pymss.plugins")
    plugins.kit = kit
    pymss.plugins = plugins
    return {"pymss": pymss, "pymss.plugins": plugins, "pymss.plugins.kit": kit}


def _load_extract_module():
    """Import scripts/extract_skia_bundle.py as a standalone module."""
    import importlib.util

    path = PLUGIN_ROOT / "scripts" / "extract_skia_bundle.py"
    spec = importlib.util.spec_from_file_location("ks_extract_bundle", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PluginTests(unittest.TestCase):
    def test_setup_registers_operation(self):
        plugin = types.SimpleNamespace(operations=[])
        with patch.dict(sys.modules, _kit_stub()):
            operations.setup(plugin)
        self.assertEqual(len(plugin.operations), 1)
        self.assertEqual(plugin.operations[0][0], "pymss.karaoke_studio.tool")

    def test_vendor_complete_source_present(self):
        v = bridge.VENDOR_ROOT
        for rel in ("app.py", "krok_helper/gui_qt.py", "krok_helper/cli.py",
                    "native/subtitle_renderer/CMakeLists.txt",
                    "native/subtitle_renderer/skia.lock.json",
                    "scripts/build_skia_renderer.py", "scripts/skia_build/sources.py",
                    "scripts/ensure_qt_sdk.ps1",
                    "StrangeUtaGame-main/src/strange_uta_game/__init__.py"):
            self.assertTrue((v / rel).is_file(), f"missing vendor file: {rel}")

    def test_sug_has_single_copy(self):
        """StrangeUtaGame must not be duplicated at the vendor root."""
        self.assertFalse((bridge.VENDOR_ROOT / "strange_uta_game").exists(),
                         "vendor/strange_uta_game duplicates StrangeUtaGame-main/src")
        self.assertTrue((bridge.SUG_SRC / "strange_uta_game" / "__init__.py").is_file())
        import strange_uta_game

        resolved = Path(strange_uta_game.__file__).resolve()
        self.assertIn("StrangeUtaGame-main", str(resolved), resolved)

    def test_vendor_is_v5011_protocol34(self):
        v = bridge.VENDOR_ROOT
        config = (v / "krok_helper" / "config.py").read_text(encoding="utf-8")
        self.assertIn('APP_VERSION = "5.0.1.1"', config)
        process = (v / "krok_helper" / "subtitle_render" / "native" / "skia_process.py").read_text(encoding="utf-8")
        self.assertIn("SKIA_PROTOCOL = 34", process)
        self.assertIn("segno==1.6.6", " ".join(operations.RUNTIME_PACKAGES))
        sug_window = (bridge.SUG_SRC / "strange_uta_game" / "frontend" / "main_window.py").read_text(encoding="utf-8")
        self.assertIn("host_dir_provider", sug_window)
        self.assertIn("notify_host_dirs_changed", sug_window)

    def test_platform_helpers(self):
        self.assertIn(bridge.platform_key(), ("windows", "linux", "macos"))
        self.assertIn(bridge.arch_key(), ("x64", "arm64"))
        self.assertIn(bridge.gpu_api_default(), ("vulkan", "metal"))

    def test_default_env_dir_under_home(self):
        default = operations.default_environment_dir()
        self.assertEqual(default, Path.home() / ".pymss" / "karaoke-studio-source")

    def test_environment_info_action(self):
        report = operations.run_operation(
            {"action": "environmentInfo", "envDir": str(operations.default_environment_dir())}
        )
        self.assertEqual(report["action"], "environmentInfo")
        self.assertIn("environment", report)
        self.assertIn("sdk", report["environment"])

    def test_create_environment_installs_runtime_and_build_tools(self):
        with tempfile.TemporaryDirectory(prefix="ks-env-test-") as tmp:
            env = Path(tmp) / "venv"
            calls = []

            def fake_popen(command, **kwargs):
                calls.append(command)
                process = Mock()
                process.stdout = iter(["Collecting PyQt6\n", "Downloading cmake\n"])
                process.wait.return_value = 0
                process.returncode = 0
                return process

            def fake_run(command, **kwargs):
                if "-m" in command and "venv" in command:
                    exe = operations._interpreter(env)
                    exe.parent.mkdir(parents=True, exist_ok=True)
                    exe.write_bytes(b"")
                result = Mock()
                result.returncode = 0
                result.stderr = ""
                result.stdout = json.dumps({"version": "3.11.0", "modules": {m: "1.0" for m in operations._ENV_MODULES}})
                return result

            with patch.object(operations.subprocess, "Popen", side_effect=fake_popen), \
                 patch.object(operations.subprocess, "run", side_effect=fake_run):
                status = operations.create_environment(env)
            self.assertTrue(status["ready"])
            joined = " ".join(" ".join(c) for c in calls)
            self.assertIn("PyQt6==", joined)
            self.assertIn("cmake", joined)
            self.assertIn("ninja", joined)

    def test_build_sidecar_drives_upstream_script(self):
        with tempfile.TemporaryDirectory(prefix="ks-build-test-") as tmp:
            env = Path(tmp) / "venv"
            exe = operations._interpreter(env)
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"")
            commands = []

            def fake_popen(command, **kwargs):
                commands.append(command)
                process = Mock()
                process.stdout = iter(["ninja: build passed\n"])
                process.wait.return_value = 0
                process.returncode = 0
                return process

            with patch.object(operations, "install_qt_sdk", return_value=Path(tmp) / "qt"), \
                 patch.object(operations.subprocess, "Popen", side_effect=fake_popen), \
                 patch.object(bridge, "sidecar_path", return_value=Path(tmp) / bridge.sidecar_name()):
                report = operations.build_sidecar(env)
            self.assertTrue(report["built"])
            self.assertIn("build_skia_renderer.py", commands[0][1])
            joined = " ".join(commands[0])
            self.assertIn("--qt-root", joined)
            self.assertIn("--cache-dir", joined)
            self.assertTrue(any(a in ("vulkan", "metal") for a in commands[0]) or "--cpu-only" in joined)

    def test_launch_workbench_action(self):
        fake_process = Mock(pid=9999)
        with patch.object(operations.subprocess, "Popen", return_value=fake_process) as popen:
            report = operations.run_operation({
                "action": "launchWorkbench", "qtPython": sys.executable,
                "projectPath": "", "workflow": "lyrics_timing",
            })
        self.assertTrue(report["launched"])
        self.assertEqual(report["qtPid"], 9999)
        command = popen.call_args.args[0]
        self.assertIn("launch_studio.py", command[1])
        self.assertIn("--workflow", command)
        self.assertIn("lyrics_timing", command)

    def test_unknown_workflow_rejected(self):
        with self.assertRaises(ValueError):
            operations.launch_workbench(sys.executable, workflow="bogus")

    def test_resolve_paths_custom_and_default(self):
        defaults = operations.resolve_paths()
        self.assertEqual(defaults["cacheDir"], str(operations.default_build_cache_dir()))
        self.assertEqual(defaults["qtSdkRoot"], str(operations.default_qt_sdk_root()))
        custom = operations.resolve_paths({
            "cacheDir": "D:/build/skia-cache", "qtSdkRoot": "D:/build/qt/6.11.0/msvc2022_64",
            "llvmRoot": "D:/tools/llvm", "sidecarDir": "D:/build/out",
        })
        self.assertEqual(Path(custom["cacheDir"]), Path("D:/build/skia-cache"))
        self.assertEqual(Path(custom["sourceDir"]), Path("D:/build/skia-cache/src/skia"))
        self.assertEqual(Path(custom["toolsDir"]), Path("D:/build/skia-cache/tools"))
        self.assertTrue(custom["nativeDir"].startswith(str(Path("D:/build/skia-cache/native"))))
        self.assertEqual(Path(custom["llvmRoot"]), Path("D:/tools/llvm"))
        self.assertEqual(Path(custom["sidecarDir"]), Path("D:/build/out"))

    def test_build_sidecar_uses_custom_dirs(self):
        with tempfile.TemporaryDirectory(prefix="ks-custom-build-") as tmp:
            env = Path(tmp) / "venv"
            exe = operations._interpreter(env)
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"")
            cache = Path(tmp) / "cache"
            sidecar_dir = Path(tmp) / "out"
            paths = {"cacheDir": str(cache), "sidecarDir": str(sidecar_dir),
                     "llvmRoot": str(Path(tmp) / "llvm")}
            commands = []

            def fake_popen(command, **kwargs):
                commands.append(command)
                process = Mock()
                process.stdout = iter(["ninja: build passed\n"])
                process.wait.return_value = 0
                process.returncode = 0
                return process

            with patch.object(operations, "install_qt_sdk", return_value=Path(tmp) / "qt") as sdk, \
                 patch.object(operations.subprocess, "Popen", side_effect=fake_popen), \
                 patch.object(bridge, "sidecar_path", return_value=None):
                report = operations.build_sidecar(env, paths=paths)
            self.assertTrue(report["built"])
            joined = " ".join(commands[0])
            self.assertIn("--cache-dir " + str(cache), joined)
            self.assertIn("--llvm-root", joined)
            self.assertIn(str(Path(tmp) / "llvm"), joined)
            self.assertEqual(sdk.call_args.kwargs.get("paths")["cacheDir"], str(cache))
            self.assertEqual(report["paths"]["sidecarDir"], str(sidecar_dir))

    def test_sidecar_candidates_include_custom_dirs(self):
        with tempfile.TemporaryDirectory(prefix="ks-candidates-") as tmp:
            paths = {"cacheDir": str(Path(tmp) / "cache"), "sidecarDir": str(Path(tmp) / "out")}
            candidates = [str(p) for p in bridge.sidecar_candidates(paths)]
            self.assertTrue(any(str(Path(tmp) / "out") in c for c in candidates))
            self.assertTrue(any(str(Path(tmp) / "cache" / "native") in c for c in candidates))

    def test_no_machine_specific_paths_in_source(self):
        """Nothing may hard-code one developer's install location."""
        for name in ("backend/bridge.py", "scripts/extract_skia_bundle.py",
                     "backend/operations.py", "scripts/launch_studio.py"):
            text = (PLUGIN_ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("00_Ref_pro", text, f"{name} hard-codes a local path")
            self.assertNotIn("05_Musical_pro", text, f"{name} hard-codes a local path")

    def test_no_machine_scanning_anywhere(self):
        """The plugin must never search the machine for an installed copy."""
        for name in ("backend/bridge.py", "scripts/extract_skia_bundle.py"):
            text = (PLUGIN_ROOT / name).read_text(encoding="utf-8")
            for banned in ("winreg", "ProgramFiles", "LOCALAPPDATA",
                           "Lin-K Lyrics", "detect_source", "installed_app_dirs",
                           "/Applications", "PYMSS_KS_APP_DIRS"):
                self.assertNotIn(banned, text, f"{name} still scans for installs: {banned}")

    def test_sidecar_candidates_are_explicit_only(self):
        with tempfile.TemporaryDirectory(prefix="ks-candidates-") as tmp:
            cache = str(Path(tmp) / "cache")
            cleared = {v: "" for v in bridge.SIDECAR_ENV_VARS}
            with patch.dict(os.environ, cleared):
                explicit = [str(p) for p in bridge.sidecar_candidates(
                    {"cacheDir": cache, "sidecarDir": str(Path(tmp) / "out")})]
                defaults = [str(p) for p in bridge.sidecar_candidates({"cacheDir": cache})]
            # Explicit output dir → this plugin's own build artifact. Nothing else.
            self.assertEqual(len(explicit), 2, explicit)
            self.assertIn(str(Path(tmp) / "out"), explicit[0])
            self.assertIn(str(Path(tmp) / "cache" / "native"), explicit[1])
            # No output dir configured: the default lives under the user's home.
            self.assertIn(str(bridge.default_sidecar_dir()), defaults[0])
            # The plugin directory itself is never a sidecar location.
            self.assertFalse(any(str(PLUGIN_ROOT) in c for c in explicit + defaults), explicit + defaults)

    def test_no_binaries_shipped_in_plugin(self):
        """The plugin package must stay source-only: no renderer, no QML binaries."""
        self.assertFalse((PLUGIN_ROOT / "bin").exists(), "bin/ must not be shipped")
        offenders = [
            p for p in PLUGIN_ROOT.rglob("*")
            if p.is_file() and "vendor" not in p.relative_to(PLUGIN_ROOT).parts
            and p.suffix.lower() in {".exe", ".dll", ".so", ".dylib", ".pyd"}
        ]
        self.assertEqual(offenders, [], f"binaries inside the plugin: {offenders}")
        self.assertTrue((PLUGIN_ROOT / ".gitignore").is_file())

    def test_any_sidecar_protocol_is_accepted(self):
        """No version whitelist: the client re-pins to whatever the binary reports."""
        src = (PLUGIN_ROOT / "scripts" / "launch_studio.py").read_text(encoding="utf-8")
        self.assertNotIn("SUPPORTED_SKIA_PROTOCOLS", src)
        self.assertNotIn("protocol not in", src)
        configure = src[src.index("def configure_skia"):]
        self.assertIn("_patch_compatibility(protocol)", configure)

    def test_macos_bundle_layout_is_discovered(self):
        """macOS keeps the module under Contents/Frameworks, not qml/ or _internal/."""
        ex = _load_extract_module()
        with tempfile.TemporaryDirectory(prefix="ks-mac-") as tmp:
            app = Path(tmp) / "Lin-K Lyrics.app"
            mod = app / "Contents" / "Frameworks" / "qml" / "Krok" / "SubtitleSkia"
            mod.mkdir(parents=True)
            (mod / "qmldir").write_text("module Krok.SubtitleSkia\n", encoding="utf-8")
            (mod / "libsubtitle_skia_preview.dylib").write_bytes(b"fake")
            self.assertEqual(ex.preview_library("darwin"), "libsubtitle_skia_preview.dylib")
            self.assertEqual(ex.find_qml_module(app, "darwin"), mod)        # the .app itself
            self.assertEqual(ex.find_qml_module(Path(tmp), "darwin"), mod)  # or its parent

    def test_zip_symlink_entries_are_followed(self):
        """A macOS bundle stores qmldir/qmltypes as symlinks into Contents/Resources."""
        ex = _load_extract_module()
        symlink = (0, 50, 50, 0, 0o120755 << 16)   # stored, symlink mode
        regular = (8, 100, 200, 0, 0o100644 << 16)
        self.assertTrue(ex._is_symlink(symlink))
        self.assertFalse(ex._is_symlink(regular))
        self.assertEqual(ex._entry_mode(regular), 0o100644)
        code = "Lin-K Lyrics.app/Contents/Frameworks/qml/Krok/SubtitleSkia/qmldir"
        data = "Lin-K Lyrics.app/Contents/Resources/qml/Krok/SubtitleSkia/qmldir"
        index = {code: symlink, data: regular}
        target = b"../../../../Resources/qml/Krok/SubtitleSkia/qmldir"
        self.assertEqual(len(target), 50, "target length must match the real entry")
        self.assertEqual(ex._resolve_symlink(index, code, target), data)

    def test_render_backend_selection_maps_to_upstream_env(self):
        """auto leaves upstream defaults; gpu pins it; cpu forces raster."""
        env: dict[str, str] = {"KROK_SUBTITLE_SKIA_TARGET": "stale"}
        self.assertEqual(operations.apply_render_backend(env, "auto"), "auto")
        self.assertNotIn("KROK_SUBTITLE_SKIA_TARGET", env, "auto must clear overrides")

        env = {}
        operations.apply_render_backend(env, "gpu")
        self.assertEqual(env["KROK_SUBTITLE_SKIA_TARGET"], "gpu")
        self.assertEqual(env["KROK_SUBTITLE_SKIA_FALLBACK"], "none")
        self.assertEqual(env["KROK_SUBTITLE_SKIA_REQUIRE_HARDWARE"], "1")

        env = {}
        operations.apply_render_backend(env, "cpu")
        self.assertEqual(env["KROK_SUBTITLE_SKIA_TARGET"], "raster")
        self.assertNotIn("KROK_SUBTITLE_SKIA_FALLBACK", env)

        with self.assertRaises(ValueError):
            operations.apply_render_backend({}, "quantum")

    def test_gpu_report_separates_artifact_key_from_runtime(self):
        """gpuApi is the build/artifact key; gpuRuntime is a machine hint."""
        with tempfile.TemporaryDirectory(prefix="ks-gpu-") as tmp:
            paths = operations.resolve_paths({"envDir": tmp})
            sdk = operations._sdk_report(paths)
        self.assertIn(sdk["gpuApi"], {"vulkan", "metal"})
        self.assertIsInstance(sdk["gpuRuntime"], bool)
        self.assertEqual(sdk["releaseAsset"], f"KaraokeStudio-{sdk['platform']}.zip")
        self.assertEqual(sdk["previewLibrary"], bridge.preview_library())

    def test_bridge_and_extractor_agree_on_platform_names(self):
        """bridge (UI/report) and the standalone extractor must not drift."""
        ex = _load_extract_module()
        self.assertEqual(bridge.PREVIEW_LIBRARIES, ex.PREVIEW_LIBRARIES)
        self.assertEqual(bridge.preview_library(), ex.preview_library())
        self.assertEqual(bridge.release_asset(), ex._platform_asset())
        self.assertEqual(bridge.sidecar_name(), ex.SIDECAR)
        for key in ("windows", "macos", "linux"):
            self.assertEqual(ex._platform_asset(key), f"KaraokeStudio-{key}.zip")

    def test_release_asset_and_qml_files_per_platform(self):
        """Windows/macOS/Linux each get their own asset and QML library name."""
        ex = _load_extract_module()
        cases = [
            ("windows", "KaraokeStudio-windows.zip", "subtitle_skia_preview.dll", True),
            ("macos", "KaraokeStudio-macos.zip", "libsubtitle_skia_preview.dylib", False),
            ("linux", "KaraokeStudio-linux.zip", "libsubtitle_skia_preview.so", False),
        ]
        for key, asset, library, has_icu in cases:
            self.assertEqual(ex._platform_asset(key), asset, key)
            self.assertEqual(ex.preview_library(key), library, key)
            files = ex.qml_files(key)
            self.assertIn("qmldir", files)
            self.assertIn(library, files)
            self.assertEqual("icudtl.dat" in files, has_icu, key)

    def test_extract_bundle_requires_explicit_source(self):
        with self.assertRaises(ValueError):
            operations.extract_bundle("", "")
        with self.assertRaises(ValueError):
            operations.extract_bundle("   ", "")

    def test_extract_bundle_moves_into_renderer_dir_by_default(self):
        """Extraction is moved into the renderer dir: one copy, correct layout."""
        with tempfile.TemporaryDirectory(prefix="ks-extract-") as tmp:
            destination = Path(tmp) / "renderer"
            staging_seen: list[Path] = []

            def fake_run(command, **kwargs):
                staging = Path(command[command.index("--output") + 1])
                staging_seen.append(staging)
                mod = staging / "_internal" / "krok_helper" / "qml" / "Krok" / "SubtitleSkia"
                mod.mkdir(parents=True)
                (mod / "qmldir").write_text("module Krok.SubtitleSkia\n", encoding="utf-8")
                library = "subtitle_skia_preview.dll" if os.name == "nt" else (
                    "libsubtitle_skia_preview.dylib" if sys.platform == "darwin" else "libsubtitle_skia_preview.so")
                (mod / library).write_bytes(b"fake")
                (mod / "icudtl.dat").write_bytes(b"icu")
                (staging / bridge.sidecar_name()).write_bytes(b"MZ")
                return Mock(returncode=0, stdout="READY\n", stderr="")

            with patch.object(operations.subprocess, "run", side_effect=fake_run):
                report = operations.extract_bundle(
                    "", "", from_release=True, tag="v5.0.1.1",
                    paths={"sidecarDir": str(destination)},
                )

            self.assertTrue(report["moved"])
            # Final layout: exe at the root, QML under qml/Krok/SubtitleSkia.
            self.assertTrue((destination / bridge.sidecar_name()).is_file())
            qml = destination / "qml" / "Krok" / "SubtitleSkia"
            self.assertTrue((qml / "qmldir").is_file())
            self.assertTrue((qml / "icudtl.dat").is_file())
            self.assertEqual(Path(report["sidecar"]), (destination / bridge.sidecar_name()).resolve())
            # Moved, not copied: no `_internal` tree and no leftover staging dir.
            self.assertFalse((destination / "_internal").exists())
            for staging in staging_seen:
                self.assertFalse(staging.exists(), f"staging not cleaned: {staging}")

    def test_renderer_dir_follows_environment_dir(self):
        """The renderer lives inside the runtime env, so one setup stays in one place."""
        with tempfile.TemporaryDirectory(prefix="ks-envdir-") as tmp:
            env = Path(tmp) / "my-env"
            resolved = operations.resolve_paths({"envDir": str(env)})
            self.assertEqual(Path(resolved["envDir"]), env)
            self.assertEqual(Path(resolved["sidecarDir"]), env / bridge.SIDECAR_DIRNAME)
            # An explicit renderer directory still wins over the env-derived one.
            other = Path(tmp) / "elsewhere"
            resolved2 = operations.resolve_paths({"envDir": str(env), "sidecarDir": str(other)})
            self.assertEqual(Path(resolved2["sidecarDir"]), other)
            # Sidecar lookup follows the same rule.
            with patch.dict(os.environ, {v: "" for v in bridge.SIDECAR_ENV_VARS}):
                candidates = [str(p) for p in bridge.sidecar_candidates({"envDir": str(env)})]
            self.assertIn(str(env / bridge.SIDECAR_DIRNAME), candidates[0])

    def test_extract_bundle_destination_follows_env_dir(self):
        with tempfile.TemporaryDirectory(prefix="ks-extract-env-") as tmp:
            env = Path(tmp) / "env"

            def fake_run(command, **kwargs):
                staging = Path(command[command.index("--output") + 1])
                mod = staging / "_internal" / "krok_helper" / "qml" / "Krok" / "SubtitleSkia"
                mod.mkdir(parents=True)
                (mod / "qmldir").write_text("module Krok.SubtitleSkia\n", encoding="utf-8")
                library = "subtitle_skia_preview.dll" if os.name == "nt" else (
                    "libsubtitle_skia_preview.dylib" if sys.platform == "darwin" else "libsubtitle_skia_preview.so")
                (mod / library).write_bytes(b"fake")
                (staging / bridge.sidecar_name()).write_bytes(b"MZ")
                return Mock(returncode=0, stdout="", stderr="")

            with patch.object(operations.subprocess, "run", side_effect=fake_run):
                report = operations.extract_bundle("", "", from_release=True,
                                                   paths={"envDir": str(env)})
            target = env / bridge.SIDECAR_DIRNAME
            self.assertEqual(Path(report["outputDir"]), target)
            self.assertTrue((target / bridge.sidecar_name()).is_file())
            self.assertTrue((target / "qml" / "Krok" / "SubtitleSkia" / "qmldir").is_file())

    def test_extract_bundle_destination_resolution(self):
        with tempfile.TemporaryDirectory(prefix="ks-extract-out-") as tmp:
            def fake_run(command, **kwargs):
                staging = Path(command[command.index("--output") + 1])
                mod = staging / "_internal" / "krok_helper" / "qml" / "Krok" / "SubtitleSkia"
                mod.mkdir(parents=True)
                (mod / "qmldir").write_text("module Krok.SubtitleSkia\n", encoding="utf-8")
                library = "subtitle_skia_preview.dll" if os.name == "nt" else (
                    "libsubtitle_skia_preview.dylib" if sys.platform == "darwin" else "libsubtitle_skia_preview.so")
                (mod / library).write_bytes(b"fake")
                (staging / bridge.sidecar_name()).write_bytes(b"MZ")
                return Mock(returncode=0, stdout="", stderr="")

            default_dir = Path(tmp) / "default"
            with patch.object(operations.subprocess, "run", side_effect=fake_run):
                # Empty outputDir → the renderer output directory.
                first = operations.extract_bundle(str(Path(tmp)), "", paths={"sidecarDir": str(default_dir)})
                # Explicit outputDir wins over the renderer output directory.
                chosen = Path(tmp) / "portable"
                second = operations.extract_bundle(
                    str(Path(tmp)), str(chosen), paths={"sidecarDir": str(Path(tmp) / "other")},
                )
            self.assertEqual(Path(first["outputDir"]), default_dir)
            self.assertTrue((default_dir / bridge.sidecar_name()).is_file())
            self.assertEqual(Path(second["outputDir"]), chosen)
            self.assertTrue((chosen / bridge.sidecar_name()).is_file())

    def test_user_chosen_dir_receives_renderer_and_qml(self):
        """A directory the user picks wins over the default, for both artifacts."""
        with tempfile.TemporaryDirectory(prefix="ks-userdir-") as tmp:
            src = Path(tmp) / "app"
            mod = src / "_internal" / "krok_helper" / "qml" / "Krok" / "SubtitleSkia"
            mod.mkdir(parents=True)
            (mod / "qmldir").write_text("module Krok.SubtitleSkia\n", encoding="utf-8")
            library = "subtitle_skia_preview.dll" if os.name == "nt" else (
                "libsubtitle_skia_preview.dylib" if sys.platform == "darwin" else "libsubtitle_skia_preview.so")
            (mod / library).write_bytes(b"fake")
            exe = src / bridge.sidecar_name()
            exe.write_bytes(b"MZ")

            chosen = Path(tmp) / "my-renderer"
            resolved = operations.resolve_paths({"sidecarDir": str(chosen)})
            self.assertEqual(Path(resolved["sidecarDir"]), chosen)

            report = operations.register_sidecar(str(exe), paths={"sidecarDir": str(chosen)})
            self.assertTrue((chosen / bridge.sidecar_name()).is_file())
            self.assertTrue((chosen / "qml" / "Krok" / "SubtitleSkia" / "qmldir").is_file())
            self.assertTrue((chosen / "qml" / "Krok" / "SubtitleSkia" / library).is_file())
            self.assertTrue(report["qmlDeployed"])
            self.assertNotIn(str(bridge.default_sidecar_dir()), report["sidecar"])
            # The chosen dir is also what the launcher is told to use.
            with patch.object(operations.subprocess, "Popen", return_value=Mock(pid=4242)) as popen:
                operations.launch_workbench(sys.executable, paths={"sidecarDir": str(chosen)})
            self.assertEqual(Path(popen.call_args.kwargs["env"]["PYMSS_KS_SIDECAR_DIR"]), chosen)

    def test_register_sidecar_deploys_qml_module(self):
        with tempfile.TemporaryDirectory(prefix="ks-qml-") as tmp:
            src_dir = Path(tmp) / "app"
            out_dir = Path(tmp) / "out"
            mod = src_dir / "_internal" / "krok_helper" / "qml" / "Krok" / "SubtitleSkia"
            mod.mkdir(parents=True)
            (mod / "qmldir").write_text("module Krok.SubtitleSkia\n", encoding="utf-8")
            library = "subtitle_skia_preview.dll" if os.name == "nt" else (
                "libsubtitle_skia_preview.dylib" if sys.platform == "darwin" else "libsubtitle_skia_preview.so")
            (mod / library).write_bytes(b"fake")
            exe = src_dir / bridge.sidecar_name()
            exe.write_bytes(b"MZ")
            report = operations.register_sidecar(str(exe), paths={"sidecarDir": str(out_dir)})
            self.assertTrue(report["qmlDeployed"])
            target = out_dir / "qml" / "Krok" / "SubtitleSkia"
            self.assertTrue((target / "qmldir").is_file())
            self.assertTrue((target / library).is_file())

    def test_extract_bundle_script_present(self):
        script = PLUGIN_ROOT / "scripts" / "extract_skia_bundle.py"
        self.assertTrue(script.is_file())
        src = script.read_text(encoding="utf-8")
        self.assertIn("--source", src)
        self.assertIn("--output", src)
        self.assertIn("Krok", src)
        self.assertIn("SubtitleSkia", src)
        self.assertIn("--from-release", src)
        self.assertIn("Range", src)
        self.assertIn("--tag", src)
        self.assertIn("releases/latest", src)
        # No hard-coded version fallback: resolving a version failure must raise.
        self.assertNotIn("RELEASE_TAG_FALLBACK", src)
        self.assertIn("无法获取最新版本", src)

    def test_launcher_patches_qml_import_dir_unconditionally(self):
        src = (PLUGIN_ROOT / "scripts" / "launch_studio.py").read_text(encoding="utf-8")
        self.assertIn("def _patch_qml_import_dir", src)
        self.assertIn("_internal", src)
        # Must be called for every matched sidecar, not only protocol mismatch.
        idx_patch = src.index("_patch_qml_import_dir()", src.index("def configure_skia"))
        idx_mismatch = src.index("protocol !=", src.index("def configure_skia"))
        self.assertLess(idx_patch, idx_mismatch)

    def test_workbench_status_tracks_process(self):
        # A dead/nonexistent pid must report not running.
        self.assertFalse(operations.process_alive(-1))
        dead = operations.workbench_status(99999999)
        self.assertFalse(dead["running"])
        self.assertEqual(dead["message"], "工作台已关闭")
        # A live process (this one) must report running via the OS fallback.
        self.assertTrue(operations.process_alive(os.getpid()))
        self.assertTrue(operations.workbench_status(os.getpid())["running"])

    def test_register_existing_sidecar(self):
        with tempfile.TemporaryDirectory(prefix="ks-register-") as tmp:
            src_dir = Path(tmp) / "installed"
            out_dir = Path(tmp) / "out"
            src_dir.mkdir()
            exe = src_dir / bridge.sidecar_name()
            exe.write_bytes(b"MZ fake sidecar")
            report = operations.register_sidecar(str(exe), paths={"sidecarDir": str(out_dir)})
            self.assertTrue(report["registered"])
            self.assertTrue((out_dir / bridge.sidecar_name()).is_file())
            self.assertEqual(Path(report["source"]), exe.resolve())
            with self.assertRaises(ValueError):
                operations.register_sidecar(str(src_dir / "wrong.exe"), paths={"sidecarDir": str(out_dir)})

    def test_launch_workbench_passes_custom_dirs_to_child(self):
        fake_process = Mock(pid=7777)
        paths = {"cacheDir": "D:/custom/cache", "sidecarDir": "D:/custom/out"}
        with patch.object(operations.subprocess, "Popen", return_value=fake_process) as popen, \
             patch.object(bridge, "sidecar_path", return_value=Path("D:/custom/out") / bridge.sidecar_name()):
            operations.launch_workbench(sys.executable, paths=paths)
        child_env = popen.call_args.kwargs["env"]
        self.assertEqual(Path(child_env["PYMSS_KS_CACHE_DIR"]), Path("D:/custom/cache"))
        self.assertEqual(Path(child_env["PYMSS_KS_SIDECAR_DIR"]), Path("D:/custom/out"))


if __name__ == "__main__":
    unittest.main()
