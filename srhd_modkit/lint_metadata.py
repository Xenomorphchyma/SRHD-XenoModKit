from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from .blockpar import BlockParDocument
from .lint_core import (
    LiteralCTReference,
    RuntimeIssue,
    _array_allocation_sizes,
    _constant_int,
    _iter_code_containers,
    _literal_string,
    _mask_non_code,
    _node_parameters,
    _persistent_array_first_run_gates,
    _rscript_array_names,
    _shared_tvars,
    _split_call_arguments,
)
from .models import ModuleInfo
from .scripts import RsonProject


def compare_storage_schemas(left: RsonProject, right: RsonProject) -> dict[str, Any]:
    """Compare persistent-array compatibility between two script revisions."""

    left_arrays = _rscript_array_names(left) & _shared_tvars(left)
    right_arrays = _rscript_array_names(right) & _shared_tvars(right)
    left_sizes = {
        name: sorted(values)
        for name, values in _array_allocation_sizes(left).items()
        if name in _shared_tvars(left)
    }
    right_sizes = {
        name: sorted(values)
        for name, values in _array_allocation_sizes(right).items()
        if name in _shared_tvars(right)
    }
    added = sorted(right_arrays - left_arrays)
    removed = sorted(left_arrays - right_arrays)
    changed = [
        {
            "name": name,
            "old_sizes": left_sizes[name],
            "new_sizes": right_sizes[name],
        }
        for name in sorted(left_sizes.keys() & right_sizes.keys())
        if left_sizes[name] != right_sizes[name]
    ]
    right_gates = _persistent_array_first_run_gates(right)
    left_symbols = _shared_tvars(left)
    issues: list[RuntimeIssue] = []
    for change in changed:
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-persistent-array-size-changed",
                f"Размер persistent-массива {change['name']} изменён с {change['old_sizes']} на {change['new_sizes']}. Старое сохранение сохраняет прежний runtime-массив и может упасть на допустимом для нового кода индексе; нужна явная миграция/пересоздание под новой версией схемы либо заявленный отказ от старых сохранений",
                str(right.path) if right.path else None,
                evidence=f"array={change['name']}; old={change['old_sizes']}; new={change['new_sizes']}",
            )
        )
    for name in added:
        legacy_gates = sorted(right_gates.get(name, set()) & left_symbols)
        if not legacy_gates:
            continue
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-new-persistent-array-without-storage-migration",
                f"Новый persistent-массив {name} инициализируется только под legacy gate ({', '.join(legacy_gates)}), уже существовавшим в старой версии; старое сохранение может пропустить newarray. Добавьте отдельную миграционную границу до первого Array* и завершите текущий handler после миграции",
                str(right.path) if right.path else None,
                evidence=f"array={name}; legacy_gates={','.join(legacy_gates)}",
            )
        )
    return {
        "schema": "srhd-modkit-storage-compat-v1",
        "status": "issues" if issues else "passed",
        "coverage": "version-aware" if added or removed or changed else "no-schema-change",
        "added_arrays": added,
        "removed_arrays": removed,
        "changed_arrays": changed,
        "issues": [issue.as_dict() for issue in issues],
    }


def dialog_semantic_map(project: RsonProject) -> dict[str, Any]:
    """Return the global dialog address table used by RScript."""

    messages: list[dict[str, Any]] = []
    answers: list[dict[str, Any]] = []
    dialogs: list[dict[str, Any]] = []
    for item in project.iter_objects():
        common = {
            "object_id": item.get("#"),
            "name": str(item.get("Name", "")),
            "parent": item.get("Parent"),
        }
        if item.get("Type") == "TDialogMsg":
            messages.append({**common, "number": _constant_int(str(item.get("DMsg.Num", "")))})
        elif item.get("Type") == "TDialogAnswer":
            answers.append({**common, "number": _constant_int(str(item.get("AMsg.Num", "")))})
        elif item.get("Type") == "TDialog":
            dialogs.append(common)

    def key(value: dict) -> tuple:
        return (value.get("object_id") is None, value.get("object_id"), value.get("name", ""))

    return {
        "messages": sorted(messages, key=key),
        "answers": sorted(answers, key=key),
        "dialogs": sorted(dialogs, key=key),
    }


def literal_ct_references(project: RsonProject) -> list[LiteralCTReference]:
    """Extract literal CT keys and fatal text sinks from executable RSON."""

    path = str(project.path) if project.path else None
    result: list[LiteralCTReference] = []
    for container in _iter_code_containers(project):
        text = "\n".join(container.lines)
        masked = _mask_non_code(text)
        sink_spans: list[tuple[int, int, str]] = []
        for match in re.finditer(r"\bAddPlanetNews\s*\(", masked, re.IGNORECASE):
            open_paren = masked.find("(", match.start())
            parsed = _split_call_arguments(text, open_paren)
            if parsed:
                _arguments, end = parsed
                sink_spans.append((match.start(), end, "AddPlanetNews"))

        for match in re.finditer(r"\bCT\s*\(", masked, re.IGNORECASE):
            open_paren = masked.find("(", match.start())
            parsed = _split_call_arguments(text, open_paren)
            if not parsed:
                continue
            arguments, end = parsed
            if not arguments or (key := _literal_string(arguments[0])) is None:
                continue
            line_number = text.count("\n", 0, match.start()) + 1
            sinks = tuple(
                sink for start, stop, sink in sink_spans
                if start <= match.start() < stop
            )
            result.append(
                LiteralCTReference(
                    key,
                    path,
                    f"{container.location}:{line_number}",
                    text[match.start():end].strip(),
                    tuple(dict.fromkeys(sinks)),
                )
            )
    return result


def _blockpar_text_key_index(document: BlockParDocument) -> set[str]:
    keys: set[str] = set()
    for node_path, key, _value in _node_parameters(document.roots):
        keys.add(".".join((*node_path.split("/"), key)).casefold())
    return keys


def lint_literal_ct_keys(
    projects: Sequence[RsonProject],
    language_documents: Mapping[
        str,
        Sequence[tuple[str | Path, BlockParDocument]],
    ],
) -> list[RuntimeIssue]:
    """Check mod-owned literal CT keys in every shipped language artifact.

    A key is mod-owned when the mod itself defines it in at least one supplied Lang
    document. Ownership deliberately does not follow the root block: a mod that extends
    a shared namespace — `FormRuins` of the base game, `Script` of a companion mod —
    also *reads* keys of that namespace that it never defines, and those are not its to
    provide. What this catches is the asymmetric case: a key the mod defines in one
    language but forgot in another.
    """

    artifacts: list[tuple[str, str, set[str]]] = []
    local_keys: set[str] = set()
    for language, documents in language_documents.items():
        for source, document in documents:
            keys = _blockpar_text_key_index(document)
            artifacts.append((language, str(Path(source).resolve()), keys))
            local_keys.update(keys)
    if not artifacts:
        return []

    references = [reference for project in projects for reference in literal_ct_references(project)]
    grouped: dict[str, list[LiteralCTReference]] = {}
    spelling: dict[str, str] = {}
    for reference in references:
        folded = reference.key.casefold()
        if folded not in local_keys:
            continue
        grouped.setdefault(folded, []).append(reference)
        spelling.setdefault(folded, reference.key)

    issues: list[RuntimeIssue] = []
    for folded, key_references in sorted(grouped.items()):
        missing = [
            (language, source)
            for language, source, keys in artifacts
            if folded not in keys
        ]
        if not missing:
            continue
        first = key_references[0]
        missing_label = ", ".join(
            f"{language}:{Path(source).name}" for language, source in missing
        )
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-ct-key-missing",
                f"Литеральный CT-ключ {spelling[folded]} отсутствует в языковых артефактах: {missing_label}. Для собственного пространства имён мода ключ обязан присутствовать во всех поставляемых Lang TXT/DAT",
                first.path,
                first.location,
                first.evidence,
            )
        )
        for reference in key_references:
            for sink in reference.nonempty_sinks:
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-empty-text-to-nonempty-sink",
                        f"Отсутствующий CT-ключ {reference.key} передаётся через вложенное выражение в {sink}; CT вернёт пустую строку, а игра способна остановить Turn с runtime-исключением",
                        reference.path,
                        reference.location,
                        reference.evidence,
                    )
                )
    return issues


def _script_run_calls(text: str) -> list[tuple[list[str], str]]:
    masked = _mask_non_code(text)
    result: list[tuple[list[str], str]] = []
    for match in re.finditer(r"\bScriptRun\s*\(", masked, re.IGNORECASE):
        open_paren = masked.find("(", match.start())
        parsed = _split_call_arguments(text, open_paren)
        if parsed:
            arguments, end = parsed
            result.append((arguments, text[match.start():end]))
    return result


def lint_main_runtime(document: BlockParDocument, path: str | Path | None = None) -> list[RuntimeIssue]:
    issues: list[RuntimeIssue] = []
    source = str(Path(path).resolve()) if path else None
    for node_path, key, value in _node_parameters(document.roots):
        for arguments, call in _script_run_calls(value):
            if len(arguments) < 2:
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-scriptrun-arguments",
                        "ScriptRun должен содержать контекст звезды и планеты",
                        source,
                        f"{node_path}/{key}",
                        call,
                    )
                )
                continue
            star = re.sub(r"\s+", "", arguments[0]).casefold()
            planet = re.sub(r"\s+", "", arguments[1]).casefold()
            player_star = star == "shipstar(player())"
            unsafe_first_planet = planet == "starplanets(shipstar(player()),0)"
            if player_star and unsafe_first_planet:
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-unsafe-player-planet-context",
                        "ScriptRun привязан к первой планете звезды, а не к фактической планете игрока; используйте GetShipPlanet(Player())",
                        source,
                        f"{node_path}/{key}",
                        call,
                    )
                )
            elif player_star and planet != "getshipplanet(player())":
                issues.append(
                    RuntimeIssue(
                        "warning",
                        "runtime-ambiguous-player-planet-context",
                        "ScriptRun использует звезду игрока, но контекст планеты не совпадает с GetShipPlanet(Player())",
                        source,
                        f"{node_path}/{key}",
                        call,
                    )
                )
    return issues


def has_onstart_script_run(document: BlockParDocument) -> bool:
    for node_path, _key, value in _node_parameters(document.roots):
        if "onstart" in {part.casefold() for part in node_path.split("/")} and _script_run_calls(value):
            return True
    return False


def script_launch_mode(
    document: BlockParDocument,
    script_name: str,
) -> str | None:
    """Classify an explicitly registered script as startup or world-launched.

    A script mentioned by an ``OnStart`` ScriptRun needs the UI readiness barrier.
    A script registered under ``Data/Script`` but not launched from OnStart is a
    template/world entry (dialog, generator, or manual ScriptRun) and does not need
    that startup-only warning.  Unknown/no Main.dat remains ``None`` so standalone
    lint keeps its conservative diagnostics.
    """

    wanted = script_name.casefold()

    def mentions_script(arguments: Sequence[str]) -> bool:
        return any(
            wanted in argument.strip(" '\"\t\r\n").casefold()
            for argument in arguments
        )

    onstart = False
    for node_path, _key, value in _node_parameters(document.roots):
        if "onstart" not in {part.casefold() for part in node_path.split("/")}:
            continue
        for arguments, _call in _script_run_calls(value):
            if mentions_script(arguments):
                onstart = True
                break
        if onstart:
            break
    if onstart:
        return "startup"

    try:
        node = document.find_node("Data/Script")
    except KeyError:
        return None
    for parameter in node.parameters:
        if wanted in f"{parameter.key} {parameter.value}".casefold():
            return "world"
    return None


def lint_module_runtime(module: ModuleInfo) -> list[RuntimeIssue]:
    issues: list[RuntimeIssue] = []
    languages = {value.casefold() for value in module.languages}
    russian_other = {"othermods", "other mods"}
    if "rus" in languages and module.section.strip().casefold() in russian_other:
        line = next((entry.line for entry in module.entries if entry.key.casefold() == "section"), None)
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-module-section-rus",
                "Для русского языка секция OtherMods должна быть штатной «Прочие моды»",
                str(module.path),
                f"line {line}" if line else None,
                f"Section={module.section}",
            )
        )
    section_eng = module.first("SectionEng")
    if "eng" in languages and section_eng.strip().casefold() == "othermods":
        line = next((entry.line for entry in module.entries if entry.key.casefold() == "sectioneng"), None)
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-module-section-eng",
                "Английская секция должна использовать штатное отображаемое имя «Other Mods»",
                str(module.path),
                f"line {line}" if line else None,
                f"SectionEng={section_eng}",
            )
        )
    return issues
