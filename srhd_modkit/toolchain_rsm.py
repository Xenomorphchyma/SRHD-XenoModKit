from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from .blockpar import (
    BlockParDocument,
    load_blockpar,
    parse_blockpar,
)
from .files import sha256_file
from .game_text import lint_blockpar_display_text, lint_game_text
from .hidden_process import HiddenProcessTimeout
from .rsm import RsmProject, inspect_rsm_project
from .safe_io import publish_files_transactionally
from .script_artifacts import lint_script_dialog_language
from .scripts import inspect_scr, load_rson
from .textio import read_text
from .toolchain_support import (
    _RSCRIPT410_SHUTDOWN_ASSERT,
    RsmBuildFailure,
    _replace_cross_device_safe,
    _require_external_success,
    _rscript_timeout_policy,
    _sweep_orphaned_staging,
)


class RsmWorkflow:
    def export_rsm(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        split: bool = False,
        overwrite: bool = False,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Export a validated RSON project through RScript 4.15f's CLI."""

        source = Path(source).resolve()
        destination = Path(destination).resolve()
        if source.suffix.casefold() != ".rson" or not source.is_file():
            raise ValueError("Экспорт в RSM принимает существующий файл .rson")
        errors = [
            issue
            for issue in load_rson(source).validate(
                rscript_profile=self._rscript_cli_profile()
            )
            if issue.severity == "error"
        ]
        if errors:
            raise ValueError(f"RSON не прошёл проверку: {errors[0].message}")
        if not split and destination.suffix.casefold() != ".rsm":
            raise ValueError("Одиночный RSM должен иметь расширение .rsm")
        if destination.exists() and not overwrite:
            raise FileExistsError(f"Результат уже существует: {destination}")
        tool, _profile = self._require_supported_rscript("export-rsm")
        timeout_seconds, timeout_policy = _rscript_timeout_policy(source, "export-rsm", timeout)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".srhd-rsm-export-", dir=destination.parent
        ) as temp_name:
            temp = Path(temp_name)
            staged_argument = temp / "project.rsm"
            arguments = ["--cli", "-x", str(source), str(staged_argument)]
            if split:
                arguments.append("--split")
            expected = [] if split else [staged_argument]
            process = self._execute_tool(
                tool.path,
                arguments,
                cwd=tool.path.parent,
                expected_outputs=expected,
                timeout=timeout_seconds,
                progress_timeout=timeout_policy["progress_seconds"],
                abort_window_patterns=("Run-time error", "Runtime error", "Error", "Ошибка"),
            )
            generated = staged_argument.with_suffix("") if split else staged_argument
            entry = generated / "main.rsm" if split else generated
            _require_external_success(process, "RScript export-rsm")
            if not entry.is_file():
                raise RuntimeError(
                    "RScript 4.15f не создал RSM "
                    f"(код {process.exit_code}; ожидался {entry})"
                )
            project = inspect_rsm_project(entry)
            if not project.valid:
                first = next(issue for issue in project.issues if issue.severity == "error")
                raise RuntimeError(f"Экспортированный RSM не прошёл проверку: {first.message}")
            if split:
                backup = destination.parent / f".srhd-rsm-backup-{uuid.uuid4().hex}"
                had_destination = destination.exists()
                if had_destination:
                    os.replace(destination, backup)
                try:
                    os.replace(generated, destination)
                except Exception:
                    if had_destination and backup.exists() and not destination.exists():
                        os.replace(backup, destination)
                    raise
                finally:
                    if backup.exists():
                        shutil.rmtree(backup, ignore_errors=True)
                published_entry = destination / "main.rsm"
            else:
                _replace_cross_device_safe(generated, destination)
                published_entry = destination
        published = inspect_rsm_project(published_entry)
        return {
            "schema": "srhd-modkit-rsm-export-v1",
            "status": "passed",
            "source": str(source),
            "destination": str(destination),
            "split": split,
            "script_name": published.script_name,
            "modules": [module.as_dict() for module in published.modules],
            "source_sha256": sha256_file(source),
            "compiler": {
                "name": "RScript",
                "version": self._rscript_version_label(),
                "cli_profile": self._rscript_cli_profile(),
                "executable": str(tool.path),
                "exit_code": process.exit_code,
                "forced_after_outputs": process.forced_after_outputs,
            },
            "timeout": timeout_policy,
        }

    def _rsm_language_document(
        self,
        script_name: str,
        base: Path | None,
        workspace: Path,
        label: str,
    ) -> BlockParDocument:
        if base is None:
            document = parse_blockpar("Script ^{\n}\n", encoding="utf-8")
        elif base.suffix.casefold() == ".txt":
            document = load_blockpar(base)
        elif base.suffix.casefold() == ".dat":
            decoded = workspace / f"{label}.base.txt"
            self.convert_dat(base, decoded)
            document = load_blockpar(decoded)
        else:
            raise ValueError("Языковая база RSM должна быть Lang.txt или Lang.dat")
        document.ensure_node(f"Script/{script_name}")
        return document

    def _prepare_rsm_language_target(
        self,
        script_name: str,
        target: Path,
        *,
        base: Path | None,
        workspace: Path,
        binary: bool,
        label: str,
    ) -> None:
        document = self._rsm_language_document(script_name, base, workspace, label)
        seed = workspace / f"{label}.seed.txt"
        document.save(seed, encoding="utf-8", include_raw=False, bom=False)
        if binary:
            self.convert_dat(seed, target, verify=True)
        else:
            shutil.copy2(seed, target)

    def _audit_rsm_language(
        self,
        project: Any,
        script_name: str,
        *,
        lang_txt: Path | None,
        lang_dat: Path | None,
        workspace: Path,
    ) -> tuple[list[dict[str, Any]], Path | None, dict[str, Any]]:
        issues: list[dict[str, Any]] = []
        documents: list[tuple[str, BlockParDocument]] = []
        audit_lang_dat: Path | None = None
        txt_document: BlockParDocument | None = None
        dat_document: BlockParDocument | None = None

        if lang_txt is not None:
            txt_document = load_blockpar(lang_txt)
            documents.append((str(workspace / "CFG" / "Rus" / "Lang.dat"), txt_document))
            for issue in lint_game_text(
                read_text(lang_txt),
                lang_txt,
                require_cp1251_representable=True,
            ):
                issues.append(issue.as_dict())
            issues.extend(issue.as_dict() for issue in lint_blockpar_display_text(txt_document, lang_txt))
            audit_lang_dat = workspace / "lang-audit" / "Lang.dat"
            audit_lang_dat.parent.mkdir(parents=True, exist_ok=True)
            self.convert_dat(lang_txt, audit_lang_dat, verify=True)

        if lang_dat is not None:
            decoded = workspace / "lang-dat.decoded.txt"
            self.convert_dat(lang_dat, decoded)
            dat_document = load_blockpar(decoded)
            documents.append((str(workspace / "CFG" / "Rus" / "Lang.dat"), dat_document))
            for issue in lint_game_text(
                read_text(decoded),
                lang_dat,
                require_cp1251_representable=True,
            ):
                issues.append(issue.as_dict())
            issues.extend(issue.as_dict() for issue in lint_blockpar_display_text(dat_document, lang_dat))
            semantic_probe = workspace / "lang-dat-roundtrip" / "Lang.dat"
            semantic_probe.parent.mkdir(parents=True, exist_ok=True)
            self.convert_dat(decoded, semantic_probe, verify=True)
            audit_lang_dat = lang_dat

        if txt_document is not None and dat_document is not None:
            if txt_document.canonical_semantic() != dat_document.canonical_semantic():
                issues.append(
                    {
                        "severity": "error",
                        "code": "rsm-language-outputs-mismatch",
                        "message": "Lang.txt и Lang.dat после rsmc содержат разные деревья BlockPar",
                        "path": str(lang_dat),
                        "location": f"Script/{script_name}",
                        "evidence": str(lang_txt),
                    }
                )

        selected = documents[:1]
        issues.extend(
            issue.as_dict()
            for issue in lint_script_dialog_language(
                [project],
                selected,
                checked_scripts=[script_name],
            )
        )
        return issues, audit_lang_dat, {
            "txt": str(lang_txt) if lang_txt is not None else None,
            "dat": str(lang_dat) if lang_dat is not None else None,
            "documents": len(documents),
        }

    def _compile_and_audit_rsm(
        self,
        project: RsmProject,
        workspace: Path,
        *,
        lang_txt: Path | None,
        lang_dat: Path | None,
        timeout: float | None,
        deep_roundtrip: bool,
    ) -> dict[str, Any]:
        rsmc = self.require("rsmc")
        staged_scr = workspace / "compiled.scr"
        arguments = ["build", str(project.entry), "-o", str(staged_scr)]
        if lang_txt is not None:
            arguments.extend(["--lang-txt", str(lang_txt)])
        if lang_dat is not None:
            arguments.extend(["--lang-dat", str(lang_dat)])
        timeout_seconds, timeout_policy = _rscript_timeout_policy(
            project.entry, "rsm-build", timeout
        )
        try:
            process = self._execute_tool(
                rsmc.path,
                arguments,
                cwd=project.entry.parent,
                expected_outputs=[staged_scr],
                timeout=timeout_seconds,
                progress_timeout=timeout_policy["progress_seconds"],
                abort_window_patterns=("Run-time error", "Runtime error", "Error", "Ошибка"),
                no_console=True,
            )
        except HiddenProcessTimeout as exc:
            report = {
                "schema": "srhd-modkit-rsm-build-v1",
                "status": "failed",
                "verified": False,
                "source": str(project.entry),
                "script_name": project.script_name,
                "compiler_output_created": staged_scr.is_file(),
                "published_outputs": False,
                "failure": {
                    "code": "rsmc-build-timeout",
                    "message": str(exc),
                    "diagnostic": exc.as_dict(),
                },
                "compiler": {
                    "name": "rsmc",
                    "executable": str(rsmc.path),
                    "executable_sha256": sha256_file(rsmc.path),
                    "exit_code": exc.exit_code,
                },
                "timeout": timeout_policy,
            }
            raise RsmBuildFailure(str(exc), report) from exc
        if (process.exit_code != 0 and not process.forced_after_outputs) or not staged_scr.is_file():
            code = (
                "rsmc-language-merge-failed"
                if staged_scr.is_file() and (lang_txt is not None or lang_dat is not None)
                else "rsmc-build-failed"
            )
            report = {
                "schema": "srhd-modkit-rsm-build-v1",
                "status": "failed",
                "verified": False,
                "source": str(project.entry),
                "script_name": project.script_name,
                "compiler_output_created": staged_scr.is_file(),
                "published_outputs": False,
                "failure": {
                    "code": code,
                    "message": (
                        "rsmc завершился с ошибкой после создания SCR; обычно это "
                        "означает, что языковой файл не существовал заранее или "
                        "не содержал Script/<ScriptName>"
                        if code == "rsmc-language-merge-failed"
                        else "rsmc не создал SCR"
                    ),
                },
                "compiler": {
                    "name": "rsmc",
                    "executable": str(rsmc.path),
                    "executable_sha256": sha256_file(rsmc.path),
                    "exit_code": process.exit_code,
                },
                "timeout": timeout_policy,
            }
            raise RsmBuildFailure(report["failure"]["message"], report)

        scr_info = inspect_scr(staged_scr)
        if not scr_info["supported_version"]:
            raise RsmBuildFailure(
                "rsmc создал неподдерживаемую версию SCR",
                {
                    "schema": "srhd-modkit-rsm-build-v1",
                    "status": "failed",
                    "verified": False,
                    "source": str(project.entry),
                    "compiler_output_created": True,
                    "published_outputs": False,
                    "failure": {
                        "code": "rsmc-scr-version",
                        "message": f"Неподдерживаемая версия SCR {scr_info['version']}",
                    },
                },
            )

        language_issues: list[dict[str, Any]] = []
        audit_lang_dat: Path | None = None
        language_report: dict[str, Any] = {"txt": None, "dat": None, "documents": 0}
        recovered = workspace / "recovered.rson"
        # Recover code without importing language. RScript 4.15f can raise
        # EInOutError 105 while importing an otherwise valid merged Lang.dat.
        # The exact packaged BlockPar is audited immediately afterwards against
        # the recovered graph, so no dialogue key is trusted or skipped.
        decompile = self.decompile_scr(
            staged_scr,
            recovered,
            deep_roundtrip=deep_roundtrip,
        )
        if decompile.get("verified"):
            recovered_project = load_rson(recovered)
            language_issues, audit_lang_dat, language_report = self._audit_rsm_language(
                recovered_project,
                project.script_name or recovered_project.name,
                lang_txt=lang_txt,
                lang_dat=lang_dat,
                workspace=workspace,
            )
        runtime_issues = list(decompile.get("runtime_issues", ()))
        validation_issues = list(decompile.get("validation_issues", ()))
        issues = [*project.as_dict()["issues"], *validation_issues, *runtime_issues, *language_issues]
        errors = [issue for issue in issues if issue.get("severity") == "error"]
        verified = bool(decompile.get("verified") and not errors)
        failure: dict[str, Any] | None = None
        if not decompile.get("verified"):
            failure = {
                "code": "rsm-postbuild-scr-audit-failed",
                "message": "rsmc создал SCR, но обязательный SCR round-trip не прошёл",
                "diagnostic": decompile.get("error"),
            }
        elif errors:
            failure = {
                "code": "rsm-postbuild-audit-issues",
                "message": "SCR собран, но runtime/language-аудит обнаружил ошибки",
                "issue_codes": sorted({issue.get("code") for issue in errors if issue.get("code")}),
            }
        return {
            "schema": "srhd-modkit-rsm-build-v1",
            "status": "passed" if verified else "issues" if decompile.get("verified") else "failed",
            "verified": verified,
            "source": str(project.entry),
            "script_name": project.script_name,
            "modules": [module.as_dict() for module in project.modules],
            "scr": str(staged_scr),
            "scr_size": staged_scr.stat().st_size,
            "scr_sha256": sha256_file(staged_scr),
            "scr_info": scr_info,
            "language": language_report,
            "issues": issues,
            "runtime_issues": runtime_issues,
            "language_issues": language_issues,
            "failure": failure,
            "decompile_audit": decompile,
            "compiler_output_created": True,
            "published_outputs": False,
            "compiler": {
                "name": "rsmc",
                "executable": str(rsmc.path),
                "executable_sha256": sha256_file(rsmc.path),
                "exit_code": process.exit_code,
                "forced_after_outputs": process.forced_after_outputs,
                "seconds": round(process.elapsed_seconds, 3),
            },
            "timeout": timeout_policy,
        }

    def validate_rsm(
        self,
        entry: str | Path,
        *,
        lang_base: str | Path | None = None,
        timeout: float | None = None,
        deep_roundtrip: bool = False,
    ) -> dict[str, Any]:
        project = inspect_rsm_project(entry)
        if not project.valid:
            return {**project.as_dict(), "status": "issues", "verified": False}
        base = Path(lang_base).resolve() if lang_base is not None else None
        if base is not None and not base.is_file():
            raise FileNotFoundError(base)
        with tempfile.TemporaryDirectory(prefix="srhd-rsm-validate-") as temp_name:
            workspace = Path(temp_name)
            lang_txt: Path | None = None
            lang_dat: Path | None = None
            if base is not None:
                if base.suffix.casefold() == ".dat":
                    lang_dat = workspace / "CFG" / "Rus" / "Lang.dat"
                    lang_dat.parent.mkdir(parents=True, exist_ok=True)
                    self._prepare_rsm_language_target(
                        project.script_name or "",
                        lang_dat,
                        base=base,
                        workspace=workspace,
                        binary=True,
                        label="validate-lang-dat",
                    )
                else:
                    lang_txt = workspace / "CFG" / "Rus" / "Lang.txt"
                    lang_txt.parent.mkdir(parents=True, exist_ok=True)
                    self._prepare_rsm_language_target(
                        project.script_name or "",
                        lang_txt,
                        base=base,
                        workspace=workspace,
                        binary=False,
                        label="validate-lang-txt",
                    )
            result = self._compile_and_audit_rsm(
                project,
                workspace,
                lang_txt=lang_txt,
                lang_dat=lang_dat,
                timeout=timeout,
                deep_roundtrip=deep_roundtrip,
            )
            result["temporary_outputs_persisted"] = False
            result["scr"] = None
            result["scr_sha256"] = result.get("scr_sha256")
            return result

    def build_rsm(
        self,
        entry: str | Path,
        scr_output: str | Path,
        *,
        lang_txt_output: str | Path | None = None,
        lang_dat_output: str | Path | None = None,
        lang_base: str | Path | None = None,
        overwrite: bool = False,
        timeout: float | None = None,
        deep_roundtrip: bool = False,
    ) -> dict[str, Any]:
        project = inspect_rsm_project(entry)
        if not project.valid:
            report = {**project.as_dict(), "status": "issues", "verified": False, "published_outputs": False}
            raise RsmBuildFailure("RSM не прошёл статическую проверку", report)
        scr_output = Path(scr_output).resolve()
        if scr_output.suffix.casefold() != ".scr":
            raise ValueError("Результат build-rsm должен иметь расширение .scr")
        lang_txt_target = Path(lang_txt_output).resolve() if lang_txt_output is not None else None
        lang_dat_target = Path(lang_dat_output).resolve() if lang_dat_output is not None else None
        if lang_txt_target is not None and lang_txt_target.suffix.casefold() != ".txt":
            raise ValueError("--lang-txt должен указывать на .txt")
        if lang_dat_target is not None and lang_dat_target.suffix.casefold() != ".dat":
            raise ValueError("--lang-dat должен указывать на .dat")
        targets = [path for path in (scr_output, lang_txt_target, lang_dat_target) if path is not None]
        existing = [path for path in targets if path.exists()]
        if existing and not overwrite:
            raise FileExistsError(f"Результат уже существует: {existing[0]}")
        explicit_base = Path(lang_base).resolve() if lang_base is not None else None
        if explicit_base is not None and not explicit_base.is_file():
            raise FileNotFoundError(explicit_base)
        scr_output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".srhd-rsm-build-", dir=scr_output.parent) as temp_name:
            workspace = Path(temp_name)
            staged_txt: Path | None = None
            staged_dat: Path | None = None
            if lang_txt_target is not None:
                staged_txt = workspace / "CFG" / "Rus" / "Lang.txt"
                staged_txt.parent.mkdir(parents=True, exist_ok=True)
                txt_base = explicit_base or (lang_txt_target if lang_txt_target.is_file() else None)
                self._prepare_rsm_language_target(
                    project.script_name or "",
                    staged_txt,
                    base=txt_base,
                    workspace=workspace,
                    binary=False,
                    label="build-lang-txt",
                )
            if lang_dat_target is not None:
                staged_dat = workspace / "CFG" / "Rus" / "Lang.dat"
                staged_dat.parent.mkdir(parents=True, exist_ok=True)
                dat_base = explicit_base or (lang_dat_target if lang_dat_target.is_file() else None)
                self._prepare_rsm_language_target(
                    project.script_name or "",
                    staged_dat,
                    base=dat_base,
                    workspace=workspace,
                    binary=True,
                    label="build-lang-dat",
                )
            result = self._compile_and_audit_rsm(
                project,
                workspace,
                lang_txt=staged_txt,
                lang_dat=staged_dat,
                timeout=timeout,
                deep_roundtrip=deep_roundtrip,
            )
            if not result["verified"]:
                raise RsmBuildFailure("RSM-сборка не прошла обязательный аудит", result)
            staged_scr = Path(result["scr"])
            publications: list[tuple[Path, Path]] = [(staged_scr, scr_output)]
            if staged_txt is not None and lang_txt_target is not None:
                lang_txt_target.parent.mkdir(parents=True, exist_ok=True)
                publications.append((staged_txt, lang_txt_target))
            if staged_dat is not None and lang_dat_target is not None:
                lang_dat_target.parent.mkdir(parents=True, exist_ok=True)
                publications.append((staged_dat, lang_dat_target))
            publish_files_transactionally(publications)
        result["scr"] = str(scr_output)
        result["scr_sha256"] = sha256_file(scr_output)
        result["scr_info"] = inspect_scr(scr_output)
        result["language"] = {
            **result.get("language", {}),
            "txt": str(lang_txt_target) if lang_txt_target is not None else None,
            "dat": str(lang_dat_target) if lang_dat_target is not None else None,
        }
        result["published_outputs"] = True
        return result

    def convert_script_project(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        source = Path(source).resolve()
        destination = Path(destination).resolve()
        mapping = {".rson": ("svr", ".svr"), ".svr": ("rson", ".rson")}
        target = mapping.get(source.suffix.casefold())
        if target is None or destination.suffix.casefold() != target[1]:
            raise ValueError("Поддерживается только RSON -> SVR или SVR -> RSON")
        if not source.is_file():
            raise FileNotFoundError(source)
        if destination.exists() and not overwrite:
            raise FileExistsError(f"Результат уже существует: {destination}")
        if source.suffix.casefold() == ".rson":
            errors = [
                item
                for item in load_rson(source).validate(
                    rscript_profile=self._rscript_cli_profile()
                )
                if item.severity == "error"
            ]
            if errors:
                raise ValueError(f"RSON не прошёл проверку: {errors[0].message}")
        tool, cli_profile = self._require_supported_rscript("convert")
        if cli_profile == "modern-cli":
            fallback = self.tools["rscript410"]
            fallback_version = self.rscript410_version
            if (
                not fallback.path.is_file()
                or fallback_version is None
                or fallback_version.parts[:2] != (4, 10)
            ):
                raise RuntimeError(
                    "RScript 4.15f больше не публикует RSON/SVR-конвертацию через "
                    "CLI. Штатный setup сохраняет прежнюю 4.10f в RScript410; "
                    "без неё применяйте RSON или RSM напрямую. GUI ModKit не запускает."
                )
            tool = fallback
            cli_profile = "legacy-cli"
        destination.parent.mkdir(parents=True, exist_ok=True)
        timeout_seconds, timeout_policy = _rscript_timeout_policy(source, "convert", None)
        # RScript 4.10f crashes with Runtime error 217 for absolute paths and
        # even relative paths containing a directory. Only a bare filename in
        # its own working directory is reliable. A UUID prevents collisions.
        _sweep_orphaned_staging(tool.path.parent)
        stem = f"_srhd_{uuid.uuid4().hex}"
        staged_source = tool.path.parent / f"{stem}{source.suffix.casefold()}"
        generated = tool.path.parent / f"{stem}{target[1]}"
        try:
            shutil.copy2(source, staged_source)
            process_result = self._execute_tool(
                tool.path,
                ["--cli", "--convert", target[0], staged_source.name],
                cwd=tool.path.parent,
                expected_outputs=[generated],
                timeout=timeout_seconds,
                progress_timeout=timeout_policy["progress_seconds"],
                abort_window_patterns=("Run-time error", "Runtime error", "Error", "Ошибка"),
                tolerated_exit_windows=(_RSCRIPT410_SHUTDOWN_ASSERT,),
            )
            _require_external_success(process_result, "RScript convert")
            tolerated = getattr(process_result, "tolerated_window", "")
            if not generated.is_file():
                raise RuntimeError("RScript CLI не создал результат конвертации")
            if generated.suffix.casefold() == ".rson":
                issues = load_rson(generated).validate(
                    rscript_profile=self._rscript_cli_profile()
                )
                if any(item.severity == "error" for item in issues):
                    raise RuntimeError(f"Полученный RSON не прошёл проверку: {issues[0].message}")
            elif tolerated:
                # Nothing reads SVR headlessly, so an SVR from a run that
                # crashed on shutdown is proven by converting it back.
                with tempfile.TemporaryDirectory(prefix="srhd-svr-verify-") as verify_name:
                    verify = Path(verify_name)
                    copied = verify / "check.svr"
                    shutil.copy2(generated, copied)
                    self.convert_script_project(copied, verify / "back.rson")
                    expected = load_rson(source)
                    recovered = load_rson(verify / "back.rson")
                    fields = ("objects", "links", "code_lines", "types")
                    expected_summary = expected.summary()
                    recovered_summary = recovered.summary()
                    if expected.name != recovered.name or any(
                        expected_summary.get(field) != recovered_summary.get(field)
                        for field in fields
                    ):
                        raise RuntimeError(
                            "RScript упал при закрытии после записи SVR, и обратная "
                            "конвертация не совпала с исходным RSON"
                        )
            with tempfile.TemporaryDirectory(prefix=".srhd-script-output-", dir=destination.parent) as output_name:
                staged_output = Path(output_name) / destination.name
                shutil.copy2(generated, staged_output)
                os.replace(staged_output, destination)
        finally:
            staged_source.unlink(missing_ok=True)
            generated.unlink(missing_ok=True)
        return {
            "source": str(source),
            "destination": str(destination),
            "sha256": sha256_file(destination),
            "compiler_exit_code": process_result.exit_code,
            "compiler_was_waiting_after_output": process_result.forced_after_outputs,
            "compiler_tolerated_exit_error": tolerated or None,
            "compiler_queue_seconds": round(getattr(process_result, "queue_seconds", 0.0), 3),
            "compiler_progress_updates": getattr(process_result, "progress_updates", 0),
            "compiler_timeout": timeout_policy,
        }
