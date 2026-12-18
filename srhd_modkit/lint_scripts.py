from __future__ import annotations

import re
from typing import Any

from .lint_core import (
    _ITEM_RETURN_CALLS,
    IDENTIFIER_RE,
    VARIABLE_ASSIGN_RE,
    VARIABLE_DECL_RE,
    FunctionBlock,
    RuntimeIssue,
    _call_arguments,
    _calls,
    _function_call_sites,
    _item_returning_functions,
    _iter_code_containers,
    _mask_non_code,
    _simple_identifier,
)
from .scripts import RsonProject


def _lint_rndobject_anchor_types(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject an Item passed as UtilityFunctions.RndObject's object anchor."""

    sources = _ITEM_RETURN_CALLS | _item_returning_functions(functions)
    graph_items = {
        str(item.get("Name", "")).casefold()
        for item in project.iter_objects()
        if str(item.get("Type", "")).casefold() == "titem" and str(item.get("Name", "")).strip()
    }
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    for container in _iter_code_containers(project):
        item_vars = set(graph_items)
        for line_number, line in enumerate(container.lines, start=1):
            masked = _mask_non_code(line)
            # Evaluate anchors before assignments on the same statement so a
            # previous value is not accidentally replaced by the result lhs.
            for _position, arguments in _call_arguments(masked, "RndObject"):
                if len(arguments) < 3:
                    continue
                anchor = arguments[2]
                anchor_calls = {call.casefold() for call in _calls(anchor)}
                anchor_identifiers = {
                    value.casefold() for value in IDENTIFIER_RE.findall(anchor)
                }
                if not (anchor_calls & sources or anchor_identifiers & item_vars):
                    continue
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-rndobject-anchor-type",
                        "Третий аргумент UtilityFunctions.RndObject доказан как Item, но DLL принимает только поддерживаемый мировой anchor (Player/Ship/Planet/Star); для независимого броска используйте Rnd",
                        path,
                        f"{container.location}:{line_number}",
                        line.strip(),
                    )
                )
            for match in assignment.finditer(masked):
                target = match.group(1).casefold()
                expression = match.group(2)
                calls = {call.casefold() for call in _calls(expression)}
                identifiers = {value.casefold() for value in IDENTIFIER_RE.findall(expression)}
                if calls & sources or identifiers & item_vars:
                    item_vars.add(target)
                else:
                    item_vars.discard(target)
    return issues
_PROVEN_NON_STRING_STATE_RE = re.compile(
    r"(?:[-+]?\d+(?:\.\d+)?|true|false|null)",
    re.IGNORECASE,
)


def _has_id_to_ship_guard(prefix: str, variable: str) -> bool:
    """Prove that a simple IdToShip argument is greater than reserved IDs.

    SRHD 2.1.2500 does not return a safe null handle for ``IdToShip(0)``.
    The scripting reference also explicitly requires an ID greater than 1.
    Accept only an enclosing positive check or an early-exit negative guard;
    a plain ``if(id)`` still permits the reserved ID 1.
    """

    escaped = re.escape(variable)
    positive = re.compile(
        rf"\bif\s*\(\s*(?:{escaped}\s*>\s*1|{escaped}\s*>=\s*2)\s*\)",
        re.IGNORECASE,
    )
    negative_exit = re.compile(
        rf"\bif\s*\(\s*(?:{escaped}\s*<=\s*1|{escaped}\s*<\s*2)\s*\)"
        rf"\s*(?:\{{\s*)?(?:exit|return)\b",
        re.IGNORECASE | re.DOTALL,
    )
    return bool(positive.search(prefix) or negative_exit.search(prefix))


def _lint_id_to_ship_guards(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject IdToShip calls that can receive the reserved IDs 0 or 1."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for block in functions.values():
        masked_lines = [_mask_non_code(line) for line in block.lines]
        for line_offset, masked in enumerate(masked_lines):
            for _position, arguments in _call_arguments(masked, "IdToShip"):
                if not arguments:
                    continue
                argument = arguments[0].strip()
                literal = re.fullmatch(r"[-+]?\d+", argument)
                if literal:
                    if int(argument) > 1:
                        continue
                else:
                    variable = _simple_identifier(argument)
                    if variable is None:
                        # Expressions such as Id(ship) carry their own object
                        # provenance and are outside this simple guard proof.
                        continue
                    prefix = "\n".join(masked_lines[: line_offset + 1])
                    if _has_id_to_ship_guard(prefix, variable):
                        continue
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-id-to-ship-reserved-id",
                        "IdToShip требует доказанный ID больше 1; при ID 0 движок может вернуть непригодный указатель, а следующий ShipInScript/ShipStar аварийно завершит ход",
                        path,
                        f"{block.location} line {block.start_line + line_offset}",
                        block.lines[line_offset].strip(),
                    )
                )
    return issues


def _lint_suppressed_shipjoin_state(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject locked joined ships whose automatic initial state is disabled.

    A non-string third ShipJoin argument explicitly suppresses automatic state
    entry.  Locking such an NPC without a subsequent ChangeState leaves the
    engine warrior without valid AI state and can crash TWarrior.NextDay.
    """

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for block in functions.values():
        sites = _function_call_sites(block)
        for line_offset, _depth, call, arguments in sites:
            if call != "shipjoin" or len(arguments) < 3:
                continue
            if not _PROVEN_NON_STRING_STATE_RE.fullmatch(arguments[2].strip()):
                continue
            ship = _simple_identifier(arguments[1])
            if ship is None:
                continue
            later_sites = [site for site in sites if site[0] >= line_offset]
            locks_ship = any(
                later_call == "orderlock"
                and len(later_arguments) >= 2
                and _simple_identifier(later_arguments[0]) == ship
                and later_arguments[1].strip() == "1"
                for _later_line, _later_depth, later_call, later_arguments in later_sites
            )
            changes_state = any(
                later_call == "changestate"
                and len(later_arguments) >= 2
                and _simple_identifier(later_arguments[1]) == ship
                for _later_line, _later_depth, later_call, later_arguments in later_sites
            )
            if not locks_ship or changes_state:
                continue
            issues.append(
                RuntimeIssue(
                    "error",
                    "runtime-shipjoin-state-suppressed",
                    "ShipJoin получает нестроковый третий аргумент и отключает начальное State, после чего корабль блокируется через OrderLock без ChangeState; используйте ShipJoin(group, ship), строковое имя State или явно вызовите ChangeState",
                    path,
                    f"{block.location} line {block.start_line + line_offset}",
                    block.lines[line_offset].strip(),
                )
            )
    return issues
_SHIP_IN_CURRENT_GUARD_RE = re.compile(
    r"if\s*\(\s*!\s*ShipInCurScript\s*\(\s*"
    r"(?P<ship>[A-Za-z_][A-Za-z0-9_]*)\s*\)\s*\)\s*"
    r"ShipJoin\s*\(\s*[A-Za-z_][A-Za-z0-9_]*\s*,\s*(?P=ship)\b",
    re.IGNORECASE,
)


def _lint_shipjoin_guarded_by_script_membership(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject a script-ownership test used as a group-membership test.

    ``ShipInCurScript(ship)`` only says that some object in the current script
    owns the ship.  It does not prove that the ship belongs to the specific
    group passed to ``ShipJoin``.  Guarding the join this way can leave a newly
    bought transport/warrior under vanilla AI while the intended group remains
    empty, so route setup and scripted orders silently never start.
    """

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for block in functions.values():
        masked = _mask_non_code(block.text)
        for match in _SHIP_IN_CURRENT_GUARD_RE.finditer(masked):
            line_offset = masked.count("\n", 0, match.start())
            issues.append(
                RuntimeIssue(
                    "error",
                    "runtime-shipjoin-script-membership-guard",
                    "ShipInCurScript проверяет принадлежность всему скрипту, а не целевой TGroup; такой guard может пропустить обязательный ShipJoin и оставить корабль с ванильным грузом/ИИ. Для нового корабля вызывайте ShipJoin безусловно либо отдельно проверяйте GroupShip целевой группы",
                    path,
                    f"{block.location} line {block.start_line + line_offset}",
                    block.lines[line_offset].strip(),
                )
            )
    return issues


def _variable_definitions(lines: list[str]) -> set[str]:
    masked = _mask_non_code("\n".join(lines))
    return {
        match.group(1).casefold()
        for pattern in (VARIABLE_DECL_RE, VARIABLE_ASSIGN_RE)
        for match in pattern.finditer(masked)
    }


def _lint_runtime_cross_block_variables(project: RsonProject) -> list[RuntimeIssue]:
    """Reject runtime references to variables owned by another code object.

    RScript compiles Turn operations, statements and action handlers as separate
    scopes.  The compiler may still emit SCR when one of them reads a variable
    assigned elsewhere, while the game later stops with
    ``Not link var :variable`` when evaluating that runtime object.
    """
    definitions: dict[str, set[tuple[int | None, str]]] = {}
    shared_tvars = {
        str(item.get("Name", "")).casefold()
        for item in project.iter_objects()
        if str(item.get("Type", "")).casefold() == "tvar" and str(item.get("Name", "")).strip()
    }
    containers: list[tuple[dict[str, Any], str, list[str]]] = []
    for item in project.iter_objects():
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        for field, value in item.items():
            if field in {"Code", "ActCode", "LinkCode"} and isinstance(value, list):
                lines = [str(line) for line in value]
            elif field.casefold().endswith("code") and isinstance(value, str):
                lines = value.splitlines()
            else:
                continue
            containers.append((item, field, lines))
            for variable in _variable_definitions(lines):
                definitions.setdefault(variable, set()).add((object_id, field))

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for item, field, lines in containers:
        code_type = str(item.get("Code.Type", "")).casefold()
        is_turn_code = field == "Code" and code_type == "turn"
        is_action_code = field.casefold() in {"actcode", "linkcode", "onactcode"}
        if not (is_turn_code or is_action_code):
            continue
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        local = _variable_definitions(lines)
        reported: set[str] = set()
        for line_number, line in enumerate(lines, start=1):
            masked = _mask_non_code(line)
            for match in IDENTIFIER_RE.finditer(masked):
                variable = match.group(0).casefold()
                if variable in shared_tvars:
                    continue
                owners = definitions.get(variable, set())
                if not owners or variable in local or variable in reported:
                    continue
                if owners == {(object_id, field)}:
                    continue
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-cross-block-variable-reference",
                        f"Runtime-объект не слинкует переменную {match.group(0)}, определённую в другом RSON code object; объедините чтение и определение в одном объекте",
                        path,
                        f"object #{object_id} {field}:{line_number}",
                        line.strip(),
                    )
                )
                reported.add(variable)
    return issues


def _lint_linked_empty_runtime_code(project: RsonProject) -> list[RuntimeIssue]:
    """Reject empty code arrays on linked Turn graph objects.

    RScript 4.10f can hang indefinitely while compiling even a tiny project
    when an active graph chain reaches a Top/statement with ``Code=[]``.  Empty
    isolated editor templates are ignored because they are not executable.
    """
    objects = {
        item["#"]: item
        for item in project.iter_objects()
        if isinstance(item.get("#"), int)
        and str(item.get("Code.Type", "")).casefold() == "turn"
    }
    if not objects:
        return []

    outgoing: dict[int, set[int]] = {object_id: set() for object_id in objects}
    incoming: dict[int, set[int]] = {object_id: set() for object_id in objects}
    linked: set[int] = set()
    links = project.data.get("Visual.Links", [])
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            begin = link.get("Begin")
            end = link.get("End")
            if begin in objects:
                linked.add(begin)
            if end in objects:
                linked.add(end)
            if begin in objects and end in objects:
                outgoing[begin].add(end)
                incoming[end].add(begin)
    if not linked:
        return []

    roots = {object_id for object_id in linked if not incoming[object_id]}
    active: set[int] = set()
    pending = list(roots)
    while pending:
        object_id = pending.pop()
        if object_id in active:
            continue
        active.add(object_id)
        pending.extend(outgoing[object_id])
    # A closed linked cycle has no syntactic root but is still unsafe if the
    # engine can enter it through an implicit runtime edge.
    active.update(linked - active)

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for object_id in sorted(active):
        item = objects[object_id]
        for field in ("Code", "ActCode", "LinkCode"):
            value = item.get(field)
            if isinstance(value, list) and not value:
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-linked-empty-code",
                        f"Связанный runtime-объект #{object_id} содержит пустой {field}=[]; RScript может зависнуть, добавьте рабочий код или уникальную no-op строку",
                        path,
                        f"object #{object_id} {field}",
                        f"{field}=[]",
                    )
                )
    return issues
