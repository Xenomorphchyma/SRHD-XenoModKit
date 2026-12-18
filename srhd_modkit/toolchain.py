from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterable

from .blockpar import (
    load_blockpar,
)
from .executable_version import detect_executable_version
from .files import iter_files, sha256_file
from .formats import inspect_file
from .hidden_process import run_on_hidden_desktop
from .image_codec import read_gi, read_png, write_gi, write_png
from .legacy_manifest import ensure_legacy_codepage_executable, legacy_codepage_identity
from .runtime_lint import (
    lint_rson_runtime,
)
from .safe_io import atomic_write_bytes, publish_files_transactionally
from .toolchain_compile import ScriptCompiler
from .toolchain_rsm import RsmWorkflow
from .toolchain_scr import ScrRecovery
from .toolchain_support import (
    _DECOMPILE_CANONICALIZATION_SENSITIVE_RUNTIME_CODES as _DECOMPILE_CANONICALIZATION_SENSITIVE_RUNTIME_CODES,
)
from .toolchain_support import (
    _DECOMPILE_TRANSACTION_RE as _DECOMPILE_TRANSACTION_RE,
)
from .toolchain_support import (
    _RSCRIPT410_SHUTDOWN_ASSERT as _RSCRIPT410_SHUTDOWN_ASSERT,
)
from .toolchain_support import (
    _RSCRIPT_LANG_PLACEHOLDER_RE as _RSCRIPT_LANG_PLACEHOLDER_RE,
)
from .toolchain_support import (
    _SCRIPT_CT_KEY_RE as _SCRIPT_CT_KEY_RE,
)
from .toolchain_support import (
    _SCRIPT_LANG_CODE_STUB_RE as _SCRIPT_LANG_CODE_STUB_RE,
)
from .toolchain_support import (
    _STAGED_NAME as _STAGED_NAME,
)
from .toolchain_support import (
    _STAGED_ORPHAN_SECONDS as _STAGED_ORPHAN_SECONDS,
)
from .toolchain_support import (
    EMPTY_RSCRIPT_LANG_DAT as EMPTY_RSCRIPT_LANG_DAT,
)
from .toolchain_support import (
    MIN_RSCRIPT_ADAPTIVE_TIMEOUT as MIN_RSCRIPT_ADAPTIVE_TIMEOUT,
)
from .toolchain_support import (
    ConversionItem as ConversionItem,
)
from .toolchain_support import (
    ConversionRecommendation as ConversionRecommendation,
)
from .toolchain_support import (
    ExternalProcessExitFailure as ExternalProcessExitFailure,
)
from .toolchain_support import (
    RScriptLangFragment as RScriptLangFragment,
)
from .toolchain_support import (
    RsmBuildFailure as RsmBuildFailure,
)
from .toolchain_support import (
    ScriptBuildFailure as ScriptBuildFailure,
)
from .toolchain_support import (
    Tool as Tool,
)
from .toolchain_support import (
    _blockpar_inline_comment_risk as _blockpar_inline_comment_risk,
)
from .toolchain_support import (
    _cleanup_stale_decompile_transactions as _cleanup_stale_decompile_transactions,
)
from .toolchain_support import (
    _decompiled_runtime_issue as _decompiled_runtime_issue,
)
from .toolchain_support import (
    _dialog_language_key_rows as _dialog_language_key_rows,
)
from .toolchain_support import (
    _items_useless_destination as _items_useless_destination,
)
from .toolchain_support import (
    _iter_string_values as _iter_string_values,
)
from .toolchain_support import (
    _path_is_link_or_junction as _path_is_link_or_junction,
)
from .toolchain_support import (
    _project_graph_sha256 as _project_graph_sha256,
)
from .toolchain_support import (
    _project_script_language_keys as _project_script_language_keys,
)
from .toolchain_support import (
    _reject_invalid_rscript_lang_fragment as _reject_invalid_rscript_lang_fragment,
)
from .toolchain_support import (
    _replace_cross_device_safe as _replace_cross_device_safe,
)
from .toolchain_support import (
    _require_external_success as _require_external_success,
)
from .toolchain_support import (
    _rscript_failure_diagnostic as _rscript_failure_diagnostic,
)
from .toolchain_support import (
    _rscript_timeout_policy as _rscript_timeout_policy,
)
from .toolchain_support import (
    _sweep_orphaned_staging as _sweep_orphaned_staging,
)
from .toolchain_support import (
    _tree_contains_links as _tree_contains_links,
)
from .toolchain_support import (
    inspect_rscript_lang_fragment as inspect_rscript_lang_fragment,
)
from .toolchain_support import (
    is_empty_rscript_lang_dat as is_empty_rscript_lang_dat,
)


class Toolchain(ScriptCompiler, ScrRecovery, RsmWorkflow):
    @staticmethod
    def _execute_tool(*args, **kwargs):
        return run_on_hidden_desktop(*args, **kwargs)

    @staticmethod
    def _lint_runtime(*args, **kwargs):
        return lint_rson_runtime(*args, **kwargs)


    def __init__(self, tools_root: str | Path | None = None):
        if tools_root is None:
            tools_root = Path(__file__).resolve().parents[2]
        self.tools_root = Path(tools_root).resolve()
        blockpar_root = self.tools_root / "BlockParEditor"
        blockpar_original = blockpar_root / "BlockParEditor.exe"
        blockpar_codec = blockpar_root / "BlockParEditor.Legacy.exe"
        self._blockpar_original = blockpar_original
        self._blockpar_codec = blockpar_codec
        self.blockpar_version = detect_executable_version(blockpar_original)
        self._blockpar_requires_legacy = blockpar_original.is_file() and not (
            self.blockpar_version is not None
            and self.blockpar_version.at_least(2, 0)
        )
        blockpar_path = (
            blockpar_original
            if blockpar_original.is_file()
            else blockpar_codec
        )
        rscript_path = self.tools_root / "RScript" / "RScript.exe"
        self.rscript_version = detect_executable_version(rscript_path)
        rscript410_path = self.tools_root / "RScript410" / "RScript.exe"
        self.rscript410_version = detect_executable_version(rscript410_path)
        rscript_label = self._rscript_version_label()
        blockpar_label = self._blockpar_version_label()
        self.tools = {
            "blockpar": Tool(
                "blockpar",
                blockpar_path,
                (
                    f"DAT/BlockPar {blockpar_label} без GUI"
                    + (
                        " с нативной Unicode-поддержкой"
                        if self.blockpar_version is not None
                        and self.blockpar_version.at_least(2, 0)
                        else " с локальной CP1251-совместимостью"
                    )
                ),
                True,
                blockpar_label,
                (
                    "native-unicode"
                    if self.blockpar_version is not None
                    and self.blockpar_version.at_least(2, 0)
                    else "legacy-cp1251"
                ),
            ),
            "reseditor": Tool(
                "reseditor",
                self.tools_root / "ResEditor" / "ResEditor_hai128.exe",
                "Редактирование GAI, HAI, PKG и ресурсов",
                False,
            ),
            "rscript": Tool(
                "rscript",
                rscript_path,
                (
                    "Headless-проверка, декомпиляция и компиляция "
                    f"RSON/SCR через RScript {rscript_label}"
                ),
                True,
                rscript_label,
                self._rscript_cli_profile(),
            ),
            "rsmc": Tool(
                "rsmc",
                self.tools_root / "RSMCompiler" / "rsmc.exe",
                "Консольная сборка модульных RSM-проектов в SCR",
                True,
                None,
                "rsm-build",
            ),
            "rscript410": Tool(
                "rscript410",
                rscript410_path,
                "Необязательный legacy-конвертер RSON/SVR через RScript 4.10f",
                True,
                (
                    f"{self.rscript410_version.major}.{self.rscript410_version.minor}f"
                    if self.rscript410_version is not None
                    else None
                ),
                "legacy-svr-convert",
            ),
            "shipviewer": Tool(
                "shipviewer",
                self.tools_root / "ShipViewer" / "RShip.exe",
                "Просмотр кораблей и связанных ресурсов",
                False,
            ),
        }

    def status(self) -> list[dict[str, Any]]:
        return [tool.as_dict() for tool in self.tools.values()]

    def fingerprint(self, name: str) -> dict[str, Any]:
        """Return the effective cache identity without materializing lazy tools."""

        tool = self.tools[name]
        if name == "blockpar" and self._blockpar_requires_legacy:
            identity = legacy_codepage_identity(self._blockpar_original, self._blockpar_codec)
            return {
                "name": name,
                "path": identity["path"],
                "version": tool.version,
                "compatibility": tool.compatibility,
                "sha256": identity["sha256"],
                "fingerprint_kind": "derived-legacy-codepage-v1",
                "source_path": identity["source_path"],
                "source_sha256": identity["source_sha256"],
                "manifest_sha256": identity["manifest_sha256"],
            }
        if not tool.path.is_file():
            raise FileNotFoundError(f"Инструмент не найден: {tool.path}")
        return {
            "name": name,
            "path": str(tool.path),
            "version": tool.version,
            "compatibility": tool.compatibility,
            "sha256": sha256_file(tool.path),
            "fingerprint_kind": "executable-sha256",
        }

    def require(self, name: str) -> Tool:
        if name == "blockpar" and self._blockpar_requires_legacy:
            ensure_legacy_codepage_executable(self._blockpar_original, self._blockpar_codec)
            current = self.tools[name]
            self.tools[name] = Tool(
                current.name,
                self._blockpar_codec,
                current.purpose,
                current.automatic,
                current.version,
                current.compatibility,
            )
        tool = self.tools[name]
        if not tool.path.is_file():
            raise FileNotFoundError(f"Инструмент не найден: {tool.path}")
        return tool

    @staticmethod
    def _collect(inputs: Iterable[str | Path], extension: str) -> list[tuple[Path, Path]]:
        result: list[tuple[Path, Path]] = []
        for raw in inputs:
            raw_path = Path(raw).absolute()
            if raw_path.is_symlink() or bool(getattr(raw_path, "is_junction", lambda: False)()):
                raise ValueError(f"Входной ресурс не должен быть ссылкой или junction: {raw_path}")
            path = raw_path.resolve()
            if path.is_file():
                if path.suffix.casefold() != extension:
                    raise ValueError(f"Ожидался файл {extension}: {path}")
                result.append((path, Path(path.name)))
            elif path.is_dir():
                matches = sorted(
                    (item for item in iter_files(path) if item.suffix.casefold() == extension),
                    key=lambda item: item.relative_to(path).as_posix().casefold(),
                )
                result.extend((item, item.relative_to(path)) for item in matches)
            else:
                raise FileNotFoundError(path)
        if not result:
            raise ValueError(f"Не найдено файлов {extension}")
        return result

    def convert(
        self,
        inputs: Iterable[str | Path],
        output_dir: str | Path,
        *,
        direction: str,
        gi_mode: str = "0_32",
        overwrite: bool = False,
    ) -> list[ConversionItem]:
        if direction not in {"gi-png", "png-gi"}:
            raise ValueError(f"Неизвестное направление: {direction}")
        if gi_mode not in {"0_32", "0_16", "2"}:
            raise ValueError("Режим GI должен быть 0_32, 0_16 или 2")
        source_ext, target_ext = (".gi", ".png") if direction == "gi-png" else (".png", ".gi")
        sources = self._collect(inputs, source_ext)
        output_dir = Path(output_dir).resolve()
        destinations = [(source, output_dir / relative.with_suffix(target_ext)) for source, relative in sources]
        normalized = [os.path.normcase(str(destination)) for _, destination in destinations]
        if len(normalized) != len(set(normalized)):
            raise FileExistsError("Несколько входных файлов дают один и тот же путь результата")
        existing = [destination for _, destination in destinations if destination.exists()]
        if existing and not overwrite:
            preview = ", ".join(str(path) for path in existing[:3])
            raise FileExistsError(f"Результат уже существует (используйте --overwrite): {preview}")

        output_dir.parent.mkdir(parents=True, exist_ok=True)
        converted: list[ConversionItem] = []
        with tempfile.TemporaryDirectory(prefix=".srhd-convert-", dir=output_dir.parent) as temp_name:
            stage_root = Path(temp_name)
            staged: list[tuple[Path, Path, Path]] = []
            for source, destination in destinations:
                relative = destination.relative_to(output_dir)
                stage_dir = (stage_root / relative.parent)
                stage_dir.mkdir(parents=True, exist_ok=True)
                stage_file = stage_dir / source.with_suffix(target_ext).name
                try:
                    if direction == "gi-png":
                        source_image = read_gi(source)
                        write_png(source_image, stage_file)
                        if read_png(stage_file) != source_image:
                            raise RuntimeError("PNG не прошёл пиксельную обратную проверку")
                    else:
                        source_image = read_png(source)
                        write_gi(source_image, stage_file, gi_mode)
                        rebuilt = read_gi(stage_file)
                        if (rebuilt.width, rebuilt.height) != (source_image.width, source_image.height):
                            raise RuntimeError("GI изменил размер изображения при обратной проверке")
                        if gi_mode == "0_32" and rebuilt != source_image:
                            raise RuntimeError("GI 0_32 не прошёл пиксельную обратную проверку")
                except Exception as exc:
                    raise RuntimeError(f"Нативный GI/PNG-кодек не обработал {source}: {exc}") from exc
                inspected = inspect_file(stage_file)
                if inspected["signature_valid"] is False:
                    raise RuntimeError(f"Неверная сигнатура результата: {stage_file}")
                staged.append((source, destination, stage_file))

            # Commit only after the entire batch has converted and validated.
            publish_files_transactionally(
                (stage_file, destination)
                for _source, destination, stage_file in staged
            )
            for source, destination, stage_file in staged:
                recommendations: tuple[ConversionRecommendation, ...] = ()
                if (
                    direction == "png-gi"
                    and gi_mode != "2"
                    and _items_useless_destination(destination)
                ):
                    recommendations = (
                        ConversionRecommendation(
                            "gi-items-useless-mode-2-recommended",
                            "Для предметной иконки в DATA\\ItemsUseless рекомендуется "
                            "--mode 2: штатная трёхслойная упаковка лучше совместима "
                            "с уменьшенными карточками интерфейса. Выбранный режим "
                            f"{gi_mode} сохранён; редкие форматы не запрещены.",
                        ),
                    )
                converted.append(
                    ConversionItem(
                        source=source,
                        destination=destination,
                        source_sha256=sha256_file(source),
                        destination_sha256=sha256_file(destination),
                        destination_size=destination.stat().st_size,
                        recommendations=recommendations,
                    )
                )
        return converted

    def open_editor(self, path: str | Path, *, allow_gui: bool = False) -> dict[str, str]:
        if not allow_gui or os.environ.get("SRHD_MODKIT_ALLOW_GUI") != "1":
            raise PermissionError(
                "GUI отключён. Для осознанного ручного запуска нужны одновременно "
                "--allow-gui и SRHD_MODKIT_ALLOW_GUI=1"
            )
        path = Path(path).resolve()
        if not path.is_file():
            raise FileNotFoundError(path)
        extension = path.suffix.casefold()
        tool_name = {
            ".dat": "blockpar",
            ".gai": "reseditor",
            ".hai": "reseditor",
            ".pkg": "reseditor",
            ".gi": "reseditor",
            ".scr": "rscript",
        }.get(extension)
        if tool_name is None:
            raise ValueError(f"Для {extension or 'файла без расширения'} штатный редактор не назначен")
        tool = self.require(tool_name)
        subprocess.Popen([str(tool.path), str(path)], cwd=tool.path.parent)
        note = None
        if extension == ".dat":
            note = "Если файл не открылся автоматически: нажмите Open dat, затем раскрывайте блоки стрелкой слева."
        return {"file": str(path), "tool": tool.name, "executable": str(tool.path), "note": note}

    def convert_dat(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        overwrite: bool = False,
        verify: bool = True,
    ) -> dict[str, Any]:
        source = Path(source).resolve()
        destination = Path(destination).resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        expected = {".dat": ".txt", ".txt": ".dat"}.get(source.suffix.casefold())
        if expected is None or destination.suffix.casefold() != expected:
            raise ValueError("BlockPar конвертируется только DAT -> TXT или TXT -> DAT")
        if destination.exists() and not overwrite:
            raise FileExistsError(f"Результат уже существует: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)

        if source.suffix.casefold() == ".dat" and is_empty_rscript_lang_dat(source):
            atomic_write_bytes(destination, b"")
            return {
                "source": str(source),
                "destination": str(destination),
                "source_sha256": sha256_file(source),
                "destination_sha256": sha256_file(destination),
                "verified": True,
                "format": "rscript-empty-lang-dat",
                "encoding": "utf-16-le-bom",
            }

        tool = self.require("blockpar")

        source_document = load_blockpar(source) if source.suffix.casefold() == ".txt" else None
        if source_document is not None:
            inline_comment = _blockpar_inline_comment_risk(source_document)
            if inline_comment is not None:
                location, value = inline_comment
                raise ValueError(
                    "blockpar-inline-comment-truncation-risk: BlockParEditor 1.9/2.1 "
                    "считает // началом комментария и обрежет значение при TXT -> DAT; "
                    f"{location}={value!r}"
                )
        with tempfile.TemporaryDirectory(prefix=".srhd-dat-", dir=destination.parent) as temp_name:
            temp = Path(temp_name)
            staged_source = temp / source.name
            staged_destination = temp / destination.name
            if source_document is not None:
                # BlockPar 2.1 is Unicode-native and must receive Unicode text;
                # feeding it the legacy CP1251 transport changes Russian values.
                # BlockPar 1.9 remains on the isolated CP1251 compatibility EXE.
                # In both cases the game-facing payload is still limited to
                # Windows-1251, so reject unrepresentable glyphs first.
                transport_encoding = (
                    "utf-8"
                    if self.blockpar_version is not None
                    and self.blockpar_version.at_least(2, 0)
                    else "cp1251"
                )
                game_text = source_document.to_text(include_raw=False)
                try:
                    game_text.encode("cp1251")
                except UnicodeEncodeError as exc:
                    bad = game_text[exc.start : max(exc.end, exc.start + 1)]
                    raise ValueError(
                        "BlockPar-текст нельзя передать игре как Windows-1251: "
                        f"{bad!r} (U+{ord(bad[0]):04X})"
                    ) from exc
                try:
                    source_document.save(
                        staged_source,
                        encoding=transport_encoding,
                        include_raw=False,
                        bom=False,
                    )
                except UnicodeEncodeError as exc:
                    bad = game_text[exc.start : max(exc.end, exc.start + 1)]
                    raise ValueError(
                        "BlockPar-текст нельзя передать игре как Windows-1251: "
                        f"{bad!r} (U+{ord(bad[0]):04X})"
                    ) from exc
            else:
                shutil.copy2(source, staged_source)

            completed = run_on_hidden_desktop(
                tool.path,
                ["--cli", "--convert", str(staged_source), str(staged_destination)],
                cwd=tool.path.parent,
                expected_outputs=[staged_destination],
                timeout=30,
                settle_seconds=0.5,
                abort_window_patterns=("Run-time error", "Runtime error", "Overflow"),
            )
            _require_external_success(completed, "BlockParEditor convert")
            if not staged_destination.is_file():
                raise RuntimeError(f"BlockParEditor CLI не создал результат (код {completed.exit_code})")

            verified = False
            if source.suffix.casefold() == ".dat":
                load_blockpar(staged_destination)
                verified = True
            elif verify:
                check_txt = temp / f"{destination.stem}.verified.txt"
                check = run_on_hidden_desktop(
                    tool.path,
                    ["--cli", "--convert", str(staged_destination), str(check_txt)],
                    cwd=tool.path.parent,
                    expected_outputs=[check_txt],
                    timeout=30,
                    settle_seconds=0.5,
                    abort_window_patterns=("Run-time error", "Runtime error", "Overflow"),
                )
                _require_external_success(check, "BlockParEditor round-trip")
                if not check_txt.is_file():
                    raise RuntimeError("Не удалось проверить собранный DAT обратной конвертацией")
                if load_blockpar(check_txt).canonical_semantic() != source_document.canonical_semantic():
                    raise RuntimeError("Собранный DAT не совпал с исходным деревом BlockPar")
                verified = True
            os.replace(staged_destination, destination)

        return {
            "source": str(source),
            "destination": str(destination),
            "source_sha256": sha256_file(source),
            "destination_sha256": sha256_file(destination),
            "verified": verified,
        }
