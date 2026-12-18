from __future__ import annotations

import difflib
import json
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from .files import sha256_file
from .hidden_process import HiddenControlAction
from .runtime_lint import (
    compare_storage_schemas,
    dialog_semantic_map,
)
from .safe_io import atomic_write_text
from .scripts import inspect_scr, load_rson
from .toolchain_support import (
    _DECOMPILE_CANONICALIZATION_SENSITIVE_RUNTIME_CODES,
    EMPTY_RSCRIPT_LANG_DAT,
    _cleanup_stale_decompile_transactions,
    _decompiled_runtime_issue,
    _dialog_language_key_rows,
    _project_graph_sha256,
    _replace_cross_device_safe,
    _require_external_success,
    _rscript_failure_diagnostic,
    _rscript_timeout_policy,
    _sweep_orphaned_staging,
)


class ScrRecovery:
    def _recover_scr_with_rscript(
        self,
        source: Path,
        recovered: Path,
        *,
        lang_dat: Path | None,
        timeout: float | None,
    ) -> tuple[Any, dict[str, Any]]:
        """Recover RSON through the version-appropriate headless backend."""

        tool, cli_profile = self._require_supported_rscript("decompile")
        timeout_seconds, timeout_policy = _rscript_timeout_policy(source, "decompile", timeout)
        timeout_policy = {**timeout_policy, "backend": cli_profile}
        recovered.parent.mkdir(parents=True, exist_ok=True)
        if cli_profile == "modern-cli":
            arguments = ["--cli", "-d", str(source), str(recovered)]
            if lang_dat is not None:
                arguments.extend(["--langdat", str(lang_dat)])
            process_result = self._execute_tool(
                tool.path,
                arguments,
                cwd=tool.path.parent,
                expected_outputs=[recovered],
                timeout=timeout_seconds,
                progress_timeout=timeout_policy["progress_seconds"],
                abort_window_patterns=(
                    "Run-time error",
                    "Runtime error",
                    "Application Error",
                    "Access violation",
                    "Error",
                    "Ошибка",
                ),
            )
            _require_external_success(process_result, "RScript decompile")
            if not recovered.is_file():
                raise RuntimeError(
                    "RScript modern CLI не создал восстановленный RSON "
                    f"(код {process_result.exit_code})"
                )
            return process_result, timeout_policy

        _sweep_orphaned_staging(tool.path.parent)
        stem = f"_srhd_{uuid.uuid4().hex}"
        staged_scr = tool.path.parent / f"{stem}.scr"
        try:
            shutil.copy2(source, staged_scr)
            control_actions: list[HiddenControlAction] = []
            if lang_dat is not None:
                control_actions.extend(
                    [
                        HiddenControlAction(
                            parent_title="SCR decompilation",
                            button_text="Import dialogs from Lang.dat",
                            button_class="TCheckBox",
                            delay_seconds=3.0,
                        ),
                        HiddenControlAction(
                            parent_title="SCR decompilation",
                            button_class="TsFilenameEdit",
                            type_text=str(lang_dat),
                            delay_seconds=0.5,
                        ),
                    ]
                )
                save_delay = 0.5
            else:
                save_delay = 3.0
            control_actions.extend(
                [
                    HiddenControlAction(
                        parent_title="SCR decompilation",
                        button_text="Save RSON",
                        force_enable=True,
                        delay_seconds=save_delay,
                        confirm_parent_class="#32770",
                        retry_seconds=1.0,
                    ),
                    HiddenControlAction(
                        parent_class="#32770",
                        button_control_id=1001,
                        button_class="Edit",
                        type_text=str(recovered),
                        delay_seconds=0.5,
                    ),
                    HiddenControlAction(
                        parent_class="#32770",
                        button_control_id=1,
                        button_class="Button",
                        delay_seconds=0.5,
                    ),
                ]
            )
            process_result = self._execute_tool(
                tool.path,
                [staged_scr.name],
                cwd=tool.path.parent,
                expected_outputs=[recovered],
                timeout=timeout_seconds,
                progress_timeout=timeout_policy["progress_seconds"],
                abort_window_patterns=(
                    "Run-time error",
                    "Runtime error",
                    "Application Error",
                    "Access violation",
                ),
                control_actions=control_actions,
            )
            _require_external_success(process_result, "RScript legacy decompile")
            if not recovered.is_file():
                raise RuntimeError("RScript не создал восстановленный RSON")
            return process_result, timeout_policy
        finally:
            staged_scr.unlink(missing_ok=True)

    def decompile_scr(
        self,
        source: str | Path,
        destination: str | Path,
        *,
        lang_dat: str | Path | None = None,
        overwrite: bool = False,
        decompile_timeout: float | None = None,
        roundtrip_timeout: float | None = None,
        keep_unverified: str | Path | None = None,
        deep_roundtrip: bool = False,
        fallback_without_lang: bool = False,
    ) -> dict[str, Any]:
        """Recover RSON and publish it only after a fail-closed round trip."""

        source = Path(source).resolve()
        destination = Path(destination).resolve()
        if source.suffix.casefold() != ".scr":
            raise ValueError("Декомпилятор принимает только .scr")
        if destination.suffix.casefold() != ".rson":
            raise ValueError("Результат декомпиляции должен иметь расширение .rson")
        if not source.is_file():
            raise FileNotFoundError(source)
        if destination.exists() and not overwrite:
            raise FileExistsError(f"Результат уже существует: {destination}")
        unverified_destination = Path(keep_unverified).resolve() if keep_unverified is not None else None
        if unverified_destination is not None:
            if unverified_destination.suffix.casefold() != ".rson":
                raise ValueError("--keep-unverified должен указывать отдельный .rson")
            if unverified_destination == destination:
                raise ValueError("Непроверенный RSON нельзя сохранять по пути штатного результата")
            if unverified_destination.exists() and not overwrite:
                raise FileExistsError(f"Непроверенный результат уже существует: {unverified_destination}")
        requested_lang = Path(lang_dat).resolve() if lang_dat is not None else None
        resolved_lang = requested_lang
        lang_dat_skip_reason = None
        if requested_lang is not None:
            if requested_lang.suffix.casefold() != ".dat":
                raise ValueError("Файл диалогов должен иметь расширение .dat")
            if not requested_lang.is_file():
                raise FileNotFoundError(requested_lang)
            # An explicitly supplied dialog DAT containing only the UTF-16LE
            # BOM is semantically empty regardless of its staging path.  The
            # stricter DATA/Script/Lang.dat path rule remains in
            # is_empty_rscript_lang_dat() for generic DAT validation.
            if requested_lang.read_bytes() == EMPTY_RSCRIPT_LANG_DAT:
                resolved_lang = None
                lang_dat_skip_reason = "empty-rscript-lang-dat"
        source_info = inspect_scr(source)
        if not source_info["supported_version"]:
            raise ValueError(
                f"RScript {self._rscript_version_label()} не поддерживает "
                f"SCR версии {source_info['version']}"
            )

        destination.parent.mkdir(parents=True, exist_ok=True)
        stale_transactions_removed = _cleanup_stale_decompile_transactions(destination.parent)
        transaction_id = uuid.uuid4().hex
        transaction = destination.parent / f".srhd-decompile-{transaction_id}"
        transaction.mkdir()
        atomic_write_text(
            transaction / ".srhd-transaction",
            json.dumps(
                {
                    "schema": "srhd-modkit-decompile-transaction-v1",
                    "id": transaction_id,
                    "pid": os.getpid(),
                    "created_at": time.time(),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        recovered = transaction / "recovered.rson"
        phases: list[dict[str, Any]] = [
            {"name": "inspect-source", "status": "passed", "seconds": 0.0}
        ]
        if lang_dat_skip_reason is not None:
            phases.append(
                {
                    "name": "import-dialogs",
                    "status": "skipped",
                    "reason": lang_dat_skip_reason,
                    "seconds": 0.0,
                }
            )
        project = None
        summary: dict[str, Any] | None = None
        runtime_issues: list[Any] = []
        process_result = None
        rebuild_result = None
        rebuilt_sha256 = None
        exact_binary_match = False
        language_key_stability: dict[str, Any] = {
            "checked": False,
            "match": None,
            "source": [],
            "roundtrip": [],
            "added": [],
            "removed": [],
        }
        language_warnings: list[dict[str, Any]] = []
        roundtrip_policy: dict[str, Any] | None = None
        decompile_policy: dict[str, Any] | None = None
        dialogs_imported = resolved_lang is not None
        lang_fallback_used = False
        lang_import_status = (
            "pending"
            if requested_lang is not None and lang_dat_skip_reason is None
            else "skipped"
            if lang_dat_skip_reason is not None
            else "not-requested"
        )
        lang_import_error: dict[str, Any] | None = None

        def preserve_unverified() -> str | None:
            if unverified_destination is None or not recovered.is_file():
                return None
            unverified_destination.parent.mkdir(parents=True, exist_ok=True)
            _replace_cross_device_safe(recovered, unverified_destination)
            return str(unverified_destination)

        def failure_result(
            exc: Exception,
            *,
            operational: bool,
            validation_issues: list[Any] | None = None,
        ) -> dict[str, Any]:
            kept = preserve_unverified()
            reported_summary = dict(summary) if summary is not None else None
            if reported_summary is not None:
                reported_summary["path"] = kept
            diagnostic = _rscript_failure_diagnostic(exc)
            return {
                "schema": "srhd-modkit-decompile-v1",
                "status": "failed" if operational else "unverified",
                "verified": False,
                "operational_failure": operational,
                "source": str(source),
                "requested_destination": str(destination),
                "destination": None,
                "unverified_path": kept,
                "source_sha256": sha256_file(source),
                "source_version": source_info["version"],
                "decompiler": {
                    "name": "RScript",
                    "version": self._rscript_version_label(),
                    "cli_profile": self._rscript_cli_profile(),
                    "executable": str(self.tools["rscript"].path),
                },
                "lang_dat": str(requested_lang) if requested_lang is not None else None,
                "dialogs_imported": dialogs_imported,
                "lang_dat_skip_reason": lang_dat_skip_reason,
                "lang_import": {
                    "status": lang_import_status,
                    "fallback_used": lang_fallback_used,
                    "diagnostic": lang_import_error or diagnostic,
                },
                "recovered_project": reported_summary,
                "phases": phases,
                "error": {
                    "type": type(exc).__name__,
                    "message": str(exc),
                    "diagnostic": diagnostic,
                },
                "validation_issues": [item.as_dict() for item in (validation_issues or [])],
                "runtime_analysis": {
                    "origin": "decompiled-rson",
                    "canonicalization_sensitive_codes": sorted(
                        _DECOMPILE_CANONICALIZATION_SENSITIVE_RUNTIME_CODES
                    ),
                },
                "runtime_issues": [_decompiled_runtime_issue(issue) for issue in runtime_issues],
                "language_key_stability": language_key_stability,
                "language_warnings": language_warnings,
                "timeouts": {
                    "decompile": decompile_policy,
                    "roundtrip": roundtrip_policy,
                },
                "stale_transactions_removed": stale_transactions_removed,
            }

        try:
            if resolved_lang is not None:
                # RScript rewrites the dialog DAT it is handed: the numeric keys of
                # the Script/<ScriptName> block come back under different names. Hand
                # it a throwaway copy so the caller's Lang.dat is never written.
                # Keep this inside the transaction try/finally: even a failed copy
                # must not leave a .srhd-decompile-* directory behind.
                staged_lang = transaction / "Lang.dat"
                shutil.copy2(resolved_lang, staged_lang)
                resolved_lang = staged_lang
            phase_started = time.monotonic()
            _selected_decompile_timeout, decompile_policy = _rscript_timeout_policy(
                source,
                "decompile",
                decompile_timeout,
            )
            try:
                process_result, decompile_policy = self._recover_scr_with_rscript(
                    source,
                    recovered,
                    lang_dat=resolved_lang,
                    timeout=decompile_timeout,
                )
                lang_import_status = (
                    "skipped"
                    if lang_dat_skip_reason is not None
                    else "passed"
                    if requested_lang is not None
                    else "not-requested"
                )
                phases.append(
                    {
                        "name": "recover-rson",
                        "status": "passed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "exit_code": process_result.exit_code,
                        "queue_seconds": round(getattr(process_result, "queue_seconds", 0.0), 3),
                    }
                )
            except Exception as exc:
                phases.append(
                    {
                        "name": "recover-rson",
                        "status": "failed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "error": str(exc),
                    }
                )
                if resolved_lang is None or not fallback_without_lang:
                    lang_import_status = "failed" if requested_lang is not None else "not-requested"
                    return failure_result(exc, operational=True)
                lang_import_error = _rscript_failure_diagnostic(exc) or {
                    "code": "decompile-lang-import-failed",
                    "message": str(exc),
                    "suggested_retry": "RSON будет восстановлен без диалогов Lang.dat по явно разрешённому fallback",
                }
                dialogs_imported = False
                lang_fallback_used = True
                lang_import_status = "failed-fallback"
                recovered.unlink(missing_ok=True)
                fallback_started = time.monotonic()
                try:
                    process_result, decompile_policy = self._recover_scr_with_rscript(
                        source,
                        recovered,
                        lang_dat=None,
                        timeout=decompile_timeout,
                    )
                    phases.append(
                        {
                            "name": "recover-rson-without-lang",
                            "status": "passed",
                            "seconds": round(time.monotonic() - fallback_started, 3),
                            "reason": "explicit-fallback-after-lang-import-failure",
                            "exit_code": process_result.exit_code,
                            "queue_seconds": round(getattr(process_result, "queue_seconds", 0.0), 3),
                        }
                    )
                except Exception as fallback_exc:
                    lang_import_status = "failed" if requested_lang is not None else "not-requested"
                    phases.append(
                        {
                            "name": "recover-rson-without-lang",
                            "status": "failed",
                            "seconds": round(time.monotonic() - fallback_started, 3),
                            "error": str(fallback_exc),
                        }
                    )
                    return failure_result(fallback_exc, operational=True)

            phase_started = time.monotonic()
            try:
                project = load_rson(recovered)
                summary = project.summary()
                validation_issues = project.validate(
                    rscript_profile=self._rscript_cli_profile()
                )
            except Exception as exc:
                phases.append(
                    {
                        "name": "validate-rson",
                        "status": "failed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "error": str(exc),
                    }
                )
                return failure_result(exc, operational=False)
            validation_errors = [issue for issue in validation_issues if issue.severity == "error"]
            if validation_errors:
                exc = RuntimeError(
                    "Восстановленный RSON не прошёл проверку: "
                    + "; ".join(issue.message for issue in validation_errors[:5])
                )
                phases.append(
                    {
                        "name": "validate-rson",
                        "status": "failed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "issues": len(validation_errors),
                    }
                )
                return failure_result(exc, operational=False, validation_issues=validation_issues)
            phases.append(
                {
                    "name": "validate-rson",
                    "status": "passed",
                    "seconds": round(time.monotonic() - phase_started, 3),
                    "issues": len(validation_issues),
                }
            )

            phase_started = time.monotonic()
            project.path = destination
            summary = project.summary()
            try:
                runtime_issues = self._lint_runtime(project)
            except Exception as exc:
                phases.append(
                    {
                        "name": "lint-runtime",
                        "status": "failed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "error": str(exc),
                    }
                )
                return failure_result(exc, operational=True)
            phases.append(
                {
                    "name": "lint-runtime",
                    "status": "passed",
                    "seconds": round(time.monotonic() - phase_started, 3),
                    "errors": sum(issue.severity == "error" for issue in runtime_issues),
                    "warnings": sum(issue.severity == "warning" for issue in runtime_issues),
                }
            )

            rebuilt_scr = transaction / "roundtrip.scr"
            rebuilt_lang = transaction / "roundtrip.txt"
            phase_started = time.monotonic()
            _selected_roundtrip_timeout, roundtrip_policy = _rscript_timeout_policy(
                recovered,
                "roundtrip",
                roundtrip_timeout,
            )
            try:
                rebuild_result, rebuilt_info, roundtrip_policy = self._compile_rson_with_rscript(
                    recovered,
                    rebuilt_scr,
                    rebuilt_lang,
                    timeout=roundtrip_timeout,
                )
                if source_info["version"] != rebuilt_info["version"]:
                    raise RuntimeError(
                        "После SCR -> RSON -> SCR изменилась версия формата: "
                        f"{source_info['version']} -> {rebuilt_info['version']}"
                    )
                if source_info["event_signatures"] != rebuilt_info["event_signatures"]:
                    raise RuntimeError("После SCR -> RSON -> SCR изменились сигнатуры событий")
                source_language_keys = _dialog_language_key_rows(source_info)
                rebuilt_language_keys = _dialog_language_key_rows(rebuilt_info)
                source_key_set = {
                    (row["script_name"].casefold(), int(row["key"]))
                    for row in source_language_keys
                }
                rebuilt_key_set = {
                    (row["script_name"].casefold(), int(row["key"]))
                    for row in rebuilt_language_keys
                }
                language_key_stability = {
                    "checked": bool(dialogs_imported),
                    "match": source_key_set == rebuilt_key_set if dialogs_imported else None,
                    "source": source_language_keys,
                    "roundtrip": rebuilt_language_keys,
                    "added": [
                        {"script_name": name, "key": str(key)}
                        for name, key in sorted(rebuilt_key_set - source_key_set)
                    ],
                    "removed": [
                        {"script_name": name, "key": str(key)}
                        for name, key in sorted(source_key_set - rebuilt_key_set)
                    ],
                }
                if dialogs_imported and source_key_set != rebuilt_key_set:
                    # Renumbering is valid compiler output, not a corrupt RSON.
                    # Only reusing stale language overlays creates a mismatch.
                    language_warnings.append({
                        "severity": "warning",
                        "code": "rscript-dialog-language-key-renumbered",
                        "message": (
                            "RScript перенумеровал ключи при контрольной пересборке. "
                            "Это допустимо, но прежние CFG/<язык>/Lang.dat нельзя "
                            "считать совместимыми с новым SCR без проверки. "
                            "При выпуске соберите и опубликуйте согласованные SCR и "
                            "Lang.dat для всех языков; проверьте внешние ссылки и "
                            "переводы. Исходный Lang.dat не изменён. Проверка "
                            "round-trip не доказывает совместимость локализаций"
                        ),
                        "added": language_key_stability["added"],
                        "removed": language_key_stability["removed"],
                    })
                rebuilt_sha256 = sha256_file(rebuilt_scr)
                exact_binary_match = sha256_file(source) == rebuilt_sha256
                phases.append(
                    {
                        "name": "compile-roundtrip",
                        "status": "passed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "exit_code": rebuild_result.exit_code,
                    }
                )
            except Exception as exc:
                phases.append(
                    {
                        "name": "compile-roundtrip",
                        "status": "failed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "error": str(exc),
                    }
                )
                return failure_result(exc, operational=False)

            deep_result: dict[str, Any] | None = None
            if deep_roundtrip:
                phase_started = time.monotonic()
                deep_rson = transaction / "deep-roundtrip.rson"
                try:
                    deep_process, deep_policy = self._recover_scr_with_rscript(
                        rebuilt_scr,
                        deep_rson,
                        lang_dat=None,
                        timeout=decompile_timeout,
                    )
                    deep_project = load_rson(deep_rson)
                    deep_errors = [
                        issue
                        for issue in deep_project.validate(
                            rscript_profile=self._rscript_cli_profile()
                        )
                        if issue.severity == "error"
                    ]
                    if deep_errors:
                        raise RuntimeError(
                            "Повторно восстановленный RSON не прошёл проверку: "
                            + "; ".join(issue.message for issue in deep_errors[:5])
                        )
                    deep_summary = deep_project.summary()
                    stable_fields = ("file_version", "objects", "links", "code_lines", "types")
                    structural_match = all(summary[field] == deep_summary[field] for field in stable_fields)
                    if not structural_match:
                        raise RuntimeError("Глубокий SCR -> RSON -> SCR -> RSON изменил структуру проекта")
                    deep_result = {
                        "verified": True,
                        "project": {**deep_summary, "path": None},
                        "canonical_graph_match": _project_graph_sha256(project) == _project_graph_sha256(deep_project),
                        "decompiler_exit_code": deep_process.exit_code,
                        "decompiler_progress_updates": getattr(deep_process, "progress_updates", 0),
                        "timeout": deep_policy,
                    }
                    phases.append(
                        {
                            "name": "deep-roundtrip",
                            "status": "passed",
                            "seconds": round(time.monotonic() - phase_started, 3),
                        }
                    )
                except Exception as exc:
                    phases.append(
                        {
                            "name": "deep-roundtrip",
                            "status": "failed",
                            "seconds": round(time.monotonic() - phase_started, 3),
                            "error": str(exc),
                        }
                    )
                    return failure_result(exc, operational=False)

            phase_started = time.monotonic()
            try:
                _replace_cross_device_safe(recovered, destination)
            except Exception as exc:
                phases.append(
                    {
                        "name": "publish",
                        "status": "failed",
                        "seconds": round(time.monotonic() - phase_started, 3),
                        "error": str(exc),
                    }
                )
                return failure_result(exc, operational=True)
            phases.append(
                {
                    "name": "publish",
                    "status": "passed",
                    "seconds": round(time.monotonic() - phase_started, 3),
                }
            )
        finally:
            shutil.rmtree(transaction, ignore_errors=True)

        return {
            "schema": "srhd-modkit-decompile-v1",
            "status": "verified",
            "source": str(source),
            "destination": str(destination),
            "requested_destination": str(destination),
            "unverified_path": None,
            "source_sha256": sha256_file(source),
            "destination_sha256": sha256_file(destination),
            "source_version": source_info["version"],
            "decompiler": {
                "name": "RScript",
                "version": self._rscript_version_label(),
                "cli_profile": self._rscript_cli_profile(),
                "executable": str(self.tools["rscript"].path),
            },
            "lang_dat": str(requested_lang) if requested_lang is not None else None,
            "dialogs_imported": dialogs_imported,
            "lang_dat_skip_reason": lang_dat_skip_reason,
            "lang_import": {
                "status": lang_import_status,
                "fallback_used": lang_fallback_used,
                "diagnostic": lang_import_error,
            },
            "objects": summary["objects"],
            "recovered_project": summary,
            "verified": True,
            "operational_failure": False,
            "roundtrip": {
                "scr_sha256": rebuilt_sha256,
                "exact_binary_match": exact_binary_match,
                "event_signatures_match": True,
                "language_keys_match": language_key_stability["match"],
                "compiler_exit_code": rebuild_result.exit_code,
                "compiler_seconds": round(rebuild_result.elapsed_seconds, 3),
                "compiler_queue_seconds": round(getattr(rebuild_result, "queue_seconds", 0.0), 3),
                "compiler_progress_updates": getattr(rebuild_result, "progress_updates", 0),
            },
            "deep_roundtrip": deep_result,
            "decompiler_exit_code": process_result.exit_code,
            "decompiler_was_waiting_after_output": process_result.forced_after_outputs,
            "decompiler_seconds": round(process_result.elapsed_seconds, 3),
            "decompiler_queue_seconds": round(getattr(process_result, "queue_seconds", 0.0), 3),
            "decompiler_progress_updates": getattr(process_result, "progress_updates", 0),
            "decompiler_last_progress_seconds": round(
                getattr(process_result, "last_progress_seconds", 0.0), 3
            ),
            "timeouts": {
                "decompile": decompile_policy,
                "roundtrip": roundtrip_policy,
            },
            "phases": phases,
            "stale_transactions_removed": stale_transactions_removed,
            "runtime_analysis": {
                "origin": "decompiled-rson",
                "canonicalization_sensitive_codes": sorted(
                    _DECOMPILE_CANONICALIZATION_SENSITIVE_RUNTIME_CODES
                ),
            },
            "runtime_issues": [_decompiled_runtime_issue(issue) for issue in runtime_issues],
            "language_key_stability": language_key_stability,
            "language_warnings": language_warnings,
        }

    def compare_scr(
        self,
        left: str | Path,
        right: str | Path,
        *,
        left_lang_dat: str | Path | None = None,
        right_lang_dat: str | Path | None = None,
        decompile_timeout: float | None = None,
        roundtrip_timeout: float | None = None,
        deep_roundtrip: bool = False,
        fallback_without_lang: bool = False,
        max_diff_lines: int = 200,
    ) -> dict[str, Any]:
        """Compare two SCR projects through verified temporary RSON recovery."""

        left = Path(left).resolve()
        right = Path(right).resolve()
        if max_diff_lines < 0:
            raise ValueError("max_diff_lines должен быть неотрицательным")
        with tempfile.TemporaryDirectory(prefix="srhd-scr-compare-") as temp_name:
            temp = Path(temp_name)
            left_rson = temp / "left.rson"
            right_rson = temp / "right.rson"
            left_result = self.decompile_scr(
                left,
                left_rson,
                lang_dat=left_lang_dat,
                decompile_timeout=decompile_timeout,
                roundtrip_timeout=roundtrip_timeout,
                deep_roundtrip=deep_roundtrip,
                fallback_without_lang=fallback_without_lang,
            )
            right_result = self.decompile_scr(
                right,
                right_rson,
                lang_dat=right_lang_dat,
                decompile_timeout=decompile_timeout,
                roundtrip_timeout=roundtrip_timeout,
                deep_roundtrip=deep_roundtrip,
                fallback_without_lang=fallback_without_lang,
            )

            def side(result: dict[str, Any]) -> dict[str, Any]:
                value = {
                    key: result.get(key)
                    for key in (
                        "source",
                        "status",
                        "verified",
                        "operational_failure",
                        "source_sha256",
                        "source_version",
                        "lang_dat",
                        "dialogs_imported",
                        "lang_import",
                        "recovered_project",
                        "roundtrip",
                        "deep_roundtrip",
                        "runtime_analysis",
                        "runtime_issues",
                        "language_key_stability",
                        "language_warnings",
                        "phases",
                        "error",
                        "timeouts",
                    )
                }
                if isinstance(value.get("recovered_project"), dict):
                    value["recovered_project"] = dict(value["recovered_project"])
                    value["recovered_project"]["path"] = None
                return value

            verified = bool(left_result["verified"] and right_result["verified"])
            changed_blocks: list[dict[str, Any]] = []
            metadata_match = False
            event_signatures_match: bool | None = None
            language_keys_match: bool | None = None
            runtime_changes = {"added": [], "resolved": [], "unchanged": []}
            storage_compatibility: dict[str, Any] | None = None
            dialog_semantics: dict[str, Any] | None = None
            update_issues: list[dict[str, Any]] = []
            if verified:
                left_project = load_rson(left_rson)
                right_project = load_rson(right_rson)
                storage_compatibility = compare_storage_schemas(left_project, right_project)
                left_dialogs = dialog_semantic_map(left_project)
                right_dialogs = dialog_semantic_map(right_project)
                dialog_semantics = {
                    "match": left_dialogs == right_dialogs,
                    "left": left_dialogs,
                    "right": right_dialogs,
                }
                stable_fields = ("file_version", "objects", "links", "code_lines", "types")
                left_summary = left_project.summary()
                right_summary = right_project.summary()
                left_scr_info = inspect_scr(left)
                right_scr_info = inspect_scr(right)
                left_script_name = str(left_summary.get("name", "")).strip()
                right_script_name = str(right_summary.get("name", "")).strip()
                left_sha256 = left_result.get("source_sha256")
                right_sha256 = right_result.get("source_sha256")
                if (
                    left_script_name
                    and right_script_name
                    and left_script_name.casefold() == right_script_name.casefold()
                    and isinstance(left_sha256, str)
                    and isinstance(right_sha256, str)
                    and left_sha256 != right_sha256
                ):
                    update_issues.append(
                        {
                            "severity": "warning",
                            "code": "runtime-saved-script-cache-update-shadow",
                            "message": (
                                f"SCR изменился, но runtime-имя {right_script_name!r} "
                                "осталось прежним. Активный экземпляр скрипта и его "
                                "код могут быть сериализованы в SAV, поэтому замена "
                                "файла на диске не доказывает обновление уже "
                                "загруженного сохранения. Для несовместимого "
                                "runtime-исправления используйте новый epoch/"
                                "ScriptName и проверенную миграцию"
                            ),
                            "script_name": right_script_name,
                            "left_sha256": left_sha256,
                            "right_sha256": right_sha256,
                            "evidence": (
                                f"{left.name} {left_sha256} -> "
                                f"{right.name} {right_sha256}"
                            ),
                        }
                    )
                event_signatures_match = (
                    left_scr_info["event_signatures"] == right_scr_info["event_signatures"]
                )
                left_language_keys = _dialog_language_key_rows(left_scr_info)
                right_language_keys = _dialog_language_key_rows(right_scr_info)
                left_language_key_set = {
                    (row["script_name"].casefold(), int(row["key"]))
                    for row in left_language_keys
                }
                right_language_key_set = {
                    (row["script_name"].casefold(), int(row["key"]))
                    for row in right_language_keys
                }
                language_keys_match = left_language_key_set == right_language_key_set
                if not language_keys_match:
                    update_issues.append(
                        {
                            "severity": "warning",
                            "code": "rscript-dialog-language-keys-changed",
                            "message": (
                                "SCR использует другой набор числовых языковых ключей; "
                                "CFG/<язык>/Lang.dat может перестать переопределять "
                                "текст. Проверьте соответствие ключей перед публикацией"
                            ),
                            "left": left_language_keys,
                            "right": right_language_keys,
                        }
                    )
                metadata_match = (
                    left_scr_info["version"] == right_scr_info["version"]
                    and event_signatures_match
                    and all(left_summary[field] == right_summary[field] for field in stable_fields)
                )

                def code_blocks(project: Any) -> dict[str, list[str]]:
                    blocks: dict[str, list[str]] = {}
                    for item in project.iter_objects():
                        object_id = item.get("#")
                        for field, value in item.items():
                            if field in {"Code", "ActCode", "LinkCode"} and isinstance(value, list):
                                blocks[f"#{object_id} {field}"] = [str(line) for line in value]
                            elif field.casefold().endswith("code") and isinstance(value, str):
                                blocks[f"#{object_id} {field}"] = value.splitlines()
                    return blocks

                left_blocks = code_blocks(left_project)
                right_blocks = code_blocks(right_project)
                remaining = max_diff_lines
                for key in sorted(set(left_blocks) | set(right_blocks)):
                    before = left_blocks.get(key, [])
                    after = right_blocks.get(key, [])
                    if before == after:
                        continue
                    diff = list(
                        difflib.unified_diff(
                            before,
                            after,
                            fromfile=f"left {key}",
                            tofile=f"right {key}",
                            lineterm="",
                        )
                    )
                    emitted = diff[:remaining]
                    remaining -= len(emitted)
                    changed_blocks.append(
                        {
                            "block": key,
                            "left_lines": len(before),
                            "right_lines": len(after),
                            "diff": emitted,
                            "diff_truncated": len(emitted) < len(diff),
                        }
                    )

                def issue_map(result: dict[str, Any]) -> dict[tuple[Any, ...], dict[str, Any]]:
                    mapped: dict[tuple[Any, ...], dict[str, Any]] = {}
                    for issue in result.get("runtime_issues", []):
                        signature = tuple(issue.get(field) for field in ("severity", "code", "message", "location", "evidence"))
                        mapped[signature] = {key: value for key, value in issue.items() if key != "path"}
                    return mapped

                left_issues = issue_map(left_result)
                right_issues = issue_map(right_result)
                runtime_changes = {
                    "added": [right_issues[key] for key in sorted(set(right_issues) - set(left_issues), key=repr)],
                    "resolved": [left_issues[key] for key in sorted(set(left_issues) - set(right_issues), key=repr)],
                    "unchanged": [right_issues[key] for key in sorted(set(left_issues) & set(right_issues), key=repr)],
                }

            return {
                "schema": "srhd-modkit-scr-compare-v1",
                "verified": verified,
                "operational_failure": bool(
                    left_result.get("operational_failure") or right_result.get("operational_failure")
                ),
                "left": side(left_result),
                "right": side(right_result),
                "comparison": {
                    "metadata_match": metadata_match if verified else None,
                    "event_signatures_match": event_signatures_match,
                    "language_keys_match": language_keys_match,
                    "code_changed": bool(changed_blocks) if verified else None,
                    "changed_blocks": changed_blocks,
                    "runtime_issues": runtime_changes,
                    "update_issues": update_issues,
                    "storage_compatibility": storage_compatibility,
                    "dialog_semantics": dialog_semantics,
                    "temporary_projects_persisted": False,
                },
            }
