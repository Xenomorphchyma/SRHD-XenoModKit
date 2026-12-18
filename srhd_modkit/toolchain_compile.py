from __future__ import annotations

import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

from .blockpar import (
    BlockParDocument,
    BlockParNode,
    BlockParParameter,
    load_blockpar,
    parse_blockpar,
)
from .diagnostics import runtime_issue_rows
from .files import sha256_file
from .safe_io import publish_files_transactionally
from .scripts import inspect_scr, load_rson
from .toolchain_support import (
    _SCRIPT_CT_KEY_RE,
    _SCRIPT_LANG_CODE_STUB_RE,
    ExternalProcessExitFailure,
    RScriptLangFragment,
    ScriptBuildFailure,
    Tool,
    _project_script_language_keys,
    _reject_invalid_rscript_lang_fragment,
    _replace_cross_device_safe,
    _require_external_success,
    _rscript_failure_diagnostic,
    _rscript_timeout_policy,
    inspect_rscript_lang_fragment,
)


class ScriptCompiler:
    def _compile_rson_with_rscript(
        self,
        source: Path,
        scr_output: Path,
        lang_output: Path,
        *,
        timeout: float | None = None,
    ) -> tuple[Any, dict[str, Any], dict[str, Any]]:
        """Run the RScript compiler after callers perform their own policy checks."""

        tool, cli_profile = self._require_supported_rscript("compile")
        timeout_seconds, timeout_policy = _rscript_timeout_policy(source, "compile", timeout)
        scr_output.parent.mkdir(parents=True, exist_ok=True)
        lang_output.parent.mkdir(parents=True, exist_ok=True)
        common_parent = scr_output.parent
        with tempfile.TemporaryDirectory(prefix=".srhd-script-", dir=common_parent) as temp_name:
            temp = Path(temp_name)
            staged_source = temp / source.name
            staged_scr = temp / scr_output.name
            staged_lang = temp / lang_output.name
            shutil.copy2(source, staged_source)
            process_result = None
            compiler_started = time.monotonic()
            try:
                arguments = (
                    [
                        "--cli",
                        "-b",
                        str(staged_source),
                        str(staged_scr),
                        str(staged_lang),
                        "--full",
                    ]
                    if cli_profile == "modern-cli"
                    else [
                        "--cli",
                        "--build",
                        "--full",
                        str(staged_source),
                        str(staged_scr),
                        str(staged_lang),
                    ]
                )
                process_result = self._execute_tool(
                    tool.path,
                    arguments,
                    cwd=tool.path.parent,
                    timeout=timeout_seconds,
                    expected_outputs=[staged_scr, staged_lang],
                    progress_timeout=timeout_policy["progress_seconds"],
                    abort_window_patterns=("Run-time error", "Runtime error", "Error", "Ошибка"),
                )
                _require_external_success(process_result, "RScript compile")
                if not staged_scr.is_file():
                    raise RuntimeError(
                        f"RScript CLI не создал SCR (код {process_result.exit_code})"
                    )
                if not staged_lang.is_file():
                    raise RuntimeError(
                        "RScript CLI не создал языковой фрагмент "
                        f"(код {process_result.exit_code})"
                    )
                lang_fragment = inspect_rscript_lang_fragment(staged_lang)
                _reject_invalid_rscript_lang_fragment(lang_fragment)
                scr_info = inspect_scr(staged_scr)
                if not scr_info["supported_version"]:
                    raise RuntimeError(
                        f"RScript создал SCR неподдерживаемой версии {scr_info['version']}"
                    )
                scr_info["lang_fragment"] = lang_fragment.as_dict()
                _replace_cross_device_safe(staged_scr, scr_output)
                _replace_cross_device_safe(staged_lang, lang_output)
            except Exception as exc:
                if isinstance(exc, ExternalProcessExitFailure):
                    diagnostic = {
                        "code": "rscript-build-exit-code",
                        "message": str(exc),
                        "exit_code": exc.exit_code,
                        "forced_after_outputs": False,
                    }
                else:
                    diagnostic = _rscript_failure_diagnostic(exc, operation="compile")
                if diagnostic is None:
                    if isinstance(exc, TimeoutError):
                        code = "rscript-build-timeout"
                    elif not staged_scr.is_file():
                        code = "rscript-build-output-missing"
                    else:
                        code = "rscript-build-output-invalid"
                    diagnostic = {"code": code, "message": str(exc)}
                process_failure = (
                    exc.as_dict()
                    if callable(getattr(exc, "as_dict", None))
                    else None
                )
                if process_failure is not None:
                    diagnostic["process"] = process_failure
                elapsed = (
                    getattr(process_result, "elapsed_seconds", None)
                    if process_result is not None
                    else getattr(
                        exc,
                        "elapsed_seconds",
                        time.monotonic() - compiler_started,
                    )
                )
                if elapsed is None:
                    elapsed = time.monotonic() - compiler_started
                report = {
                    "schema": "srhd-modkit-script-build-v1",
                    "status": "failed",
                    "source": str(source),
                    "source_sha256": sha256_file(source),
                    "preflight_passed": True,
                    "compiler_started": True,
                    "compiler_output_created": staged_scr.is_file(),
                    "language_output_created": staged_lang.is_file(),
                    "published_outputs": False,
                    "compiler": {
                        "name": "RScript",
                        "version": self._rscript_version_label(),
                        "cli_profile": cli_profile,
                        "executable": str(tool.path),
                        "exit_code": (
                            getattr(process_result, "exit_code", None)
                            if process_result is not None
                            else getattr(exc, "exit_code", None)
                        ),
                        "seconds": round(float(elapsed), 3),
                        "progress_updates": (
                            getattr(process_result, "progress_updates", None)
                            if process_result is not None
                            else getattr(exc, "progress_updates", None)
                        ),
                        "last_progress_seconds": (
                            round(
                                float(
                                    getattr(
                                        process_result,
                                        "last_progress_seconds",
                                        0.0,
                                    )
                                    or 0.0
                                ),
                                3,
                            )
                            if process_result is not None
                            else round(
                                float(getattr(exc, "last_progress_seconds", 0.0) or 0.0),
                                3,
                            )
                        ),
                        "timeout": timeout_policy,
                    },
                    "failure": diagnostic,
                }
                raise ScriptBuildFailure(str(exc), report) from exc
        return process_result, scr_info, timeout_policy

    def _load_script_lang_base(
        self,
        source: Path,
        workspace: Path,
    ) -> tuple[BlockParDocument, Path]:
        if not source.is_file():
            raise FileNotFoundError(source)
        if source.suffix.casefold() == ".txt":
            return load_blockpar(source), source
        if source.suffix.casefold() != ".dat":
            raise ValueError("Базовый язык должен быть BlockPar TXT или Lang.dat")
        decoded = workspace / "lang-base.decoded.txt"
        self.convert_dat(source, decoded)
        return load_blockpar(decoded), decoded

    @staticmethod
    def _script_lang_node(document: BlockParDocument, script_name: str) -> BlockParNode:
        try:
            return document.find_node(f"Script/{script_name}")
        except KeyError as exc:
            raise ValueError(
                f"Базовый язык не содержит узел Script/{script_name}"
            ) from exc

    def _prepare_script_lang_dat(
        self,
        project: Any,
        fragment: RScriptLangFragment,
        destination: Path,
        workspace: Path,
        *,
        base: Path | None,
    ) -> dict[str, Any]:
        """Create or preserve a verified game Lang.dat in staging."""

        script_name = str(project.summary().get("name", "")).strip()
        if not script_name or re.search(r"[\\/\r\n{}]", script_name):
            raise ValueError(f"Некорректное имя скрипта для Lang.dat: {script_name!r}")

        base_document: BlockParDocument | None = None
        base_source: Path | None = None
        if base is not None:
            base_document, base_source = self._load_script_lang_base(base, workspace)

        if fragment.status == "invalid":
            preview = ", ".join(fragment.invalid_text_keys[:12])
            suffix = "…" if len(fragment.invalid_text_keys) > 12 else ""
            raise ValueError(
                "RScript создал языковой фрагмент с повреждённым или не совместимым "
                f"с CP1251 текстом в ключах {preview}{suffix}; игровой Lang.dat не создан"
            )

        if fragment.status == "incomplete":
            if base_document is None or base is None:
                raise ValueError(
                    "RScript создал неполный языковой фрагмент с CT/code-заглушками. "
                    "Для игрового Lang.dat передайте --lang-base с проверенным прежним "
                    "Lang.dat/TXT либо сначала восстановите RSON с импортом диалогов"
                )
            node = self._script_lang_node(base_document, script_name)
            available = {parameter.key for parameter in node.parameters}
            required = _project_script_language_keys(project, script_name)
            required.update(
                key
                for key, value in fragment.entries
                if _SCRIPT_LANG_CODE_STUB_RE.match(value)
                and not _SCRIPT_CT_KEY_RE.search(value)
            )
            missing = sorted(required - available, key=lambda value: int(value))
            if missing:
                preview = ", ".join(missing[:12])
                suffix = "…" if len(missing) > 12 else ""
                raise ValueError(
                    f"Базовый Lang.dat не покрывает Script/{script_name}: "
                    f"отсутствуют ключи {preview}{suffix}"
                )
            code_stubs = sorted(
                (
                    parameter.key
                    for parameter in node.parameters
                    if parameter.key.isdecimal()
                    and _SCRIPT_LANG_CODE_STUB_RE.match(parameter.value)
                ),
                key=int,
            )
            if code_stubs:
                preview = ", ".join(code_stubs[:12])
                suffix = "…" if len(code_stubs) > 12 else ""
                raise ValueError(
                    f"Базовый Lang.dat содержит RScript-код вместо видимого текста "
                    f"в Script/{script_name}: ключи {preview}{suffix}"
                )
            if base.suffix.casefold() == ".dat":
                shutil.copy2(base, destination)
            else:
                self.convert_dat(base_source, destination)
            return {
                "status": "verified",
                "mode": "preserved-base",
                "script_node": f"Script/{script_name}",
                "entries": len(node.parameters),
                "required_keys": len(required),
                "base": str(base),
                "base_sha256": sha256_file(base),
                "reason": "rson-dialog-text-not-imported",
            }

        if fragment.status == "empty":
            if base_document is not None and base is not None:
                # A no-dialog rebuild must not erase unrelated language data.
                if base.suffix.casefold() == ".dat":
                    shutil.copy2(base, destination)
                else:
                    self.convert_dat(base_source, destination)
                return {
                    "status": "verified",
                    "mode": "preserved-base",
                    "script_node": f"Script/{script_name}",
                    "entries": 0,
                    "required_keys": 0,
                    "base": str(base),
                    "base_sha256": sha256_file(base),
                    "reason": "rscript-empty-dialog-fragment",
                }

        required = _project_script_language_keys(project, script_name)
        fragment_keys = {key for key, _value in fragment.entries}
        missing_fragment = sorted(required - fragment_keys, key=lambda value: int(value))
        if missing_fragment:
            preview = ", ".join(missing_fragment[:12])
            suffix = "…" if len(missing_fragment) > 12 else ""
            raise ValueError(
                f"Языковой фрагмент RScript не покрывает Script/{script_name}: "
                f"отсутствуют ключи {preview}{suffix}. Используйте импорт диалогов "
                "или проверенный --lang-base"
            )

        if base_document is None:
            base_document = parse_blockpar(
                f"Script ^{{\r\n    {script_name} ~{{\r\n    }}\r\n}}\r\n",
                encoding="cp1251",
            )
            node = base_document.find_node(f"Script/{script_name}")
            mode = "generated-empty" if fragment.status == "empty" else "generated"
        else:
            try:
                node = base_document.find_node(f"Script/{script_name}")
            except KeyError:
                try:
                    base_document.find_node("Script")
                except KeyError:
                    base_document.ensure_node("Script", operator="^")
                node = base_document.add_node("Script", script_name, operator="~")
            mode = "merged-base"

        node.entries = [
            entry
            for entry in node.entries
            if not isinstance(entry, BlockParParameter) or not entry.key.isdecimal()
        ]
        indent = node.indent + "    "
        node.entries.extend(
            BlockParParameter(key=key, value=value, indent=indent, modified=True)
            for key, value in fragment.entries
        )
        blockpar_source = workspace / "lang.generated.txt"
        base_document.save(
            blockpar_source,
            encoding="cp1251",
            include_raw=False,
            bom=False,
        )
        self.convert_dat(blockpar_source, destination, verify=True)
        return {
            "status": "verified",
            "mode": mode,
            "script_node": f"Script/{script_name}",
            "entries": len(fragment.entries),
            "required_keys": len(required),
            "base": str(base) if base is not None else None,
            "base_sha256": sha256_file(base) if base is not None else None,
            "reason": (
                "script-has-no-exported-dialog-text"
                if fragment.status == "empty"
                else "complete-rscript-dialog-fragment"
            ),
        }

    def _rscript_version_label(self) -> str:
        if self.rscript_version is None:
            return "неизвестной версии"
        return f"{self.rscript_version.major}.{self.rscript_version.minor}f"

    def _blockpar_version_label(self) -> str:
        if self.blockpar_version is None:
            return "неизвестной версии"
        return self.blockpar_version.dotted(components=2)

    def _rscript_cli_profile(self) -> str:
        version = self.rscript_version
        if version is None:
            return "undetected-cli"
        if version.parts[:2] == (4, 15):
            return "modern-cli"
        if version.parts[:2] == (4, 10):
            return "legacy-cli"
        return "unsupported-cli"

    def _require_supported_rscript(self, operation: str) -> tuple[Tool, str]:
        tool = self.require("rscript")
        profile = self._rscript_cli_profile()
        if profile in {"unsupported-cli", "undetected-cli"}:
            raise RuntimeError(
                f"RScript {self._rscript_version_label()} не входит в проверенную "
                "матрицу CLI. Поддерживаются точно 4.10f и 4.15f. "
                "Установите штатную 4.15f либо сохраните 4.10f."
            )
        if operation in {"export-rsm", "cli-decompile"} and profile not in {
            "modern-cli",
        }:
            raise RuntimeError(
                f"Операция {operation} требует RScript 4.15f; обнаружен "
                f"{self._rscript_version_label()}. RScript 4.10f остаётся "
                "поддержан для RSON/SCR-сборки и legacy-декомпиляции."
            )
        return tool, profile

    def compile_rson(
        self,
        source: str | Path,
        scr_output: str | Path,
        lang_output: str | Path,
        *,
        lang_dat_output: str | Path | None = None,
        lang_base: str | Path | None = None,
        overwrite: bool = False,
        timeout: float | None = None,
        check_custom_factions: bool = True,
        allow: Iterable[str] = (),
        allow_root: str | Path | None = None,
    ) -> dict[str, Any]:
        source = Path(source).resolve()
        scr_output = Path(scr_output).resolve()
        requested_lang_output = Path(lang_output).resolve()
        requested_lang_dat = Path(lang_dat_output).resolve() if lang_dat_output is not None else None
        lang_base_path = Path(lang_base).resolve() if lang_base is not None else None
        if requested_lang_output.suffix.casefold() == ".dat":
            if requested_lang_dat is not None and requested_lang_dat != requested_lang_output:
                raise ValueError("Нельзя задать два разных игровых Lang.dat через --lang и --lang-dat")
            requested_lang_dat = requested_lang_output
            fragment_output: Path | None = None
        else:
            fragment_output = requested_lang_output
        if requested_lang_dat is not None and requested_lang_dat.suffix.casefold() != ".dat":
            raise ValueError("Игровой языковой результат --lang-dat должен иметь расширение .dat")
        if lang_base_path is not None and requested_lang_dat is None:
            raise ValueError("--lang-base используется только вместе с игровым --lang-dat")
        if source.suffix.casefold() != ".rson":
            raise ValueError("Компилятор принимает проект .rson")
        if scr_output.suffix.casefold() != ".scr":
            raise ValueError("Результат компиляции RSON должен иметь расширение .scr")
        project = load_rson(source)
        rscript_profile = self._rscript_cli_profile()
        issues = project.validate(rscript_profile=rscript_profile)
        errors = [issue for issue in issues if issue.severity == "error"]
        if errors:
            raise ValueError("RSON не прошёл проверку: " + "; ".join(issue.message for issue in errors[:5]))
        native_root = source.parent
        for candidate in (source.parent, *source.parent.parents[:6]):
            if (candidate / "Native").is_dir():
                native_root = candidate
                break
        runtime_issues = self._lint_runtime(
            project,
            check_custom_factions=check_custom_factions,
            native_root=native_root,
        )
        allow = tuple(allow)
        runtime_rows = runtime_issue_rows(runtime_issues, Path(allow_root) if allow_root else source.parent, allow)
        runtime_errors = [row for row in runtime_rows if row["severity"] == "error" and not row.get("suppressed")]
        if runtime_errors:
            message = "RSON не прошёл runtime-lint: " + "; ".join(
                f"{row['code']}: {row['message']}" for row in runtime_errors[:5]
            )
            raise ScriptBuildFailure(message, {
                "schema": "srhd-modkit-script-build-v1", "status": "failed",
                "source": str(source), "preflight_passed": False,
                "compiler_started": False, "compiler_output_created": False,
                "language_output_created": False, "published_outputs": False,
                "runtime_issues": runtime_rows, "allow": list(allow),
                "failure": {"code": "script-build-runtime-preflight-failed", "message": message},
            })
        destinations = [scr_output]
        if fragment_output is not None:
            destinations.append(fragment_output)
        if requested_lang_dat is not None:
            destinations.append(requested_lang_dat)
        folded_destinations = [str(path).casefold() for path in destinations]
        if len(set(folded_destinations)) != len(folded_destinations):
            raise ValueError("SCR, языковой фрагмент и Lang.dat должны иметь разные пути")
        protected_inputs = {str(source).casefold()}
        if lang_base_path is not None:
            protected_inputs.add(str(lang_base_path).casefold())
        if any(path in protected_inputs for path in folded_destinations):
            raise ValueError("Результаты компиляции не могут перезаписывать RSON или языковую базу")
        existing = [path for path in destinations if path.exists()]
        if existing and not overwrite:
            raise FileExistsError(f"Результат уже существует: {existing[0]}")
        scr_output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".srhd-script-build-",
            dir=scr_output.parent,
        ) as temp_name:
            transaction = Path(temp_name)
            staged_scr = transaction / "compiled.scr"
            staged_fragment = transaction / "compiled.lang.txt"
            process_result, _scr_info, timeout_policy = self._compile_rson_with_rscript(
                source,
                staged_scr,
                staged_fragment,
                timeout=timeout,
            )
            fragment = inspect_rscript_lang_fragment(staged_fragment)
            _reject_invalid_rscript_lang_fragment(fragment)
            fragment_sha256 = sha256_file(staged_fragment)
            forced_output_audit: dict[str, Any] | None = None
            if process_result.forced_after_outputs:
                forced_rson = transaction / "forced-output-audit.rson"
                try:
                    forced_output_audit = self.decompile_scr(
                        staged_scr,
                        forced_rson,
                        overwrite=True,
                        decompile_timeout=timeout,
                        roundtrip_timeout=timeout,
                    )
                except Exception as exc:
                    forced_output_audit = {
                        "schema": "srhd-modkit-decompile-v1",
                        "status": "failed",
                        "verified": False,
                        "operational_failure": True,
                        "error": str(exc),
                    }
                if not forced_output_audit.get("verified"):
                    failure = {
                        "code": "rscript-forced-output-roundtrip-failed",
                        "message": (
                            "RScript был завершён после создания выходов, но SCR не прошёл "
                            "обязательный SCR -> RSON -> SCR round-trip"
                        ),
                        "decompile": forced_output_audit,
                    }
                    raise ScriptBuildFailure(
                        failure["message"],
                        {
                            "schema": "srhd-modkit-script-build-v1",
                            "status": "failed",
                            "source": str(source),
                            "scr": str(scr_output),
                            "lang": str(requested_lang_output),
                            "compiler_started": True,
                            "compiler_output_created": staged_scr.is_file(),
                            "language_output_created": staged_fragment.is_file(),
                            "published_outputs": False,
                            "failure": failure,
                        },
                    )
                recovered_project = load_rson(forced_rson)
                source_summary = project.summary()
                recovered_summary = recovered_project.summary()
                stable_fields = ("file_version", "objects", "links", "code_lines", "types")
                if project.name != recovered_project.name or any(
                    source_summary.get(field) != recovered_summary.get(field)
                    for field in stable_fields
                ):
                    failure = {
                        "code": "rscript-forced-output-structure-mismatch",
                        "message": (
                            "Принудительно завершённый RScript создал SCR, но восстановленный "
                            "граф не совпал с исходным RSON"
                        ),
                        "source_summary": source_summary,
                        "recovered_summary": recovered_summary,
                    }
                    raise ScriptBuildFailure(
                        failure["message"],
                        {
                            "schema": "srhd-modkit-script-build-v1",
                            "status": "failed",
                            "source": str(source),
                            "scr": str(scr_output),
                            "lang": str(requested_lang_output),
                            "compiler_started": True,
                            "compiler_output_created": True,
                            "language_output_created": staged_fragment.is_file(),
                            "published_outputs": False,
                            "failure": failure,
                        },
                    )
                forced_output_audit = {
                    "schema": "srhd-modkit-forced-rscript-output-audit-v1",
                    "status": "verified",
                    "verified": True,
                    "source_version": forced_output_audit.get("source_version"),
                    "objects": recovered_summary.get("objects"),
                    "links": recovered_summary.get("links"),
                    "code_lines": recovered_summary.get("code_lines"),
                    "types": recovered_summary.get("types"),
                    "runtime_issues": forced_output_audit.get("runtime_issues", []),
                    "temporary_outputs_persisted": False,
                }
            game_lang: dict[str, Any] | None = None
            staged_lang_dat: Path | None = None
            if requested_lang_dat is not None:
                staged_lang_dat = transaction / "compiled.lang.dat"
                game_lang = self._prepare_script_lang_dat(
                    project,
                    fragment,
                    staged_lang_dat,
                    transaction,
                    base=lang_base_path,
                )

            # Nothing reaches caller-visible paths until every requested
            # language artifact has been parsed and, for DAT, round-tripped.
            publications: list[tuple[Path, Path]] = [(staged_scr, scr_output)]
            if fragment_output is not None:
                fragment_output.parent.mkdir(parents=True, exist_ok=True)
                publications.append((staged_fragment, fragment_output))
            if requested_lang_dat is not None and staged_lang_dat is not None:
                requested_lang_dat.parent.mkdir(parents=True, exist_ok=True)
                publications.append((staged_lang_dat, requested_lang_dat))
            publish_files_transactionally(publications)

        fragment_result = fragment.as_dict()
        fragment_result["path"] = str(fragment_output) if fragment_output is not None else None
        fragment_result["sha256"] = fragment_sha256
        if game_lang is not None and requested_lang_dat is not None:
            game_lang["path"] = str(requested_lang_dat)
            game_lang["sha256"] = sha256_file(requested_lang_dat)
            game_lang["size"] = requested_lang_dat.stat().st_size
        legacy_lang = fragment_output or requested_lang_dat
        assert legacy_lang is not None
        language_warnings: list[dict[str, Any]] = []
        if (
            requested_lang_dat is not None
            and [part.casefold() for part in requested_lang_dat.parts[-3:]]
            == ["data", "script", "lang.dat"]
            and fragment.entries
        ):
            language_warnings.append(
                {
                    "severity": "warning",
                    "code": "rscript-lang-dat-nonruntime-path",
                    "message": (
                        "DATA/Script/Lang.dat пригоден как артефакт сборки или "
                        "импорта RScript, но не доказывает загрузку текста игрой. "
                        "Для статических TDialogAnswer опубликуйте проверенные "
                        "ключи Script/<имя>/<номер> в CFG/<язык>/Lang.dat"
                    ),
                    "path": str(requested_lang_dat),
                }
            )
        if fragment.status == "incomplete":
            language_warnings.append(
                {
                    "severity": "warning",
                    "code": "rscript-lang-fragment-incomplete",
                    "message": (
                        "RSON не содержит импортированный текст части диалогов: RScript "
                        "вывел CT/code-заглушки. SCR собран, но языковой фрагмент нельзя "
                        "превращать в игровой Lang.dat без проверенной базы"
                    ),
                    "placeholder_keys": list(fragment.placeholder_keys),
                    "empty_keys": list(fragment.empty_keys),
                }
            )
        return {
            "schema": "srhd-modkit-script-build-v1",
            "status": "passed",
            "source": str(source),
            "scr": str(scr_output),
            "lang": str(legacy_lang),
            "scr_size": scr_output.stat().st_size,
            "scr_sha256": sha256_file(scr_output),
            "lang_sha256": sha256_file(legacy_lang),
            "language": {
                "fragment": fragment_result,
                "game_dat": game_lang,
                "warnings": language_warnings,
            },
            "compiler": {
                "name": "RScript",
                "version": self._rscript_version_label(),
                "cli_profile": self._rscript_cli_profile(),
                "executable": str(self.tools["rscript"].path),
            },
            "compiler_exit_code": process_result.exit_code,
            "preflight_passed": True,
            "compiler_started": True,
            "compiler_output_created": True,
            "language_output_created": True,
            "published_outputs": True,
            "compiler_was_waiting_after_output": process_result.forced_after_outputs,
            "compiler_seconds": round(process_result.elapsed_seconds, 3),
            "compiler_queue_seconds": round(getattr(process_result, "queue_seconds", 0.0), 3),
            "compiler_progress_updates": getattr(process_result, "progress_updates", 0),
            "compiler_last_progress_seconds": round(
                getattr(process_result, "last_progress_seconds", 0.0), 3
            ),
            "compiler_timeout": timeout_policy,
            "forced_output_audit": forced_output_audit,
            "runtime_issues": runtime_rows,
            "allow": list(allow),
            "runtime_warnings": [
                issue.as_dict() for issue in runtime_issues if issue.severity == "warning"
            ],
        }
