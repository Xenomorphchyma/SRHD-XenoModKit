"""Settings delivery regression tests using static PE fixtures only."""
from __future__ import annotations

import io
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from srhd_modkit import native_loader, release
from srhd_modkit.audit import AuditIssue, audit_mod
from srhd_modkit.cli import _print_audit_report
from srhd_modkit.native_settings import settings_schema
from srhd_modkit.project_ops import plan_project
from tests.test_native_loader import _mod, _plugin_dll


def embedded(payload: bytes, key: str = "XENO_DEFAULT_INI") -> bytes:
    data = bytearray(_plugin_dll(extra_export="XenoPlugin_SettingsV1"))
    base = 0x380
    struct.pack_into("<II", data, 0x80 + 24 + 96 + 16, 0x1180, 0x100)
    for pos, ident, child in ((0, 10, 0x80000020), (32, 0x80000070, 0x80000040), (64, 0, 96)):
        struct.pack_into("<HHII", data, base + pos + 12, 0, 1, ident, child)
    struct.pack_into("<II", data, base + 96, 0x1220, len(payload))
    struct.pack_into("<H", data, base + 112, len(key))
    data[base + 114:base + 114 + len(key) * 2] = key.encode("utf-16-le")
    data[base + 160:base + 160 + len(payload)] = payload
    return bytes(data)


class SettingsDeliveryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.src = self.root / "Example"
        _mod(self.src)
        with (self.src / "ModuleInfo.txt").open("a", encoding="cp1251") as info:
            info.write("NoNormalResources=1\n")
        self.dll = self.src / "Native/Nested/Example.XenoPlugin.dll"
        self.dll.parent.mkdir(parents=True)
        self.dll.write_bytes(embedded(b"[Rules]\n; 0..100\nChance=10\nDelay=5\n"))
        self.dest = self.root / "Target"
        self.ini = self.dest / self.src.name / self.dll.relative_to(self.src).with_suffix(".ini")
        self.ini.parent.mkdir(parents=True)
        self.original = b"[Rules]\r\nChance=68 ; custom\r\n"
        self.ini.write_bytes(self.original)

    def test_replace_preserves_only_owned_config(self):
        orphan = self.ini.with_name("Obsolete.XenoPlugin.ini")
        orphan.write_bytes(self.original)
        plan = release.plan_deploy(self.src, self.dest)
        self.assertEqual(plan.preserved, ("Native/Nested/Example.XenoPlugin.ini",))
        self.assertEqual(plan.removed, ("Native/Nested/Obsolete.XenoPlugin.ini",))
        result = release.deploy_mod(self.src, self.dest, overwrite=True)
        self.assertEqual(result.file_count, plan.file_count)
        self.assertEqual(result.total_size, plan.total_size)
        self.assertEqual(self.ini.read_bytes(), self.original)
        self.assertFalse(orphan.exists())
        self.assertFalse(self.dll.with_suffix(".ini").exists())
        release.deploy_mod(self.src, self.dest, overwrite=True, preserve_native=False)
        self.assertFalse(self.ini.exists())

    def test_rollback_if_config_changes_during_stage(self):
        real_copy = release.shutil.copy2
        def change(source, target, *args, **kwargs):
            result = real_copy(source, target, *args, **kwargs)
            if Path(source) == self.ini:
                self.ini.write_bytes(b"[Rules]\nChance=77\n")
            return result
        with patch.object(release.shutil, "copy2", side_effect=change):
            with self.assertRaises(OSError):
                release.deploy_mod(self.src, self.dest, overwrite=True)
        self.assertEqual(self.ini.read_bytes(), b"[Rules]\nChance=77\n")
        self.assertFalse(self.ini.with_suffix(".dll").exists())

    def test_rollback_on_transaction_write_failure(self):
        real_write = release._write_transaction

        def write_until_failure(path, metadata):
            if metadata["state"] in (phase, "rolled-back"):
                raise PermissionError("journal unavailable")
            return real_write(path, metadata)

        for phase in ("previous-moved", "published", "verified"):
            with self.subTest(phase=phase):
                with patch.object(release, "_write_transaction", side_effect=write_until_failure):
                    with self.assertRaisesRegex(PermissionError, "journal unavailable"):
                        release.deploy_mod(self.src, self.dest, overwrite=True)
                self.assertEqual(self.ini.read_bytes(), self.original)
                self.assertFalse(self.ini.with_suffix(".dll").exists())

    def test_no_write_on_copy_failure(self):
        plan = release.plan_deploy(self.src, self.dest)
        with patch.object(release.shutil, "copy2", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                release._apply_deploy_plan(plan, overwrite=True)
        self.assertEqual(self.ini.read_bytes(), self.original)

    def test_profiles_and_interpretation(self):
        sample = "[General]\n; @bool\nInstallHooks=0\n[Rules]\n; 0..100\nChance=10\n"
        defaults, _ = settings_schema(sample)
        self.assertEqual(defaults["general", "installhooks"]["kind"], "bool")
        self.assertFalse(settings_schema("[General]\nInstallHooks=true", defaults)[1])
        self.assertTrue(settings_schema("[General]\nInstallHooks=2", defaults)[1])
        self.assertEqual(len(settings_schema(sample.replace("Chance=10", "Chance=101"), defaults)[1]), 1)
        self.assertFalse(settings_schema("[UI]\nFoo=true", settings_schema("[UI]\nFoo=0")[0])[1])
        self.assertEqual(settings_schema("[UI]\nList=1;2;3")[0]["ui", "list"]["kind"], "text")
        report = native_loader.validate_native_mod(self.src)
        self.dll.with_suffix(".ini").write_bytes(self.original)
        self.assertEqual(report.as_dict()["loader"]["minimum_version"], "0.8.4")
        self.assertEqual(native_loader.validate_native_mod(self.src).as_dict()["loader"], report.as_dict()["loader"])

    def test_disabled_plugin_still_checked(self):
        self.dll.with_suffix(".ini").write_bytes(b"[Plugin]\nEnabled=0\n[Rules]\nChance=101\n")
        report = native_loader.validate_native_mod(self.src)
        self.assertFalse(report.plugins[0].enabled)
        self.assertEqual([i.code for i in report.issues], ["native-loader-settings-invalid"])
        self.dll.write_bytes(_plugin_dll().replace(b"XenoPlugin_Query", b"xenoPlugin_Query"))
        self.assertFalse(native_loader.validate_native_mod(self.src).valid)

    def test_builtin_manifest_is_read_only(self):
        root = self.root / "XenoHangarPaging"
        _mod(root)
        dll = root / "XenoHangarPaging.Runtime.dll"
        dll.write_bytes(embedded(b"[Plugin]\nEnabled=1\nDll=XenoHangarPaging.Runtime.dll\n", "XENO_MANIFEST_INI"))
        report = native_loader.validate_native_mod(root)
        self.assertTrue(report.valid)
        self.assertEqual(report.plugins[0].source, "embedded-manifest")
        self.assertEqual(report.plugins[0].dll, dll)
        self.assertFalse((root / "XenoNativePlugin.ini").exists())

    def test_plan_does_not_ship_ini_or_modify_inputs(self):
        src = self.root / "Author/Mod"
        native_loader.initialize_native_mod(src, plugin_id="Demo", settings=True)
        dll = src / "Native/Demo.XenoPlugin.dll"
        dll.write_bytes(_plugin_dll())
        cfg = dll.with_suffix(".ini")
        original = cfg.read_bytes()
        plan = plan_project(src.parent)
        self.assertEqual(plan["files"]["embedded"], ["Native/Demo.XenoPlugin.ini"])
        self.assertEqual(plan["files"]["game"], ["ModuleInfo.txt", "Native/Demo.XenoPlugin.dll"])
        self.assertFalse(any(p.endswith(".ini") for p in plan["files"]["release"]))
        self.assertEqual(cfg.read_bytes(), original)
        cfg.unlink()
        self.assertTrue(plan_project(src.parent)["blocked"])

    def test_literal_bounds_without_ini_comment(self):
        src = self.root / "Author/Mod"
        native_loader.initialize_native_mod(src, plugin_id="Demo", settings=True)
        dll = src / "Native/Demo.XenoPlugin.dll"
        dll.write_bytes(_plugin_dll(extra_export="XenoPlugin_SettingsV1"))
        ini = dll.with_suffix(".ini")
        ini.write_text("[Rules]\nChance=101\nDelay=2\n", encoding="ascii")
        report = native_loader.validate_native_mod(src)
        self.assertEqual(len(report.issues), 1)
        self.assertIn("0..100", report.issues[0].message)
        with self.assertRaisesRegex(ValueError, "0..100"):
            native_loader._embed_staged_defaults(src)

    def test_inspection_cache_follows_bytes_and_scope(self):
        other = self.dll.with_name("Other.XenoPlugin.dll")
        other.write_bytes(self.dll.read_bytes())
        with patch.object(native_loader, "_parse_pe", wraps=native_loader._parse_pe) as parse:
            @native_loader.inspection_scope
            def check():
                native_loader.inspect_native_dll(self.dll)
                self.assertEqual(native_loader.inspect_native_dll(other).path, other)
                self.assertEqual(parse.call_count, 1)
                other.write_bytes(_plugin_dll())
                self.assertIsNone(native_loader.inspect_native_dll(other).defaults)
            check()
            native_loader.inspect_native_dll(other)
            self.assertEqual(parse.call_count, 3)

    def test_verbose_and_compact_keep_issue_count(self):
        from dataclasses import replace
        report = audit_mod(self.src)
        repeated = tuple(AuditIssue("warning", "demo", "repeat", "Lang.txt", location=str(i)) for i in range(5))
        report = replace(report, checks=(replace(report.checks[0], issues=repeated),))
        for verbose, count in ((False, 1), (True, 5)):
            stream = io.StringIO()
            with redirect_stdout(stream):
                _print_audit_report(report, verbose=verbose)
            self.assertEqual(stream.getvalue().count("demo: repeat"), count)
            self.assertEqual(len(report.as_dict()["issues"]), 5)
