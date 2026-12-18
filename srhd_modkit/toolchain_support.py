from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from .blockpar import (
    BlockParDocument,
    BlockParNode,
)
from .scripts import load_rson

EMPTY_RSCRIPT_LANG_DAT = b"\xff\xfe"
MIN_RSCRIPT_ADAPTIVE_TIMEOUT = 600.0
_DECOMPILE_CANONICALIZATION_SENSITIVE_RUNTIME_CODES = frozenset(
    {"runtime-turn-direct-world-access"}
)


def _decompiled_runtime_issue(issue: Any) -> dict[str, Any]:
    """Tag lint evidence recovered from SCR instead of authored RSON."""

    return {
        **issue.as_dict(),
        "analysis_origin": "decompiled-rson",
        "canonicalization_sensitive": (
            issue.code in _DECOMPILE_CANONICALIZATION_SENSITIVE_RUNTIME_CODES
        ),
    }


def _rscript_timeout_policy(
    source: Path,
    operation: str,
    requested: float | None,
) -> tuple[float | None, dict[str, Any]]:
    """Choose size-aware total and no-progress deadlines.

    Small projects keep a 60-second stalled-process window.  RScript can remain
    quiet longer while rebuilding a large graph, so both that window and the
    total deadline grow with proven project size.  The formulas are deliberately
    uncapped.  The Windows Job Object still owns and cleans the editor process
    if the caller or agent terminates.

    ``requested=None`` selects the adaptive deadlines, ``0`` disables both,
    and a positive value remains an explicit operator limit.
    """

    if requested is not None and requested < 0:
        raise ValueError("Таймаут не может быть отрицательным; 0 отключает оба ограничения")
    size_mib = source.stat().st_size / (1024 * 1024) if source.is_file() else 0.0
    code_lines = 0
    objects = 0
    if source.suffix.casefold() == ".rson" and source.is_file():
        try:
            summary = load_rson(source).summary()
            code_lines = int(summary.get("code_lines", 0))
            objects = int(summary.get("objects", 0))
        except Exception:
            pass
    if operation in {"compile", "roundtrip"}:
        adaptive = max(
            MIN_RSCRIPT_ADAPTIVE_TIMEOUT,
            180.0 + code_lines * 0.35 + objects * 1.5 + size_mib * 30.0,
        )
        adaptive_progress = max(
            60.0,
            30.0 + code_lines * 0.02 + objects * 0.25 + size_mib * 10.0,
        )
    else:
        adaptive = max(
            MIN_RSCRIPT_ADAPTIVE_TIMEOUT,
            300.0 + size_mib * 180.0,
        )
        adaptive_progress = max(60.0, 60.0 + size_mib * 60.0)
    adaptive = round(adaptive, 3)
    adaptive_progress = round(adaptive_progress, 3)
    if requested is None:
        selected = adaptive
        progress_timeout = adaptive_progress
        mode = "adaptive"
    elif requested == 0:
        selected = None
        progress_timeout = None
        mode = "disabled"
    else:
        selected = float(requested)
        progress_timeout = min(adaptive_progress, selected)
        mode = "explicit"
    return selected, {
        "mode": mode,
        "seconds": selected,
        "hard_seconds": selected,
        "adaptive_seconds": adaptive,
        "progress_seconds": progress_timeout,
        "adaptive_progress_seconds": adaptive_progress,
        "progress_resets_on": ["expected-output", "process-io", "control-action"],
        "operation": operation,
        "source_size": source.stat().st_size if source.is_file() else None,
        "objects": objects or None,
        "code_lines": code_lines or None,
    }


def _rscript_failure_diagnostic(
    exc: Exception,
    *,
    operation: str | None = None,
) -> dict[str, Any] | None:
    """Extract stable machine-readable facts from legacy modal diagnostics."""

    custom = getattr(exc, "srhd_diagnostic", None)
    if isinstance(custom, dict):
        return custom
    message = str(exc)
    folded = message.casefold()
    match = re.search(
        r"TFileEC\.Open\.\s*FileName=(.+?\.txt)\.",
        message,
        re.IGNORECASE,
    )
    if match:
        temp_path = Path(match.group(1)).resolve()
        exists = temp_path.exists()
        readable = False
        detected_encoding = None
        if temp_path.is_file():
            try:
                prefix = temp_path.read_bytes()[:4]
                readable = True
                if prefix.startswith(b"\xff\xfe"):
                    detected_encoding = "utf-16le-bom"
                elif prefix.startswith(b"\xfe\xff"):
                    detected_encoding = "utf-16be-bom"
                elif prefix.startswith(b"\xef\xbb\xbf"):
                    detected_encoding = "utf-8-bom"
                else:
                    detected_encoding = "legacy-ansi-or-unknown"
            except OSError:
                readable = False
        return {
            "code": "decompile-lang-import-tfileec-open",
            "message": message,
            "temp_path": str(temp_path),
            "exists": exists,
            "is_file": temp_path.is_file(),
            "readable": readable,
            "detected_encoding": detected_encoding,
            "lock_status": "unknown",
            "suggested_retry": "Повторите без --lang-dat или явно разрешите --fallback-without-lang",
        }
    if (
        operation == "compile"
        and isinstance(exc, TimeoutError)
        and "rscript" in folded
        and "build" in folded
        and ("dat files params" in folded or "script params" in folded)
        and (
            "подтверждённого прогресса" in folded
            or "аварийный лимит" in folded
            or "timeout" in folded
        )
    ):
        return {
            "code": "rscript-build-silent-main-window-stall",
            "message": message,
            "compiler_output_created": False,
            "classification": (
                "RScript вернулся к главному окну Build, не создал SCR и не "
                "показывал подтверждённого прогресса"
            ),
            "suggested_retry": (
                "Сравните RSON с последней успешно собранной версией; validate "
                "и runtime-lint не доказывают компилируемость внешним RScript"
            ),
        }
    if any(marker in folded for marker in ("скрытое окно", "контролы диалога", "окно ошибки")):
        return {
            "code": "rscript-modal-error",
            "message": message,
            "suggested_retry": "Если сбой возник при импорте Lang.dat, повторите без --lang-dat или явно разрешите --fallback-without-lang",
        }
    return None


class ScriptBuildFailure(ValueError):
    """Machine-readable failure from the headless RScript build workflow."""

    def __init__(self, message: str, report: dict[str, Any]):
        super().__init__(message)
        self.report = report

    def as_dict(self) -> dict[str, Any]:
        return self.report


class ExternalProcessExitFailure(RuntimeError):
    """External tool failed without an approved post-output forced exit."""

    def __init__(self, operation: str, exit_code: int):
        self.operation = operation
        self.exit_code = exit_code
        super().__init__(f"{operation} завершился с кодом {exit_code}")


class RsmBuildFailure(ValueError):
    """Machine-readable failure from the standalone rsmc workflow."""

    def __init__(self, message: str, report: dict[str, Any]):
        super().__init__(message)
        self.report = report

    def as_dict(self) -> dict[str, Any]:
        return self.report


def _project_graph_sha256(project: Any) -> str:
    payload = {
        "Visual.Objects": project.data.get("Visual.Objects"),
        "Visual.Links": project.data.get("Visual.Links"),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


_DECOMPILE_TRANSACTION_RE = re.compile(r"^\.srhd-decompile-(?P<id>[0-9a-f]{32})$")


def _path_is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _tree_contains_links(root: Path) -> bool:
    pending = [root]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    if entry.is_symlink() or _path_is_link_or_junction(path):
                        return True
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(path)
        except OSError:
            return True
    return False


def _cleanup_stale_decompile_transactions(parent: Path, *, older_than_seconds: float = 86400.0) -> list[str]:
    """Remove only authenticated, link-free ModKit transactions left after a crash."""

    removed: list[str] = []
    now = time.time()
    for candidate in parent.glob(".srhd-decompile-*"):
        match = _DECOMPILE_TRANSACTION_RE.fullmatch(candidate.name)
        marker = candidate / ".srhd-transaction"
        if (
            match is None
            or _path_is_link_or_junction(candidate)
            or _path_is_link_or_junction(marker)
            or not candidate.is_dir()
            or not marker.is_file()
        ):
            continue
        try:
            metadata = json.loads(marker.read_text(encoding="utf-8"))
            if (
                not isinstance(metadata, dict)
                or metadata.get("schema") != "srhd-modkit-decompile-transaction-v1"
                or metadata.get("id") != match.group("id")
                or not isinstance(metadata.get("pid"), int)
                or isinstance(metadata.get("pid"), bool)
                or int(metadata["pid"]) <= 0
            ):
                continue
            if now - marker.stat().st_mtime < older_than_seconds:
                continue
            if _tree_contains_links(candidate):
                continue
            shutil.rmtree(candidate)
            removed.append(str(candidate))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return removed


def is_empty_rscript_lang_dat(path: str | Path) -> bool:
    """Return true only for DATA/Script/Lang.dat containing an empty UTF-16 BOM."""
    candidate = Path(path).resolve()
    folded = [part.casefold() for part in candidate.parts]
    if len(folded) < 3 or folded[-3:] != ["data", "script", "lang.dat"]:
        return False
    return (
        candidate.is_file()
        and candidate.stat().st_size == len(EMPTY_RSCRIPT_LANG_DAT)
        and candidate.read_bytes() == EMPTY_RSCRIPT_LANG_DAT
    )


def _replace_cross_device_safe(staged: Path, destination: Path) -> None:
    """Atomically publish a staged file even when outputs are on another volume."""
    try:
        os.replace(staged, destination)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise

    destination.parent.mkdir(parents=True, exist_ok=True)
    local_stage = destination.parent / f".{destination.name}.stage-{uuid.uuid4().hex}"
    try:
        shutil.copy2(staged, local_stage)
        os.replace(local_stage, destination)
        staged.unlink()
    finally:
        local_stage.unlink(missing_ok=True)


# RScript 4.10f (TBCEditor) fails an assertion in its font cache while it
# shuts down after a CLI conversion when Windows text services (the language
# bar windows CiceroUIWndFrame/TF_FloatingLangBar) are loaded into it. The
# file is already written; the address pins the message to that binary.
_RSCRIPT410_SHUTDOWN_ASSERT = "Runtime error 217 at 007523C4"

_STAGED_NAME = re.compile(r"_srhd_[0-9a-f]{32}\.[A-Za-z0-9]{1,8}")
# Staging must outlive the longest RScript run; anything older is an orphan.
_STAGED_ORPHAN_SECONDS = 6 * 60 * 60


def _sweep_orphaned_staging(directory: Path) -> None:
    """Remove ``_srhd_<uuid>`` files a killed run left in a tool's folder.

    RScript only accepts a bare filename in its own working directory, so
    inputs are staged next to the EXE and removed in ``finally``. A process
    killed before that (shutdown, task kill) leaves them behind for good.
    """

    cutoff = time.time() - _STAGED_ORPHAN_SECONDS
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        if _STAGED_NAME.fullmatch(entry.name) is None:
            continue
        try:
            if entry.is_file() and not entry.is_symlink() and entry.stat().st_mtime < cutoff:
                entry.unlink()
        except OSError:
            continue


def _require_external_success(result: Any, operation: str) -> None:
    """Reject unsolicited tool failures while allowing verified forced exits."""

    exit_code = int(getattr(result, "exit_code", -1))
    forced = bool(getattr(result, "forced_after_outputs", False))
    if exit_code != 0 and not forced:
        raise ExternalProcessExitFailure(operation, exit_code)


@dataclass(frozen=True)
class RScriptLangFragment:
    """Validated UTF-16 dialog fragment emitted by RScript 4.10f.

    The compiler output is a flat ``number=value`` fragment, not a complete
    BlockPar document and therefore not a game-ready ``Lang.dat`` by itself.
    ``incomplete`` means that RScript exported CT/code placeholders recovered
    without dialog text rather than actual localized strings. ``invalid``
    identifies replacement characters, controls, or text outside the game's
    CP1251 language contract.
    """

    path: str
    status: str
    entries: tuple[tuple[str, str], ...]
    placeholder_keys: tuple[str, ...] = ()
    empty_keys: tuple[str, ...] = ()
    invalid_text_keys: tuple[str, ...] = ()
    referenced_ct_keys: tuple[str, ...] = ()

    @property
    def usable_for_game_language(self) -> bool:
        return self.status in {"complete", "empty"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": "srhd-modkit-rscript-lang-fragment-v1",
            "path": self.path,
            "format": "rscript-dialog-fragment",
            "encoding": "utf-16-le-bom",
            "status": self.status,
            "entries": len(self.entries),
            "keys": [key for key, _value in self.entries],
            "placeholder_keys": list(self.placeholder_keys),
            "empty_keys": list(self.empty_keys),
            "invalid_text_keys": list(self.invalid_text_keys),
            "referenced_ct_keys": list(self.referenced_ct_keys),
            "usable_for_game_language": self.usable_for_game_language,
            "game_dat_ready": False,
        }


_RSCRIPT_LANG_PLACEHOLDER_RE = re.compile(
    r"(?:"
    r"Script\.[A-Za-z0-9_.-]+\.\d+"
    r"|CT\s*\(.*\)\s*;?"
    r"|(?:DAnswer|DText|Format)\s*\(.*\)\s*;?"
    r")",
    re.IGNORECASE,
)
_SCRIPT_CT_KEY_RE = re.compile(r"Script\.([A-Za-z0-9_.-]+)\.(\d+)", re.IGNORECASE)
_SCRIPT_LANG_CODE_STUB_RE = re.compile(
    r"^\s*(?:DAnswer|DText|CT|Format)\s*\(",
    re.IGNORECASE,
)


def inspect_rscript_lang_fragment(path: str | Path) -> RScriptLangFragment:
    """Parse and classify the flat language fragment produced by RScript."""

    source = Path(path).resolve()
    raw = source.read_bytes()
    if not raw.startswith(EMPTY_RSCRIPT_LANG_DAT):
        raise ValueError("Языковой вывод RScript не имеет обязательного UTF-16LE BOM FF FE")
    if len(raw) % 2:
        raise ValueError("Языковой вывод RScript имеет нечётную длину UTF-16LE")
    try:
        text = raw[len(EMPTY_RSCRIPT_LANG_DAT) :].decode("utf-16-le")
    except UnicodeDecodeError as exc:
        raise ValueError("Языковой вывод RScript повреждён как UTF-16LE") from exc

    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    placeholders: list[str] = []
    empty: list[str] = []
    invalid_text: list[str] = []
    referenced: set[str] = set()
    for number, line in enumerate(text.splitlines(), start=1):
        if not line:
            continue
        if "=" not in line:
            raise ValueError(f"Некорректная строка языкового фрагмента RScript #{number}: нет '='")
        key, value = line.split("=", 1)
        if not re.fullmatch(r"\d+", key):
            raise ValueError(
                f"Некорректный ключ языкового фрагмента RScript в строке {number}: {key!r}"
            )
        if key in seen:
            raise ValueError(f"Дублирующийся ключ языкового фрагмента RScript: {key}")
        seen.add(key)
        entries.append((key, value))
        stripped = value.strip()
        if not stripped:
            empty.append(key)
        try:
            value.encode("cp1251", errors="strict")
        except UnicodeEncodeError:
            invalid_text.append(key)
        else:
            if "\ufffd" in value or any(
                ord(character) < 0x20 and character not in {"\t"}
                for character in value
            ):
                invalid_text.append(key)
        if _RSCRIPT_LANG_PLACEHOLDER_RE.fullmatch(stripped):
            placeholders.append(key)
        for match in _SCRIPT_CT_KEY_RE.finditer(value):
            referenced.add(f"Script.{match.group(1)}.{match.group(2)}")

    status = (
        "empty"
        if not entries
        else "invalid"
        if invalid_text
        else "incomplete"
        if placeholders or empty
        else "complete"
    )
    return RScriptLangFragment(
        str(source),
        status,
        tuple(entries),
        tuple(placeholders),
        tuple(empty),
        tuple(invalid_text),
        tuple(sorted(referenced, key=str.casefold)),
    )


def _reject_invalid_rscript_lang_fragment(fragment: RScriptLangFragment) -> None:
    if fragment.status != "invalid":
        return
    preview = ", ".join(fragment.invalid_text_keys[:12])
    suffix = "…" if len(fragment.invalid_text_keys) > 12 else ""
    raise ValueError(
        "Языковой вывод RScript содержит повреждённый или не совместимый с "
        f"CP1251 текст в ключах {preview}{suffix}"
    )


def _iter_string_values(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _iter_string_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_string_values(child)


def _project_script_language_keys(project: Any, script_name: str) -> set[str]:
    """Return numeric Script.<name> CT keys referenced anywhere in RSON."""

    result: set[str] = set()
    target = script_name.casefold()
    for value in _iter_string_values(project.data):
        for match in _SCRIPT_CT_KEY_RE.finditer(value):
            if match.group(1).casefold() == target:
                result.add(match.group(2))
    return result


def _dialog_language_key_rows(scr_info: dict[str, Any]) -> list[dict[str, str]]:
    """Return stable, deduplicated ``Script.<name>.<number>`` key rows."""

    rows: dict[tuple[str, int], dict[str, str]] = {}
    for item in scr_info.get("dialog_language_keys", []):
        if not isinstance(item, dict):
            continue
        script_name = str(item.get("script_name", "")).strip()
        raw_key = str(item.get("key", "")).strip()
        if not script_name or not raw_key.isdecimal():
            continue
        identity = (script_name.casefold(), int(raw_key))
        rows.setdefault(identity, {"script_name": script_name, "key": str(int(raw_key))})
    return [rows[key] for key in sorted(rows, key=lambda value: (value[0], value[1]))]


def _blockpar_inline_comment_risk(document: BlockParDocument) -> tuple[str, str] | None:
    """Return the first value that BlockParEditor would truncate at ``//``."""

    def walk(node: BlockParNode, prefix: str) -> tuple[str, str] | None:
        location = f"{prefix}/{node.name}" if prefix else node.name
        for parameter in node.parameters:
            if "//" in parameter.value:
                return f"{location}/{parameter.key}", parameter.value
        for child in node.children:
            found = walk(child, location)
            if found is not None:
                return found
        return None

    for root in document.roots:
        found = walk(root, "")
        if found is not None:
            return found
    return None


@dataclass(frozen=True)
class Tool:
    name: str
    path: Path
    purpose: str
    automatic: bool
    version: str | None = None
    compatibility: str | None = None

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["path"] = str(self.path)
        value["available"] = self.path.is_file()
        value["size"] = self.path.stat().st_size if self.path.is_file() else None
        return value


@dataclass(frozen=True)
class ConversionRecommendation:
    code: str
    message: str


@dataclass(frozen=True)
class ConversionItem:
    source: Path
    destination: Path
    source_sha256: str
    destination_sha256: str
    destination_size: int
    recommendations: tuple[ConversionRecommendation, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["source"] = str(self.source)
        value["destination"] = str(self.destination)
        return value


def _items_useless_destination(path: Path) -> bool:
    folded = tuple(part.casefold() for part in path.parts)
    return any(
        folded[index : index + 2] == ("data", "itemsuseless")
        for index in range(len(folded) - 1)
    )
