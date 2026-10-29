from __future__ import annotations

import json
import tempfile
import struct
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from srhd_modkit.audit import AuditProfile, AuditReport, audit_mod
from srhd_modkit.cli import build_parser, cmd_audit
from srhd_modkit.image_codec import RgbaImage, encode_gi
from srhd_modkit.quests import (
    HEADER_QMM_7,
    QuestDocument,
    QuestLocation,
    QuestLocationText,
    QuestMedia,
    QuestParameter,
    QuestParameterChange,
    QuestStrings,
    write_qmm,
)
from srhd_modkit.scripts import RSON_FILE_ID, RSON_FILE_VERSION
from srhd_modkit.toolchain import Toolchain
from srhd_modkit.validation import has_mod_list_resources, module_info_encoding_issue


def _mod(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "ModuleInfo.txt").write_text(
        "Name=AuditFixture\nSection=Test\nPriority=1\nLanguages=Rus\n",
        encoding="cp1251",
    )
    (root / "DATA").mkdir()


def _jpeg(width: int = 343, height: int = 394, components: int = 3) -> bytes:
    component_data = b"".join(bytes((index + 1, 0x11, 0)) for index in range(components))
    sof = bytes((8,)) + struct.pack(">HHB", height, width, components) + component_data
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(sof) + 2) + sof + b"\xff\xd9"


def _pkg_with_single_zl02_chunk(payload: bytes, name: str = "Frame.gi") -> bytes:
    compressed = zlib.compress(payload, level=9)
    chunk = b"ZL02" + struct.pack("<I", len(payload)) + compressed
    block = struct.pack("<I", 4 + len(chunk)) + struct.pack("<I", len(chunk)) + chunk
    data_offset = 344
    data = bytearray(data_offset)
    struct.pack_into("<I", data, 0, 0)
    struct.pack_into("<III", data, 4, 170, 1, 158)
    data[24:28] = b"MODS"
    data[87:91] = b"Mods"
    struct.pack_into("<II", data, 174, 170, 1)
    name_offset = 194
    struct.pack_into("<II", data, name_offset - 8, len(block), len(payload))
    data[name_offset : name_offset + len(name)] = name.upper().encode("ascii")
    data[name_offset + 63 : name_offset + 63 + len(name)] = name.encode("ascii")
    struct.pack_into("<I", data, name_offset + 142, data_offset)
    return bytes(data) + block


def _quest() -> QuestDocument:
    parameter = QuestParameter(0, 1, 0, True, 0, True, False, "Value", (), "", "0")
    location = QuestLocation(
        False,
        0,
        0,
        1,
        0,
        1,
        (QuestParameterChange(),),
        (QuestLocationText("Start", QuestMedia("USED")),),
        False,
        "",
    )
    return QuestDocument(
        HEADER_QMM_7,
        1,
        0,
        "fixture",
        0,
        0,
        0,
        0,
        0,
        0,
        800,
        600,
        16,
        12,
        0,
        60,
        (parameter,),
        QuestStrings("to star", None, None, "to planet", "date", "money", "from planet", "from star", "ranger"),
        "Success",
        "Task",
        (location,),
        (),
    )


class AuditTests(unittest.TestCase):
    def test_each_scr_requires_its_own_matching_rson_for_semantic_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            script_root = root / "DATA" / "Script"
            script_root.mkdir(parents=True)
            for script_name in ("Mod_A", "Mod_B"):
                (script_root / f"{script_name}.scr").write_bytes(struct.pack("<I", 8))
            source = root / "SOURCE"
            source.mkdir()
            (source / "Mod_A.rson").write_text(
                json.dumps(
                    {
                        "FileID": 573785173,
                        "FileVersion": 8,
                        "ScriptName": "Mod_A",
                        "Visual.Objects": [],
                        "Visual.Links": [],
                    }
                ),
                encoding="utf-8",
            )
            cfg = root / "SOURCE" / "CFG"
            cfg.mkdir()
            (cfg / "Main.txt").write_text(
                "Data ^{\n Script ^{\n Mod_A=1,Script.Mod_A\n Mod_B=1,Script.Mod_B\n }\n}\n",
                encoding="cp1251",
            )
            report = audit_mod(root, profile="release")
            uncovered = [
                item for item in report.issues if item.code == "scr-semantic-analysis-unavailable"
            ]
            self.assertEqual([Path(item.path).name for item in uncovered], ["Mod_B.scr"])
            self.assertFalse(report.coverage_complete)

    def test_script_registration_requires_exact_runtime_token(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            script = root / "DATA" / "Script" / "Mod_Foo.scr"
            script.parent.mkdir(parents=True)
            script.write_bytes(struct.pack("<I", 8))
            cfg = root / "SOURCE" / "CFG"
            cfg.mkdir(parents=True)
            (cfg / "Main.txt").write_text(
                "Data ^{\n Script ^{\n Mod_Foo=1,Script.Mod_FooExtra\n }\n}\n",
                encoding="cp1251",
            )
            report = audit_mod(root, profile="release")
            self.assertTrue(any(item.code == "scr-unregistered" for item in report.issues))

    def test_source_root_pairs_a_shipped_script_with_its_rson(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            root = base / "AuditFixture"
            _mod(root)
            script = root / "DATA" / "Script" / "Mod_AuditFixture.scr"
            script.parent.mkdir(parents=True)
            script.write_bytes(struct.pack("<I", 8))

            # the sources live beside the mod, not inside it
            sources = base / "src"
            sources.mkdir()
            (sources / "Mod_AuditFixture.rson").write_text(
                json.dumps(
                    {
                        "FileID": RSON_FILE_ID,
                        "FileVersion": RSON_FILE_VERSION,
                        "ScriptName": "Mod_AuditFixture",
                        "Visual.Objects": [
                            {
                                "Operations": [
                                    {
                                        "Type": "Top",
                                        "Name": "Turn",
                                        "Parent": -1,
                                        "#": 1,
                                        "Code.Type": "Turn",
                                        "Code": ["int value = 1;"],
                                    }
                                ]
                            }
                        ],
                        "Visual.Links": [],
                    }
                ),
                encoding="utf-8",
            )

            without = {item.code for item in audit_mod(root, profile="dev").issues}
            self.assertIn("scr-semantic-analysis-unavailable", without)

            with_sources = {
                item.code
                for item in audit_mod(root, profile="dev", source_root=sources).issues
            }
            self.assertNotIn("scr-semantic-analysis-unavailable", with_sources)

    def test_source_root_rejects_missing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaises(NotADirectoryError):
                audit_mod(Path(name), source_root=Path(name) / "missing")

    def test_release_blocks_imported_function_missing_from_scriptlibs(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE"
            cfg = source / "CFG"
            cfg.mkdir(parents=True)
            (cfg / "Main.txt").write_text(
                "Data ^{\n"
                " ScriptLibs ^{\n"
                "  FixtureNative ^{\n"
                "   Path=Mods\\OtherMods\\AuditFixture\\Native\\Fixture.dll\n"
                "   Fixture_Other=int,Fixture_Other\n"
                "  }\n"
                "  Mod_AuditFixture=FixtureNative\n"
                " }\n"
                "}\n",
                encoding="cp1251",
            )
            project = {
                "FileID": RSON_FILE_ID,
                "FileVersion": RSON_FILE_VERSION,
                "ScriptName": "Mod_AuditFixture",
                "Visual.Objects": [
                    {
                        "Operations": [
                            {
                                "Type": "Top",
                                "Name": "Turn",
                                "Parent": -1,
                                "#": 1,
                                "Code.Type": "Turn",
                                "Code": [
                                    "unknown getter = ImportedFunction('FixtureNative', 'Fixture_GetConfigInt');",
                                    "int value = getter(1);",
                                ],
                            }
                        ]
                    }
                ],
                "Visual.Links": [],
            }
            (source / "Mod_AuditFixture.rson").write_text(
                json.dumps(project),
                encoding="utf-8",
            )

            report = audit_mod(root, profile="release")
            issue = next(
                item
                for item in report.issues
                if item.code == "runtime-imported-function-registration-missing"
            )
            self.assertEqual(issue.severity, "error")
            self.assertIn(issue, report.blocking_issues())

    def test_release_checks_source_config_cache_against_install_subpath(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            script = root / "DATA" / "Script" / "Mod_AuditFixture.scr"
            script.parent.mkdir(parents=True)
            script.write_bytes(struct.pack("<I", 8))
            config = root / "Source" / "Config"
            config.mkdir(parents=True)
            (config / "Main.txt").write_text(
                "Data ^{\n"
                "  Script ^{\n"
                "    Mod_AuditFixture=1,Script.Mod_AuditFixture\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (config / "CacheData.txt").write_text(
                "Script ^{\n"
                "  Mod_AuditFixture=Mods\\OtherMods\\AuditFixture\\DATA\\Script\\Mod_AuditFixture.scr\n"
                "}\n",
                encoding="utf-8",
            )

            report = audit_mod(
                root,
                profile="release",
                install_subpath="AuditFixture",
            )
            matching = [
                item
                for item in report.issues
                if item.code == "cache-script-install-path-mismatch"
            ]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0].severity, "error")
            self.assertIn("Source\\Config\\CacheData.txt", matching[0].path or "")

    def test_cli_audit_passes_the_prefix_to_the_cache_check(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            report = AuditReport(str(root), AuditProfile.RELEASE, ())
            with patch("srhd_modkit.cli.audit_mod", return_value=report) as audited:
                args = build_parser().parse_args(
                    ["audit", str(root), "--profile", "release", "--prefix", "Miscellaneous/ExpRC"]
                )
                self.assertEqual(cmd_audit(args), 0)
            self.assertEqual(
                audited.call_args.kwargs["install_subpath"],
                "Miscellaneous/ExpRC",
            )

            # without the switch the exact install path stays unknown, which is what the
            # warning `cache-script-install-path-unverified` reports
            with patch("srhd_modkit.cli.audit_mod", return_value=report) as audited:
                args = build_parser().parse_args(["audit", str(root)])
                self.assertEqual(cmd_audit(args), 0)
            self.assertIsNone(audited.call_args.kwargs["install_subpath"])

    def test_audit_rejects_unsafe_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            args = build_parser().parse_args(
                ["audit", str(root), "--prefix", "../Outside"]
            )
            with self.assertRaises(ValueError):
                cmd_audit(args)

    def test_audit_collection_rejects_single_mod_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "Collection"
            root.mkdir()
            report = AuditReport(str(root), AuditProfile.DEV, ())
            with patch("srhd_modkit.cli.audit_collection", return_value=report):
                args = build_parser().parse_args(
                    ["audit", str(root), "--prefix", "OtherMods/One"]
                )
                with self.assertRaises(ValueError):
                    cmd_audit(args)

    def test_mod_without_list_resources_needs_no_normal_resources(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            codes = {item.code for item in audit_mod(root, profile="dev").issues}
            self.assertIn("hidden-from-mod-list", codes)

            (root / "ModuleInfo.txt").write_text(
                "Name=AuditFixture\nNoNormalResources=1\nSection=Test\nLanguages=Rus\n",
                encoding="cp1251",
            )
            codes = {item.code for item in audit_mod(root, profile="dev").issues}
            self.assertNotIn("hidden-from-mod-list", codes)

    def test_module_info_encoding_follows_the_game_probe(self) -> None:
        text = "Name=AuditFixture\nNoNormalResources=1\nSection=Test\nSmallDescription=Описание\n"
        for data, expected in (
            (b"\xff\xfe" + text.encode("utf-16-le"), None),
            (text.encode("cp1251"), "warning"),
            (b"\xef\xbb\xbf" + text.encode("utf-8"), "warning"),
            (text.encode("utf-16-le"), "error"),
            (b"\xfe\xff" + text.encode("utf-16-be"), "error"),
            (text.replace("Описание", "Text").encode("ascii"), None),
        ):
            with self.subTest(data=data[:4]), tempfile.TemporaryDirectory() as name:
                self.assertEqual(
                    (module_info_encoding_issue(data) or (None,))[0], expected
                )
                root = Path(name) / "AuditFixture"
                _mod(root)
                (root / "ModuleInfo.txt").write_bytes(data)
                issues = [
                    item for item in audit_mod(root, profile="dev").issues
                    if item.code == "module-info-encoding"
                ]
                self.assertEqual([item.severity for item in issues], [expected] if expected else [])

    def test_mod_list_resources_follow_the_game_probe(self) -> None:
        for resource, listed in (
            ("install.txt", True),
            ("INSTALL_Eng.txt", True),
            ("install_.txt", False),
            ("CFG/Main.dat", True),
            ("cfg/cachedata.dat", True),
            ("CFG/Rus/Lang.dat", True),
            ("CFG/Lang.dat", False),
            ("DATA/Main.dat", False),
        ):
            with self.subTest(resource=resource), tempfile.TemporaryDirectory() as name:
                root = Path(name) / "AuditFixture"
                _mod(root)
                path = root / resource
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"")
                self.assertEqual(has_mod_list_resources(root), listed)

    def test_dev_accepts_sources_config_but_release_requires_packaged_main_dat(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            script = root / "DATA" / "Script" / "Mod_AuditFixture.scr"
            script.parent.mkdir(parents=True)
            script.write_bytes(struct.pack("<I", 8))
            config = root / "Sources" / "Config"
            config.mkdir(parents=True)
            (config / "Main.txt").write_text(
                "Data ^{\n Script ^{\n Mod_AuditFixture=1,Script.Mod_AuditFixture\n }\n}\n",
                encoding="utf-8",
            )
            (config / "CacheData.txt").write_text(
                "Script ^{\n"
                " Mod_AuditFixture=Mods\\OtherMods\\AuditFixture\\DATA\\Script\\Mod_AuditFixture.scr\n"
                "}\n",
                encoding="utf-8",
            )

            dev = audit_mod(root, profile="dev", install_subpath="OtherMods/AuditFixture")
            dev_codes = {item.code for item in dev.issues}
            self.assertNotIn("main-dat-missing", dev_codes)
            self.assertNotIn("scr-unregistered", dev_codes)
            self.assertNotIn("cache-script-missing", dev_codes)

            release = audit_mod(root, profile="release", install_subpath="OtherMods/AuditFixture")
            release_codes = {item.code for item in release.issues}
            self.assertIn("main-dat-missing", release_codes)

    def test_release_blocks_tgroup_without_planet_or_initial_state(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE"
            source.mkdir()
            project = {
                "FileID": RSON_FILE_ID,
                "FileVersion": RSON_FILE_VERSION,
                "ScriptName": "Mod_IncompleteGroup",
                "Visual.Objects": [
                    {
                        "Groups": [
                            {
                                "Type": "TGroup",
                                "Name": "Unplaced",
                                "Parent": -1,
                                "#": 0,
                            }
                        ]
                    }
                ],
                "Visual.Links": [],
            }
            (source / "Mod_IncompleteGroup.rson").write_text(
                json.dumps(project),
                encoding="utf-8",
            )

            report = audit_mod(root, profile="release")
            codes = {item.code for item in report.blocking_issues()}
            self.assertIn("rscript-tgroup-planet-link-missing", codes)
            self.assertIn("rscript-tgroup-state-link-missing", codes)

    def test_release_rejects_code_stub_lang_for_scr_without_rson_key(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source_cfg = root / "SOURCE" / "CFG"
            source_cfg.mkdir(parents=True)
            (source_cfg / "Main.txt").write_text(
                "Data ^{\n"
                "  Script ^{\n"
                "    Mod_Binary=1,Script.Mod_Binary\n"
                "  }\n"
                "}\n",
                encoding="cp1251",
            )
            script = root / "DATA" / "Script" / "Mod_Binary.scr"
            script.parent.mkdir(parents=True)
            script.write_bytes(
                (8).to_bytes(4, "little")
                + "DAnswer('fastexit~Inline answer');".encode("utf-16-le")
                + b"\x00\x00"
            )
            lang_source = root / "SOURCE" / "Lang.txt"
            lang_source.write_text(
                "Script ^{\n"
                "  Mod_Binary ~{\n"
                "    1=DAnswer('fastexit~Inline answer')\n"
                "  }\n"
                "}\n",
                encoding="cp1251",
            )
            lang = root / "DATA" / "Script" / "Lang.dat"
            Toolchain().convert_dat(lang_source, lang)

            report = audit_mod(root, profile="release")
            issue = next(
                item
                for item in report.issues
                if item.code == "script-dialog-lang-value-code-stub"
            )
            self.assertEqual(issue.location, "Script/Mod_Binary/1")
            self.assertIn("недоступны без точной RSON/SCR-ссылки", issue.message)

    def test_release_checks_dialog_language_in_scr_without_rson(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source_cfg = root / "SOURCE" / "CFG"
            source_cfg.mkdir(parents=True)
            (source_cfg / "Main.txt").write_text(
                "Data ^{\n"
                "  Script ^{\n"
                "    Mod_Binary=1,Script.Mod_Binary\n"
                "  }\n"
                "}\n",
                encoding="cp1251",
            )
            script = root / "DATA" / "Script" / "Mod_Binary.scr"
            script.parent.mkdir(parents=True)
            script.write_bytes(
                (8).to_bytes(4, "little")
                + (
                    "DAnswer('fastexit~'+"
                    "CT(\"Script.Mod_Binary.12\"));"
                ).encode("utf-16-le")
                + b"\x00\x00"
            )

            report = audit_mod(root, profile="release")
            issue = next(
                item
                for item in report.issues
                if item.code == "script-dialog-lang-dat-missing"
            )
            self.assertIn("Script/Mod_Binary/12", issue.message)
            self.assertIn("номер объекта недоступен", issue.message)

    def test_release_connects_dialog_answers_to_packaged_script_language(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE"
            source.mkdir()
            project = {
                "FileID": RSON_FILE_ID,
                "FileVersion": RSON_FILE_VERSION,
                "ScriptName": "Mod_Test",
                "Visual.Objects": [
                    {
                        "Dialogs": [
                            {
                                "Type": "TDialog",
                                "Name": "VisibleDialog",
                                "Parent": -1,
                                "#": 1,
                            },
                            {
                                "Type": "TDialogAnswer",
                                "Name": "fastexit",
                                "Parent": -1,
                                "#": 2,
                                "AMsg.Num": 0,
                                "Msg": "DAnswer(CT('Script.Mod_Test.1'));",
                            },
                        ]
                    }
                ],
                "Visual.Links": [
                    {
                        "Type": "TGraphLink",
                        "Begin": 1,
                        "End": 2,
                        "Nom": 0,
                        "Arrow": True,
                    }
                ],
            }
            (source / "Mod_Test.rson").write_text(
                json.dumps(project),
                encoding="utf-8",
            )
            (source / "Mod_Test.lang.txt").write_bytes(
                b"\xff\xfe"
                + (
                    "0=\r\n"
                    "1=DAnswer('fastexit~Visible answer')\r\n"
                ).encode("utf-16-le")
            )

            missing = audit_mod(root, profile="release")
            issue = next(
                item
                for item in missing.issues
                if item.code == "script-dialog-lang-dat-missing"
            )
            self.assertEqual(issue.severity, "error")
            self.assertIn("VisibleDialog", issue.message)
            self.assertIn(issue, missing.blocking_issues())

            lang_source = source / "Lang.txt"
            lang_source.write_text(
                "Script ^{\n"
                "  Mod_Test ~{\n"
                "    1=DAnswer('fastexit~Visible answer')\n"
                "  }\n"
                "}\n",
                encoding="cp1251",
            )
            lang = root / "DATA" / "Script" / "Lang.dat"
            lang.parent.mkdir(parents=True)
            Toolchain().convert_dat(lang_source, lang)
            code_stub = audit_mod(root, profile="release")
            stub_issue = next(
                item
                for item in code_stub.issues
                if item.code == "script-dialog-lang-value-code-stub"
            )
            self.assertIn("VisibleDialog", stub_issue.message)
            self.assertEqual(stub_issue.location, "Script/Mod_Test/1")

            lang_source.write_text(
                "Script ^{\n"
                "  Mod_Test ~{\n"
                "    1=Visible answer\n"
                "  }\n"
                "}\n",
                encoding="cp1251",
            )
            Toolchain().convert_dat(lang_source, lang, overwrite=True)
            runtime_missing = audit_mod(root, profile="release")
            location_issue = next(
                item
                for item in runtime_missing.issues
                if item.code == "script-dialog-lang-runtime-dat-missing"
            )
            self.assertIn("CFG/<язык>/Lang.dat", location_issue.message)
            self.assertIn(location_issue, runtime_missing.blocking_issues())

            runtime_lang = root / "CFG" / "Rus" / "Lang.dat"
            runtime_lang.parent.mkdir(parents=True)
            Toolchain().convert_dat(lang_source, runtime_lang)
            complete = audit_mod(root, profile="release")
            self.assertFalse(
                any(
                    item.code.startswith("script-dialog-lang-")
                    or item.code == "script-generated-lang-unpublished"
                    for item in complete.issues
                )
            )

    def test_release_warns_about_limited_game_text_notation(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE" / "CFG"
            source.mkdir(parents=True)
            (source / "Lang_Rus.txt").write_text(
                "Status=80–100%: 4–6 транспортов; этап 3/48\n",
                encoding="utf-8",
            )

            report = audit_mod(root, profile="release")
            text_codes = [
                item.code
                for item in report.issues
                if item.validator == "game-text"
            ]
            self.assertIn("game-text-typographic-number-range", text_codes)
            self.assertIn("game-text-numeric-slash-notation", text_codes)
            self.assertEqual(
                text_codes.count("game-text-typographic-number-range"),
                2,
            )
            self.assertEqual(
                text_codes.count("game-text-numeric-slash-notation"),
                1,
            )
            self.assertFalse(
                any(
                    item.severity == "error"
                    and item.code.startswith("game-text-")
                    for item in report.issues
                )
            )

    def test_release_warns_when_mod_owned_quest_item_has_no_image(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE"
            cfg = source / "CFG"
            cfg.mkdir(parents=True)
            (cfg / "Lang_Rus.txt").write_text(
                "UselessItems ^{\n"
                "  AuditCargo ^{\n"
                "    Name=Audit cargo\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            project = {
                "FileID": RSON_FILE_ID,
                "FileVersion": RSON_FILE_VERSION,
                "ScriptName": "QuestItemFixture",
                "Visual.Objects": [
                    {
                        "Operations": [
                            {
                                "Type": "Top",
                                "Name": "Turn",
                                "Parent": -1,
                                "#": 1,
                                "Code.Type": "Turn",
                                "Code": [
                                    "CreateQuestItem('AuditCargo', 2);",
                                    "CreateQuestItem('AuditCargo', 2);",
                                ],
                            }
                        ]
                    }
                ],
                "Visual.Links": [],
            }
            (source / "quest-item.rson").write_text(
                json.dumps(project),
                encoding="utf-8",
            )

            report = audit_mod(root, profile="release")
            matching = [
                item
                for item in report.issues
                if item.code == "runtime-quest-item-image-missing"
            ]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0].severity, "warning")
            self.assertIn("Usl_FishCont", matching[0].message)

    def test_release_warns_about_quest_item_key_without_static_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE"
            cfg = source / "CFG"
            cfg.mkdir(parents=True)
            (cfg / "Lang_Rus.txt").write_text(
                "UselessItems ^{\n"
                "  AuditCargo ^{\n"
                "    Name=Audit cargo\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (cfg / "CacheData.txt").write_text(
                "Bm ^{\n"
                "  ItemsUseless ^{\n"
                "    2AuditCargo=Mods\\AuditFixture\\DATA\\ItemsUseless\\2AuditCargo.gi\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            project = {
                "FileID": RSON_FILE_ID,
                "FileVersion": RSON_FILE_VERSION,
                "ScriptName": "QuestItemKeyFixture",
                "Visual.Objects": [
                    {
                        "Operations": [
                            {
                                "Type": "Top",
                                "Name": "Turn",
                                "Parent": -1,
                                "#": 1,
                                "Code.Type": "Turn",
                                "Code": ["CreateQuestItem('AuditCargo', 2);"],
                            }
                        ]
                    }
                ],
                "Visual.Links": [],
            }
            (source / "quest-item.rson").write_text(
                json.dumps(project),
                encoding="utf-8",
            )
            image = root / "DATA" / "ItemsUseless" / "2AuditCargo.gi"
            image.parent.mkdir(parents=True)
            image.write_bytes(
                encode_gi(
                    RgbaImage(2, 2, bytes((20, 40, 60, 255)) * 4),
                    "0_32",
                )
            )

            report = audit_mod(root, profile="release")
            matching = [
                item
                for item in report.issues
                if item.code
                == "runtime-quest-item-image-registration-key-invalid"
            ]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0].severity, "warning")
            self.assertIn("2AuditCargo_s", matching[0].message)
            self.assertIn("сам себя не регистрирует", matching[0].message)

    def test_release_blocks_reachable_custom_faction_without_emblem(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE"
            cfg = source / "CFG"
            cfg.mkdir(parents=True)
            (cfg / "Main.txt").write_text(
                "Data ^{\n  Race ^{\n    Emblem ~{\n    }\n  }\n}\n",
                encoding="utf-8",
            )
            project = {
                "FileID": RSON_FILE_ID,
                "FileVersion": RSON_FILE_VERSION,
                "ScriptName": "CustomFactionFixture",
                "Visual.Objects": [
                    {
                        "Operations": [
                            {
                                "Type": "Top",
                                "Name": "Turn",
                                "Parent": -1,
                                "#": 1,
                                "Code.Type": "Turn",
                                "Code": [
                                    "ShipCustomFaction(Player(), 'SubFactionFixture');"
                                ],
                            }
                        ]
                    }
                ],
                "Visual.Links": [],
            }
            (source / "custom.rson").write_text(
                json.dumps(project),
                encoding="utf-8",
            )

            report = audit_mod(root, profile="release")
            issue = next(
                item
                for item in report.issues
                if item.code == "runtime-custom-faction-emblem-unregistered"
            )
            self.assertEqual(issue.severity, "error")
            self.assertIn(issue, report.blocking_issues())

    def test_release_deeply_checks_gi_payload(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            path = root / "DATA" / "image.gi"
            payload = bytearray(encode_gi(RgbaImage(2, 1, bytes((1, 2, 3, 4)) * 2), "0_32"))
            payload.pop()
            path.write_bytes(payload)

            report = audit_mod(root, profile="release")
            check = next(item for item in report.checks if item.name == "resource-integrity")
            self.assertEqual(check.status, "issues")
            self.assertTrue(any(item.code == "resource-invalid" for item in check.issues))

    def test_empty_gai_placeholder_is_warning_not_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            path = root / "DATA" / "empty.gai"
            header = bytearray(48 + 3 * 8)
            struct.pack_into("<4sI", header, 0, b"gai\0", 1)
            struct.pack_into("<III", header, 16, 20, 20, 3)
            auxiliary = b"timeline"
            struct.pack_into("<II", header, 32, len(header), len(auxiliary))
            path.write_bytes(bytes(header) + auxiliary)

            report = audit_mod(root, profile="release")
            check = next(item for item in report.checks if item.name == "resource-integrity")
            issue = next(
                item
                for item in check.issues
                if item.code == "resource-empty-animation-placeholder"
            )
            self.assertEqual(issue.severity, "warning")
            self.assertFalse(any(item.code == "resource-invalid" for item in check.issues))
            self.assertNotIn(issue, report.blocking_issues())

    def test_release_blocks_pkg_with_nonstandard_large_zl02_chunks(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            package = root / "DATA" / "unsafe.pkg"
            package.write_bytes(_pkg_with_single_zl02_chunk(bytes(70_000)))

            report = audit_mod(root, profile="release")
            issue = next(
                item
                for item in report.issues
                if item.code == "pkg-zl02-chunk-exceeds-game-compatible-size"
            )

            self.assertEqual(issue.severity, "error")
            self.assertEqual(Path(issue.path), package.resolve())
            self.assertIn("entries=Mods/Frame.gi", issue.evidence or "")
            self.assertIn(issue, report.blocking_issues())

    def test_unknown_format_is_passthrough_but_coverage_is_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            payload = b"unknown-binary\x00\xff"
            (root / "DATA" / "object.cmap").write_bytes(payload)

            report = audit_mod(root)
            check = next(item for item in report.checks if item.name == "unknown-formats")
            self.assertEqual(check.status, "unsupported")
            self.assertFalse(report.coverage_complete)
            self.assertEqual((root / "DATA" / "object.cmap").read_bytes(), payload)

    def test_release_artifact_can_be_explicitly_suppressed(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            backup = root / "ModuleInfo.txt.bak_20260716"
            backup.write_bytes(b"backup")

            blocked = audit_mod(root, profile=AuditProfile.RELEASE)
            issue = next(item for item in blocked.issues if item.code == "release-artifact")
            self.assertFalse(issue.suppressed)
            self.assertIn(issue, blocked.blocking_issues())

            allowed = audit_mod(
                root,
                profile="release",
                allow=("release-artifact:ModuleInfo.txt.bak_*",),
            )
            issue = next(item for item in allowed.issues if item.code == "release-artifact")
            self.assertTrue(issue.suppressed)
            self.assertNotIn(issue, allowed.blocking_issues())
            self.assertEqual(allowed.as_dict()["schema"], "srhd-modkit-audit-v1")

    def test_invalid_standard_signature_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            (root / "DATA" / "broken.png").write_bytes(b"not-a-png")
            report = audit_mod(root)
            self.assertTrue(any(item.code == "invalid-signature" for item in report.issues))

    def test_release_detects_source_binary_dat_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE" / "CFG" / "Main.txt"
            source.parent.mkdir(parents=True)
            source.write_text("Data ^{\n  Value=1\n}\n", encoding="utf-8")
            binary = root / "CFG" / "Main.dat"
            binary.parent.mkdir()
            Toolchain().convert_dat(source, binary)
            source.write_text("Data ^{\n  Value=2\n}\n", encoding="utf-8")

            report = audit_mod(root, profile="release")
            self.assertTrue(
                any(item.code == "dat-source-binary-mismatch" for item in report.issues)
            )

    def test_known_alternative_pkg_is_unsupported_not_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            (root / "DATA" / "alternate.pkg").write_bytes(b"XPKG" + bytes(60))
            report = audit_mod(root, profile="release")
            check = next(item for item in report.checks if item.name == "resource-integrity")
            self.assertEqual(check.status, "unsupported")
            self.assertFalse(check.complete)
            self.assertFalse(any(item.code == "resource-invalid" for item in report.issues))

    def test_broken_text_quest_is_connected_to_unified_audit(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            quest = root / "DATA" / "Quest" / "broken.qmm"
            quest.parent.mkdir(parents=True)
            quest.write_bytes(b"not-a-qmm")

            report = audit_mod(root, profile="release")
            check = next(item for item in report.checks if item.name == "text-quests")
            self.assertEqual(check.status, "issues")
            self.assertTrue(any(item.code == "quest-invalid" for item in check.issues))

    def test_python_sources_are_known_and_syntax_checked_without_execution(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            source = root / "SOURCE" / "Tools" / "broken.py"
            source.parent.mkdir(parents=True)
            source.write_text("def broken(:\n    pass\n", encoding="utf-8")

            report = audit_mod(root, profile="release")
            unknown = next(item for item in report.checks if item.name == "unknown-formats")
            python = next(item for item in report.checks if item.name == "python-sources")
            self.assertEqual(unknown.status, "passed")
            self.assertEqual(python.status, "issues")
            self.assertTrue(any(item.code == "python-syntax-invalid" for item in python.issues))

    def test_release_audits_quest_card_pqi_metadata_and_unused_assets(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "AuditFixture"
            _mod(root)
            quest = root / "DATA" / "Quest" / "Rus" / "Fixture.qmm"
            quest.parent.mkdir(parents=True)
            quest.write_bytes(write_qmm(_quest()))
            pqi = root / "DATA" / "PQI"
            pqi.mkdir()
            (pqi / "USED.jpg").write_bytes(_jpeg())
            (pqi / "UNUSED.jpg").write_bytes(_jpeg())

            source_cfg = root / "SOURCE" / "CFG"
            source_cfg.mkdir(parents=True)
            cache_source = source_cfg / "CacheData.txt"
            cache_source.write_text(
                "Bm ^{\n"
                "  PQI ^{\n"
                "    USED=Mods\\OtherMods\\AuditFixture\\DATA\\PQI\\USED.jpg\n"
                "    UNUSED=Mods\\OtherMods\\AuditFixture\\DATA\\PQI\\UNUSED.jpg\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            cache = root / "CFG" / "CacheData.dat"
            cache.parent.mkdir()
            Toolchain().convert_dat(cache_source, cache)

            lang_source = source_cfg / "Lang_Rus.txt"
            lang_source.write_text(
                "PlanetQuest ~{\n"
                "  ItemForPlanetQuest ~{\n    937=none\n  }\n"
                "  List ~{\n"
                "    937 ^{\n"
                "      Dif=55\n      Image=Bm.PQI.USED\n      Length=4\n      Name=Fixture\n"
                "    }\n"
                "  }\n"
                "  PlanetQuest ~{\n"
                "    937=Mods\\OtherMods\\AuditFixture\\DATA\\Quest\\Rus\\Fixture.qmm\n"
                "  }\n"
                "  StartText ~{\n    937=Start\n  }\n"
                "}\n",
                encoding="utf-8",
            )
            lang = root / "CFG" / "Rus" / "Lang.dat"
            lang.parent.mkdir()
            Toolchain().convert_dat(lang_source, lang)

            report = audit_mod(root, profile="release")
            cards = next(item for item in report.checks if item.name == "quest-cards")
            media = next(item for item in report.checks if item.name == "quest-media")
            self.assertEqual(cards.details["cards"][0]["hourglasses_expected"], 4)
            self.assertEqual(cards.details["cards"][0]["hardness"], 60)
            unused = [item for item in media.issues if item.code == "quest-pqi-asset-unused"]
            self.assertEqual([Path(item.path).name for item in unused], ["UNUSED.jpg"])
            self.assertFalse(
                any(item.code.startswith("quest-pqi-image-") for item in media.issues)
            )


if __name__ == "__main__":
    unittest.main()
