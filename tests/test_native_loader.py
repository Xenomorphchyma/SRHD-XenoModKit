from __future__ import annotations

import struct
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from srhd_modkit.audit import audit_mod
from srhd_modkit.native_settings import settings_log, settings_schema, default_resource, literal_bindings
from srhd_modkit.blockpar import parse_blockpar
from srhd_modkit.native_loader import (
    initialize_native_mod,
    inspect_native_dll,
    validate_native_mod,
)
from srhd_modkit.runtime_lint import lint_imported_functions, lint_rson_runtime
from srhd_modkit.scripts import RSON_FILE_ID, RSON_FILE_VERSION, RsonProject
from srhd_modkit.project import load_project
from srhd_modkit.project_ops import initialize_project
from srhd_modkit.schemas import validate_schema_document


def _plugin_dll(
    *,
    machine: int = 0x014C,
    magic: int = 0x10B,
    extra_export: str | None = None,
) -> bytes:
    pe_offset = 0x80
    optional_size = 0xE0 if magic == 0x10B else 0xF0
    optional = pe_offset + 24
    section = optional + optional_size
    data = bytearray(0x800)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, pe_offset)
    data[pe_offset : pe_offset + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", data, pe_offset + 4, machine, 1, 0, 0, 0, optional_size, 0x2102)
    struct.pack_into("<H", data, optional, magic)
    directory = optional + (96 if magic == 0x10B else 112)
    struct.pack_into("<II", data, directory, 0x1000, 0x120)
    data[section : section + 8] = b".edata\0\0"
    struct.pack_into("<IIII", data, section + 8, 0x300, 0x1000, 0x300, 0x200)
    export = 0x200
    exports = ["XenoPlugin_Query", "XenoPlugin_Initialize"]
    if extra_export:
        exports.append(extra_export)
    struct.pack_into(
        "<IIHHIIIIIII",
        data,
        export,
        0,
        0,
        0,
        0,
        0x1100,
        1,
        len(exports),
        len(exports),
        0x1040,
        0x1050,
        0x1060,
    )
    struct.pack_into(
        "<" + "I" * len(exports),
        data,
        0x240,
        *(0x1200 + index * 0x10 for index in range(len(exports))),
    )
    cursor = 0x280
    name_rvas: list[int] = []
    for export_name in exports:
        encoded = export_name.encode("ascii") + b"\0"
        name_rvas.append(0x1000 + (cursor - 0x200))
        data[cursor : cursor + len(encoded)] = encoded
        cursor += len(encoded)
    struct.pack_into("<" + "I" * len(exports), data, 0x250, *name_rvas)
    struct.pack_into("<" + "H" * len(exports), data, 0x260, *range(len(exports)))
    data[0x300 : 0x300 + len(b"Fixture.dll\0")] = b"Fixture.dll\0"
    return bytes(data)


def _mod(root: Path) -> None:
    root.mkdir(parents=True)
    (root / "ModuleInfo.txt").write_text(
        "Name=NativeFixture\nSection=OtherMods\nPriority=4\nLanguages=Rus\n",
        encoding="cp1251",
    )


class NativeLoaderTests(unittest.TestCase):
    def test_imported_function_closes_rson_main_signature_and_pe_export(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "NativeFixture"
            _mod(root)
            native = root / "Native"
            native.mkdir()
            dll = native / "Fixture.XenoPlugin.dll"
            dll.write_bytes(_plugin_dll(extra_export="Fixture_GetValue"))
            project = RsonProject(
                {
                    "FileID": RSON_FILE_ID,
                    "FileVersion": RSON_FILE_VERSION,
                    "ScriptName": "Mod_NativeFixture",
                    "Visual.Objects": [
                        {
                            "Operations": [
                                {
                                    "Type": "Top",
                                    "Name": "Turn",
                                    "#": 1,
                                    "Code.Type": "Turn",
                                    "Code": [
                                        "unknown getter = ImportedFunction('FixtureLibrary', 'Fixture_GetValue');",
                                        "int value = getter(7);",
                                    ],
                                }
                            ]
                        }
                    ],
                    "Visual.Links": [],
                },
                root / "SOURCE" / "Mod_NativeFixture.rson",
            )
            main = parse_blockpar(
                "Data ^{\n"
                " ScriptLibs ^{\n"
                "  FixtureLibrary ^{\n"
                "   Path=Mods\\OtherMods\\NativeFixture\\Native\\Fixture.XenoPlugin.dll\n"
                "   Fixture_GetValue=int,Fixture_GetValue,int\n"
                "  }\n"
                "  Mod_NativeFixture=FixtureLibrary\n"
                " }\n"
                "}\n"
            )
            report = lint_imported_functions(root, [project], [(root / "CFG" / "Main.dat", main)])
            self.assertTrue(report.complete)
            self.assertEqual(report.issues, ())
            self.assertEqual(report.checked_dlls, (str(dll.resolve()),))

            missing = parse_blockpar(
                "Data ^{\n"
                " ScriptLibs ^{\n"
                "  FixtureLibrary ^{\n"
                "   Path=Mods\\OtherMods\\NativeFixture\\Native\\Fixture.XenoPlugin.dll\n"
                "  }\n"
                "  Mod_NativeFixture=FixtureLibrary\n"
                " }\n"
                "}\n"
            )
            codes = {
                issue.code
                for issue in lint_imported_functions(
                    root, [project], [(root / "CFG" / "Main.dat", missing)]
                ).issues
            }
            self.assertIn("runtime-imported-function-registration-missing", codes)

            unbound = parse_blockpar(
                "Data ^{\n"
                " ScriptLibs ^{\n"
                "  FixtureLibrary ^{\n"
                "   Path=Mods\\OtherMods\\NativeFixture\\Native\\Fixture.XenoPlugin.dll\n"
                "   Fixture_GetValue=int,Fixture_GetValue,int\n"
                "  }\n"
                " }\n"
                "}\n"
            )
            codes = {
                issue.code
                for issue in lint_imported_functions(
                    root, [project], [(root / "CFG" / "Main.dat", unbound)]
                ).issues
            }
            self.assertIn("runtime-imported-function-script-binding-missing", codes)

            wrong_arity_data = deepcopy(project.data)
            wrong_arity_data["Visual.Objects"][0]["Operations"][0]["Code"][1] = (
                "int value = getter();"
            )
            wrong_arity = RsonProject(wrong_arity_data, project.path)
            codes = {
                issue.code
                for issue in lint_imported_functions(
                    root, [wrong_arity], [(root / "CFG" / "Main.dat", main)]
                ).issues
            }
            self.assertIn("runtime-imported-function-arity-mismatch", codes)

            wrong_export = parse_blockpar(
                "Data ^{\n"
                " ScriptLibs ^{\n"
                "  FixtureLibrary ^{\n"
                "   Path=Mods\\OtherMods\\NativeFixture\\Native\\Fixture.XenoPlugin.dll\n"
                "   Fixture_GetValue=int,Fixture_Missing,int\n"
                "  }\n"
                "  Mod_NativeFixture=FixtureLibrary\n"
                " }\n"
                "}\n"
            )
            codes = {
                issue.code
                for issue in lint_imported_functions(
                    root, [project], [(root / "CFG" / "Main.dat", wrong_export)]
                ).issues
            }
            self.assertIn("runtime-imported-function-pe-export-missing", codes)

            unavailable = lint_imported_functions(root, [project], None)
            self.assertFalse(unavailable.complete)
            self.assertIn(
                "runtime-imported-function-main-unavailable",
                {issue.code for issue in unavailable.issues},
            )

    def test_inspect_pe32_exports_without_loading_dll(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            dll = Path(name) / "Fixture.XenoPlugin.dll"
            dll.write_bytes(_plugin_dll())
            info = inspect_native_dll(dll)
            self.assertEqual(info.architecture, "x86")
            self.assertEqual(info.pe_kind, "PE32")
            self.assertTrue(info.is_dll)
            self.assertEqual(
                set(info.exports),
                {"XenoPlugin_Query", "XenoPlugin_Initialize"},
            )

    def test_legacy_native_loader_script_function_is_candidate_not_unknown_api(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "LegacyGalaxy"
            _mod(root)
            native = root / "Native"
            native.mkdir()
            (root / "XenoNativePlugin.ini").write_text(
                "[Plugin]\nEnabled=1\nDll=Native\\galaxy_gen.dll\nLegacy=1\n",
                encoding="utf-8",
            )
            (native / "galaxy_gen.dll").write_bytes(
                _plugin_dll() + "StarMapGetObjectCluster".encode("utf-16le") + b"\0\0"
            )
            project = RsonProject(
                {
                    "FileID": RSON_FILE_ID,
                    "FileVersion": RSON_FILE_VERSION,
                    "ScriptName": "Mod_LegacyGalaxy",
                    "Visual.Objects": [
                        {
                            "Operations": [
                                {
                                    "Type": "Top",
                                    "Name": "Turn",
                                    "#": 1,
                                    "Code.Type": "Turn",
                                    "Code": ["if(StarMapGetObjectCluster(star) >= 1) exit;"],
                                }
                            ]
                        }
                    ],
                    "Visual.Links": [],
                },
                root / "SOURCE" / "Mod_LegacyGalaxy.rson",
            )
            issues = lint_rson_runtime(project, native_root=root, check_custom_factions=False)
            codes = {issue.code for issue in issues}
            self.assertNotIn("runtime-unresolved-user-function", codes)
            self.assertIn("runtime-native-loader-function-unverified", codes)

    def test_native_script_api_manifest_closes_direct_call_and_checks_arity(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "ManifestGalaxy"
            _mod(root)
            native = root / "Native"
            native.mkdir()
            (native / "Galaxy.XenoPlugin.dll").write_bytes(_plugin_dll())
            (native / "Galaxy.XenoScriptApi.json").write_text(
                '{"schema":"srhd-modkit-native-script-api-v1",'
                '"dll":"Galaxy.XenoPlugin.dll",'
                '"functions":[{"name":"StarMapGetObjectCluster","arity":1}]}',
                encoding="utf-8",
            )
            project = RsonProject(
                {
                    "FileID": RSON_FILE_ID,
                    "FileVersion": RSON_FILE_VERSION,
                    "ScriptName": "Mod_ManifestGalaxy",
                    "Visual.Objects": [
                        {
                            "Operations": [
                                {
                                    "Type": "Top",
                                    "Name": "Turn",
                                    "#": 1,
                                    "Code.Type": "Turn",
                                    "Code": ["StarMapGetObjectCluster();"],
                                }
                            ]
                        }
                    ],
                    "Visual.Links": [],
                },
                root / "SOURCE" / "Mod_ManifestGalaxy.rson",
            )
            issues = lint_rson_runtime(project, native_root=root, check_custom_factions=False)
            self.assertNotIn("runtime-unresolved-user-function", {issue.code for issue in issues})
            self.assertIn("runtime-native-loader-function-arity-mismatch", {issue.code for issue in issues})

    def test_validate_automatic_plugin_and_integrate_with_audit(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "NativeFixture"
            _mod(root)
            native = root / "Native"
            native.mkdir()
            (native / "Fixture.XenoPlugin.dll").write_bytes(_plugin_dll())
            (native / "Fixture.XenoPlugin.ini").write_text(
                "[plugin]\nEnabled=yes\n[Fixture]\nValue=1\n",
                encoding="utf-8",
            )
            report = validate_native_mod(root)
            self.assertTrue(report.valid)
            self.assertTrue(report.detected)
            self.assertFalse(report.complete)
            self.assertEqual(report.plugins[0].source, "automatic")
            payload = report.as_dict()
            self.assertEqual(payload["loader"]["minimum_version"], "0.6.5")
            self.assertEqual(payload["loader"]["tested_version"], "0.8.0")
            self.assertEqual(
                payload["loader"]["source"],
                "https://github.com/Xenomorphchyma/XenoMods",
            )
            self.assertEqual(payload["layout"]["recommended"], "single-plugin-config")
            self.assertIn("Native/<Plugin>.XenoPlugin.dll", payload["layout"]["runtime"])
            self.assertTrue(validate_schema_document(payload)["valid"])
            audit = audit_mod(root, profile="dev")
            check = next(item for item in audit.checks if item.name == "native-loader")
            self.assertEqual(check.status, "passed")
            self.assertFalse(check.complete)
            self.assertNotIn("missing-content", {issue.code for issue in audit.issues})

    def test_manifest_rejects_escape_and_x64_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "NativeFixture"
            _mod(root)
            (root / "XenoNativePlugin.ini").write_text(
                "[Plugin]\nDll=..\\outside.dll\nLegacy=0\n",
                encoding="utf-8",
            )
            outside = root.parent / "outside.dll"
            outside.write_bytes(_plugin_dll(machine=0x8664, magic=0x20B))
            codes = {issue.code for issue in validate_native_mod(root).issues}
            self.assertIn("native-loader-manifest-path-unsafe", codes)

            (root / "XenoNativePlugin.ini").write_text(
                "[Plugin]\nDll=Native\\Wide.Runtime.dll\nLegacy=0\n",
                encoding="utf-8",
            )
            native = root / "Native"
            native.mkdir()
            (native / "Wide.Runtime.dll").write_bytes(_plugin_dll(machine=0x8664, magic=0x20B))
            codes = {issue.code for issue in validate_native_mod(root).issues}
            self.assertIn("native-loader-plugin-not-x86", codes)

    def test_native_init_creates_safe_sdk_scaffold_and_project(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "ExampleNative"
            result = initialize_native_mod(
                root,
                plugin_id="ExampleRuntime",
                capability="galaxy-generator",
            )
            self.assertEqual(result["loader_minimum_version"], "0.6.5")
            self.assertEqual(result["loader_tested_version"], "0.8.0")
            self.assertEqual(
                result["loader_source"],
                "https://github.com/Xenomorphchyma/XenoMods",
            )
            self.assertTrue((root / "SOURCE" / "Native" / "build.ps1").is_file())
            build_text = (root / "SOURCE" / "Native" / "build.ps1").read_text(
                encoding="utf-8"
            )
            self.assertIn('("/Fo" + $temp', build_text)
            self.assertTrue((root / "Native" / "ExampleRuntime.XenoPlugin.ini").is_file())
            raw_module_info = (root / "ModuleInfo.txt").read_bytes()
            self.assertTrue(raw_module_info.startswith(b"\xff\xfe"))
            self.assertIn("NoNormalResources=1", raw_module_info.decode("utf-16"))
            audit = audit_mod(root, profile="dev")
            codes = {issue.code for issue in audit.issues}
            self.assertNotIn("hidden-from-mod-list", codes)
            self.assertNotIn("module-info-encoding", codes)
            project = load_project(root.parent)
            self.assertEqual(project.external_builds[0]["kind"], "xeno-native-plugin")
            self.assertEqual(project.external_builds[0]["mode"], "prebuilt")

    def test_exact_exports_and_ini_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "Example"
            _mod(root)
            dll = root / "Native" / "Nested" / "Example.XenoPlugin.dll"
            dll.parent.mkdir(parents=True)
            dll.write_bytes(_plugin_dll(extra_export="_XenoPlugin_SettingsV1@4").replace(
                b"XenoPlugin_Query", b"xenoPlugin_Query"))
            report = validate_native_mod(root)
            self.assertFalse(report.valid)
            self.assertIn("native-loader-settings-export-invalid", {i.code for i in report.issues})
            dll.write_bytes(_plugin_dll(extra_export="XenoPlugin_SettingsV1"))
            dll.with_suffix(".ini").write_text(
                "[Plugin]\nEnabled=1 # active\n[Demo]\n; -10..10\nDelta=-5 ; ok\ndelta=5\n", encoding="utf8")
            report = validate_native_mod(root)
            self.assertTrue(report.valid)
            self.assertTrue(report.plugins[0].pe.as_dict()["settings_export"])
            self.assertEqual(report.plugins[0].settings[-1]["range"], [-10, 10])
            self.assertEqual([i.code for i in report.issues], ["native-loader-settings-invalid"])
            for value in ("-11", "11", "abc"):
                self.assertTrue(settings_schema(f"[Demo]\n; -10..10\nDelta={value}")[1])

    def test_default_types_and_bounds_survive_a_missing_comment(self) -> None:
        defaults, _ = settings_schema("[UI]\n; -10..10\nScale=-1\nShowPanel=yes\n")
        _, errors = settings_schema("[UI]\nScale=11\nShowPanel=4\n", defaults)
        self.assertEqual(len(errors), 2)
        self.assertFalse(settings_schema("[UI]\nScale=0\nShowPanel=1\n", defaults)[1])

    def test_settings_template_opt_in_and_collision(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "Example"
            folder = root / "SOURCE" / "Native" / "Sample"
            folder.mkdir(parents=True)
            header = folder / "xeno_settings_v1.h"
            header.write_text("keep", encoding="ascii")
            with self.assertRaises(FileExistsError):
                initialize_native_mod(root, plugin_id="Sample", settings=True)
            header.unlink()
            result = initialize_native_mod(root, plugin_id="Sample", settings=True)
            self.assertEqual(result["loader_minimum_version"], "0.8.4")
            self.assertIn("embed_native_defaults = true", (root.parent / "srhd-modkit.toml").read_text())
            self.assertIn("XenoDraftV1", header.read_text(encoding="utf8"))
            cpp = (folder / "Sample.cpp").read_text(encoding="utf8")
            self.assertIn("XENO_SETTINGS_TEST", cpp)
            self.assertIn("RequireRestart", cpp)
            self.assertIn("NewGameOnly", header.read_text(encoding="utf8"))
            hints = literal_bindings(cpp)
            fields, errors = settings_schema("[Rules]\nStartingCredits=900\nDelay=1", hints)
            self.assertFalse(errors)
            self.assertTrue(fields["rules","startingcredits"]["new_game_only_hint"])
            self.assertEqual(fields["rules","startingcredits"]["range"], [0, 100000])
            self.assertNotIn("new_game_only_hint", fields["rules","delay"])
            self.assertIn("XenoPlugin_SettingsV1=_XenoPlugin_SettingsV1@4", (folder / "Sample.def").read_text())

    def test_new_game_only_is_independent_of_restart(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "XenoNative.log"
            path.write_text(
                "session_start id=A version=0.8.4\n"
                "settings_policy plugin=Demo live=[UI.A,UI.B] restart=[UI.C]\n"
                "settings_new_game_only plugin=Demo keys=[UI.B,UI.C]\n"
                "settings_open pages=1\n"
                "settings_stall page=1 stage=layout elapsed_ms=2010\n", encoding="utf8")
            data = settings_log(path)
            self.assertEqual(data["plugins"]["Demo"], {
                "live": ["UI.A","UI.B"], "restart": ["UI.C"], "new_game_only": ["UI.B","UI.C"]})
            self.assertEqual(len(data["events"]), 1)
            with path.open("a", encoding="utf8") as stream:
                stream.write("settings_policy plugin=Demo live=[UI.A] restart=[]\nsettings_open pages=1\n")
            self.assertNotIn("new_game_only", settings_log(path)["plugins"]["Demo"])

    def test_settings_log_sessions_and_openings(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "XenoNative.log"
            path.write_text(
                "[date] session_start version=0.8.4 id=A pid=1\n"
                "[date] settings_policy plugin=Old live=[A.B] restart=[]\n"
                "[date] settings_open pages=1\n"
                "[date] settings_policy plugin=XenoModTabs live=[UI.Sort,UI.List] restart=[]\n"
                "[date] settings_open pages=1\n"
                "[date] settings_save=live changes=1\n"
                "[date] session_start version=0.8.4 id=B pid=2\n"
                "[date] settings_rollback=failed error=5\n", encoding="utf8")
            session = settings_log(path, "A")
            self.assertEqual(session["plugins"], {"XenoModTabs": {"live": ["UI.Sort", "UI.List"], "restart": []}})
            self.assertEqual(session["events"], ["settings_save=live changes=1"])
            self.assertEqual(settings_log(path)["plugins"], {})
            self.assertEqual(settings_log(path)["events"], ["settings_rollback=failed error=5"])
            with self.assertRaises(ValueError):
                settings_log(path, "unknown")

    def test_embedded_ini_bounds_and_pe_inspection(self) -> None:
        data = bytearray(_plugin_dll())
        directory = 0x80 + 24 + 96
        base = 0x380
        struct.pack_into("<II", data, directory + 16, 0x1180, 0x100)
        key = "XENO_DEFAULT_INI"
        payload = b"[Rules]\nChance=10\n"
        for pos, ident, child in ((0, 10, 0x80000020), (32, 0x80000070, 0x80000040), (64, 0, 96)):
            struct.pack_into("<HHII", data, base + pos + 12, 0, 1, ident, child)
        struct.pack_into("<II", data, base + 96, 0x1220, len(payload))
        struct.pack_into("<H", data, base + 112, len(key))
        data[base + 114:base + 114 + 2 * len(key)] = key.encode("utf-16-le")
        data[base + 160:base + 160 + len(payload)] = payload
        with tempfile.TemporaryDirectory() as name:
            dll = Path(name) / "Demo.dll"
            dll.write_bytes(data)
            self.assertEqual(inspect_native_dll(dll).defaults, payload)
            struct.pack_into("<I", data, base + 20, 0x80000101)
            with self.assertRaises(ValueError):
                default_resource(data, directory, lambda rva, size: rva - 0xE00)

    def test_native_init_never_overwrites_another_mods_project(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            first = Path(name) / "FirstNative"
            initialize_native_mod(first, plugin_id="FirstRuntime")
            project_file = Path(name) / "srhd-modkit.toml"
            before = project_file.read_bytes()
            with self.assertRaises(FileExistsError):
                initialize_native_mod(
                    Path(name) / "SecondNative", plugin_id="SecondRuntime", overwrite=True
                )
            self.assertEqual(project_file.read_bytes(), before)
            self.assertFalse((Path(name) / "SecondNative").exists())
            initialize_native_mod(first, plugin_id="FirstRuntime", overwrite=True)

    def test_project_init_links_native_build_script_to_all_plugin_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            mod = root / "ExistingNative"
            _mod(mod)
            source = mod / "SOURCE" / "Native"
            source.mkdir(parents=True)
            (source / "build.ps1").write_text("param()\n", encoding="utf-8")
            native = mod / "Native"
            native.mkdir()
            for plugin in ("One", "Two"):
                (native / f"{plugin}.XenoPlugin.dll").write_bytes(_plugin_dll())
            initialized = initialize_project(mod)
            self.assertEqual(len(initialized["external_builds"]), 1)
            external = initialized["external_builds"][0]
            self.assertEqual(external["kind"], "xeno-native-plugin")
            self.assertEqual(
                {Path(item).name for item in external["outputs"]},
                {"One.XenoPlugin.dll", "Two.XenoPlugin.dll"},
            )


if __name__ == "__main__":
    unittest.main()
