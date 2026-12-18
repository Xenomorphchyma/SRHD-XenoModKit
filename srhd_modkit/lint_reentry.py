from __future__ import annotations

from typing import Any

from .lint_core import (
    FunctionBlock,
    RuntimeIssue,
    _call_graph,
    _dialog_scoped_turn_objects,
    _line_call_sites,
    _mask_non_code,
    _reachable,
    _reachable_object_ids,
    _runtime_analysis_blocks,
    _runtime_call_path,
    _runtime_object_graph,
)
from .scripts import RsonProject


def _lint_synchronous_runtime_reentry(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Find engine calls that can synchronously re-enter background runtime.

    ``Dialog`` is modal.  When reached from a non-dialog Turn graph it opens
    while the engine is still processing the day/state callback.  Likewise,
    ``TruceBetweenShips`` immediately executes the state logic of both ships;
    reaching it from a TState can therefore re-enter the same state graph.
    """

    path = str(project.path) if project.path else None
    blocks = _runtime_analysis_blocks(project, functions)
    graph = _call_graph(blocks)
    dialog_scoped = _dialog_scoped_turn_objects(project)
    background_roots = {
        name
        for name, block in blocks.items()
        if name.startswith("__handler_")
        and block.code_type == "turn"
        and block.object_id not in dialog_scoped
    }
    issues: list[RuntimeIssue] = []

    for name in sorted(_reachable(background_roots, graph)):
        block = blocks[name]
        for offset, line in enumerate(block.lines[1:], start=1):
            for _position, call, _arguments in _line_call_sites(
                _mask_non_code(line)
            ):
                if call != "dialog":
                    continue
                call_path = _runtime_call_path(
                    background_roots,
                    graph,
                    blocks,
                    name,
                )
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-modal-dialog-from-nextday",
                        "Модальный Dialog достижим из фонового Turn-графа "
                        f"({call_path}). Он открывается синхронно, пока движок ещё "
                        "выполняет TGalaxy.NextDay/логику состояния, и способен "
                        "повторно войти в AI или остановить расчёт дня. В Turn "
                        "сохраните pending-флаг, а разговор показывайте только из "
                        "последующего пользовательского контакта",
                        path,
                        f"{block.location} line {block.start_line + offset}",
                        line.strip(),
                    )
                )

    objects, outgoing = _runtime_object_graph(project)
    state_ids = {
        object_id
        for object_id, item in objects.items()
        if str(item.get("Type", "")).casefold() == "tstate"
    }
    truce_sites: dict[
        tuple[str, int],
        dict[str, Any],
    ] = {}
    for state_id in sorted(state_ids):
        state_runtime_ids = _reachable_object_ids((state_id,), outgoing)
        state_roots = {
            name
            for name, block in blocks.items()
            if name.startswith("__handler_")
            and block.object_id in state_runtime_ids
        }
        if not state_roots:
            continue
        state_name = str(objects[state_id].get("Name", f"#{state_id}"))
        for name in sorted(_reachable(state_roots, graph)):
            block = blocks[name]
            for offset, line in enumerate(block.lines[1:], start=1):
                for _position, call, _arguments in _line_call_sites(
                    _mask_non_code(line)
                ):
                    if call != "trucebetweenships":
                        continue
                    key = (name, offset)
                    site = truce_sites.setdefault(
                        key,
                        {
                            "block": block,
                            "line": line.strip(),
                            "states": set(),
                            "paths": set(),
                        },
                    )
                    site["states"].add(state_name)
                    site["paths"].add(
                        _runtime_call_path(state_roots, graph, blocks, name)
                    )

    for (_name, offset), site in sorted(truce_sites.items()):
        block = site["block"]
        states = ", ".join(sorted(site["states"]))
        call_paths = "; ".join(sorted(site["paths"]))
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-truce-state-reentry-cycle",
                f"TState {states} достигает TruceBetweenShips ({call_paths}). "
                "Эта функция синхронно запускает state-код обоих кораблей и "
                "способна повторно войти в текущий граф, из-за чего NextDay "
                "может зависнуть без исключения. SetData-флаг уменьшает прямую "
                "рекурсию, но не доказывает завершение вложенного AI. Для фоновой "
                "нормализации меняйте RelationToRanger и только действительно "
                "изменившийся ShipBad напрямую; Truce оставляйте одноразовому "
                "пользовательскому действию вне TState",
                path,
                f"{block.location} line {block.start_line + offset}",
                site["line"],
            )
        )
    return issues


def _lint_orphan_turn_duplicates(project: RsonProject) -> list[RuntimeIssue]:
    """Report only high-confidence orphaned copy/paste Turn objects."""

    path = str(project.path) if project.path else None
    objects = {
        item["#"]: item
        for item in project.iter_objects()
        if isinstance(item.get("#"), int)
    }
    turn_objects = {
        object_id: item
        for object_id, item in objects.items()
        if str(item.get("Code.Type", "")).casefold() == "turn"
        and isinstance(item.get("Code"), list)
    }
    incoming: dict[int, set[int]] = {object_id: set() for object_id in turn_objects}
    links = project.data.get("Visual.Links", [])
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            begin, end = link.get("Begin"), link.get("End")
            if end in incoming and begin in objects:
                incoming[end].add(begin)

    by_code: dict[tuple[str, ...], list[int]] = {}
    for object_id, item in turn_objects.items():
        code = tuple(_mask_non_code(str(line)).strip() for line in item["Code"])
        if code:
            by_code.setdefault(code, []).append(object_id)

    issues: list[RuntimeIssue] = []
    for code, object_ids in by_code.items():
        linked = [object_id for object_id in object_ids if incoming[object_id]]
        if not linked:
            continue
        for object_id in object_ids:
            item = turn_objects[object_id]
            if incoming[object_id] or item.get("Parent") not in (-1, None):
                continue
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-orphan-turn-object",
                    f"Turn-объект #{object_id} не имеет входящей связи и повторяет связанный Turn #{linked[0]}; RScript всё равно исполняет его каждый ход. Удалите копию или добавьте намеренную связь",
                    path,
                    f"object #{object_id} Code",
                    "\n".join(str(line) for line in item["Code"]),
                )
            )
    return issues
