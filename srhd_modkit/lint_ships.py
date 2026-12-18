from __future__ import annotations

import re

from .lint_core import (
    _ORDER_MUTATION_CALLS,
    _SHIP_EFFECT_CALLS,
    _WORLD_OBJECT_ARGUMENT_TYPES,
    IDENTIFIER_RE,
    FunctionBlock,
    RuntimeIssue,
    _brace_block_end,
    _call_arguments,
    _calls,
    _code_line_contexts,
    _condition_call_polarity,
    _exiting_if_condition,
    _first_if_condition,
    _function_call_sites,
    _function_parameters,
    _has_late_transit_guard,
    _has_transit_guard_before,
    _iter_code_containers,
    _line_call_sites,
    _line_depths,
    _mask_non_code,
    _mobile_ship_returning_functions,
    _mobile_ship_variables,
    _order_call_mutates,
    _runtime_analysis_blocks,
    _simple_identifier,
    _variable_reassigned,
)
from .scripts import RsonProject


def _ship_guard_flags_before(
    block: FunctionBlock,
    line_offset: int,
    variable: str,
) -> set[str]:
    """Find booleans whose current value proves a ship is safe for ShipStar."""

    flags: dict[str, bool] = {}
    declaration = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*(.*)$",
        re.IGNORECASE | re.DOTALL,
    )
    prefix = "\n".join(block.lines[1:line_offset])
    for statement in prefix.split(";"):
        matches = list(declaration.finditer(_mask_non_code(statement)))
        if not matches:
            continue
        match = matches[-1]
        name = match.group(1).casefold()
        expression = match.group(2)
        flags[name] = (
            "&&" in expression
            and "||" not in expression
            and True
            in _condition_call_polarity(expression, "ShipInNormalSpace", variable)
            and False
            in _condition_call_polarity(expression, "ShipIsTakeoff", variable)
        )
    return {name for name, proven in flags.items() if proven}


def _condition_uses_positive_flag(condition: str, flags: set[str]) -> bool:
    return any(
        re.search(
            rf"(?<![!A-Za-z0-9_]){re.escape(name)}\b(?!\s*(?:==|<=)\s*0\b)",
            condition,
            re.IGNORECASE,
        )
        for name in flags
    )


def _ship_placement_guards_before(
    block: FunctionBlock,
    line_offset: int,
    call_position: int,
    variable: str,
) -> tuple[bool, bool]:
    """Prove normal-space and completed-takeoff guards for one call site."""

    lines = block.lines
    depths = _line_depths(lines)
    normal = False
    completed_takeoff = False
    guard_flags = _ship_guard_flags_before(block, line_offset, variable)

    for index in range(1, line_offset + 1):
        end = min(line_offset + 1, index + 8)
        window_lines = list(lines[index:end])
        if line_offset < end:
            window_lines[line_offset - index] = window_lines[line_offset - index][
                :call_position
            ]
        condition = _exiting_if_condition("\n".join(window_lines))
        if condition is None or "&&" in condition:
            continue
        if depths[index] > depths[line_offset] or _variable_reassigned(
            lines, variable, index + 1, line_offset + 1
        ):
            continue
        normal |= False in _condition_call_polarity(
            condition, "ShipInNormalSpace", variable
        )
        completed_takeoff |= True in _condition_call_polarity(
            condition, "ShipIsTakeoff", variable
        )

    for index in range(1, line_offset + 1):
        if _brace_block_end(lines, index) < line_offset:
            continue
        condition = _first_if_condition("\n".join(lines[index : min(line_offset + 1, index + 8)]))
        if condition is None or "||" in condition:
            continue
        if _variable_reassigned(lines, variable, index + 1, line_offset + 1):
            continue
        normal |= True in _condition_call_polarity(
            condition, "ShipInNormalSpace", variable
        )
        completed_takeoff |= False in _condition_call_polarity(
            condition, "ShipIsTakeoff", variable
        )
        if _condition_uses_positive_flag(condition, guard_flags):
            normal = True
            completed_takeoff = True

    same_line = _mask_non_code(lines[line_offset][:call_position])
    condition = _first_if_condition(same_line)
    if condition is not None and "||" not in condition and "&&" not in condition:
        normal |= True in _condition_call_polarity(
            condition, "ShipInNormalSpace", variable
        )
        completed_takeoff |= False in _condition_call_polarity(
            condition, "ShipIsTakeoff", variable
        )
        if _condition_uses_positive_flag(condition, guard_flags):
            normal = True
            completed_takeoff = True
    if line_offset > 1:
        previous_line = _mask_non_code(lines[line_offset - 1])
        previous_condition = _first_if_condition(previous_line)
        if (
            previous_condition is not None
            and previous_line.rstrip().endswith(")")
            and _condition_uses_positive_flag(previous_condition, guard_flags)
        ):
            normal = True
            completed_takeoff = True
    return normal, completed_takeoff


def _lint_shipstar_on_unplaced_ship(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject ShipStar on a mobile ship before dock/takeoff state is excluded."""

    path = str(project.path) if project.path else None
    returning = _mobile_ship_returning_functions(functions)
    issues: list[RuntimeIssue] = []
    reported: set[tuple[int | None, str, int, str]] = set()
    for block in _runtime_analysis_blocks(project, functions).values():
        mobile = _mobile_ship_variables(block, returning)
        for line_offset, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)
            for position, arguments in _call_arguments(masked, "ShipStar"):
                if not arguments or (variable := _simple_identifier(arguments[0])) not in mobile:
                    continue
                normal, completed_takeoff = _ship_placement_guards_before(
                    block, line_offset, position, variable
                )
                if normal and completed_takeoff:
                    continue
                key = (block.object_id, block.field, block.start_line + line_offset, variable)
                if key in reported:
                    continue
                reported.add(key)
                missing = []
                if not normal:
                    missing.append("ShipInNormalSpace")
                if not completed_takeoff:
                    missing.append("!ShipIsTakeoff")
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-shipstar-on-docked-ship",
                        f"ShipStar({variable}) вызывается до доказательства {', '.join(missing)}; "
                        "посаженный или ещё взлетающий корабль может вызвать EAccessViolation. "
                        "Сначала обработайте GetShipPlanet/GetShipRuins, затем проверяйте normal-space и завершённый взлёт",
                        path,
                        f"{block.location} line {block.start_line + line_offset}",
                        line.strip(),
                    )
                )
    return issues


def _starships_member_variables(block: FunctionBlock) -> set[str]:
    """Find values obtained from the two-argument StarShips member accessor."""

    members: set[str] = set()
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    changed = True
    while changed:
        changed = False
        for line in block.lines[1:]:
            for match in assignment.finditer(_mask_non_code(line)):
                target = match.group(1).casefold()
                expression = match.group(2)
                from_star = any(
                    len(arguments) >= 2
                    for _position, arguments in _call_arguments(expression, "StarShips")
                )
                calls = _calls(expression)
                aliases_member = not calls and bool(
                    {
                        value.casefold()
                        for value in IDENTIFIER_RE.findall(expression)
                    }
                    & members
                )
                if (from_star or aliases_member) and target not in members:
                    members.add(target)
                    changed = True
    return members


def _ship_type_condition_proves_mobile(
    condition: str,
    variable: str,
    *,
    taken_branch: bool,
) -> bool:
    ship_type = rf"ShipTypeN\s*\(\s*{re.escape(variable)}\s*\)"
    mobile = (
        rf"(?:{ship_type}\s*<\s*t_RC\b|t_RC\s*>\s*{ship_type})"
    )
    stationary = (
        rf"(?:{ship_type}\s*>=\s*t_RC\b|t_RC\s*<=\s*{ship_type})"
    )
    pattern = mobile if taken_branch else stationary
    return bool(re.search(pattern, condition, re.IGNORECASE))


def _starships_member_has_mobile_type_guard(
    block: FunctionBlock,
    line_offset: int,
    call_position: int,
    variable: str,
) -> bool:
    lines = block.lines
    depths = _line_depths(lines)
    for index in range(1, line_offset + 1):
        end = min(line_offset + 1, index + 8)
        window_lines = list(lines[index:end])
        if line_offset < end:
            window_lines[line_offset - index] = window_lines[line_offset - index][
                :call_position
            ]
        condition = _exiting_if_condition("\n".join(window_lines))
        if condition is None or "&&" in condition:
            continue
        if depths[index] > depths[line_offset] or _variable_reassigned(
            lines, variable, index + 1, line_offset + 1
        ):
            continue
        if _ship_type_condition_proves_mobile(
            condition, variable, taken_branch=False
        ):
            return True

    for index in range(1, line_offset + 1):
        if _brace_block_end(lines, index) < line_offset:
            continue
        condition = _first_if_condition(
            "\n".join(lines[index : min(line_offset + 1, index + 8)])
        )
        if condition is None or "||" in condition:
            continue
        if _variable_reassigned(lines, variable, index + 1, line_offset + 1):
            continue
        if _ship_type_condition_proves_mobile(
            condition, variable, taken_branch=True
        ):
            return True

    # A type check in the same boolean expression is not a safety proof:
    # SRHD's RScript runtime does not reliably short-circuit &&/|| operands.
    return False


def _lint_shipistakeoff_on_starships_member(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """StarShips also enumerates stations, where ShipIsTakeoff is unsafe."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    reported: set[tuple[int | None, str, int, str]] = set()
    for block in _runtime_analysis_blocks(project, functions).values():
        members = _starships_member_variables(block)
        if not members:
            continue
        for line_offset, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)
            for position, arguments in _call_arguments(masked, "ShipIsTakeoff"):
                if not arguments or (variable := _simple_identifier(arguments[0])) not in members:
                    continue
                if _starships_member_has_mobile_type_guard(
                    block, line_offset, position, variable
                ):
                    continue
                key = (block.object_id, block.field, block.start_line + line_offset, variable)
                if key in reported:
                    continue
                reported.add(key)
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-shipistakeoff-on-unproven-starships-member",
                        f"ShipIsTakeoff({variable}) получает элемент StarShips без доминирующего ShipTypeN({variable}) < t_RC; StarShips включает станции, для которых lifecycle-вызов способен вызвать EAccessViolation",
                        path,
                        f"{block.location} line {block.start_line + line_offset}",
                        line.strip(),
                    )
                )
    return issues
_OPAQUE_SHIP_DEREFERENCE_CALLS = {
    "coordx",
    "coordy",
    "dist",
    "getshipplanet",
    "getshipruins",
    "id",
    "name",
}


def _dereferences_ship_handle(call: str) -> bool:
    return (
        call in _OPAQUE_SHIP_DEREFERENCE_CALLS
        or call.startswith("ship")
        or call.startswith("order")
    )


def _lint_shipgetbad_opaque_dereferences(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Treat ShipGetBad results as opaque until a live object is re-resolved."""

    blocks = _runtime_analysis_blocks(project, functions)
    initial_parameters: dict[str, set[int]] = {name: set() for name in blocks}
    returning_tainted: set[str] = set()
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )

    def analyze(block: FunctionBlock, *, collect_issues: bool) -> tuple[bool, list[RuntimeIssue]]:
        function_key = block.name.casefold()
        parameters = _function_parameters(block)
        tainted = {
            parameters[index]
            for index in initial_parameters[function_key]
            if index < len(parameters)
        }
        returns_raw = False
        found: list[RuntimeIssue] = []
        for line_offset, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)
            for match in assignment.finditer(masked):
                target = match.group(1).casefold()
                expression = match.group(2)
                calls = {call.casefold() for call in _calls(expression)}
                identifiers = {
                    value.casefold() for value in IDENTIFIER_RE.findall(expression)
                }
                raw = "shipgetbad" in calls or bool(calls & returning_tainted)
                if not calls:
                    raw |= bool(identifiers & tainted)
                if target == "result":
                    returns_raw |= raw
                elif raw:
                    tainted.add(target)
                else:
                    tainted.discard(target)

            for _position, call, arguments in _line_call_sites(masked):
                tainted_arguments = [
                    index
                    for index, argument in enumerate(arguments)
                    if (
                        {
                            value.casefold() for value in IDENTIFIER_RE.findall(argument)
                        }
                        & tainted
                        or "shipgetbad" in {
                            value.casefold() for value in _calls(argument)
                        }
                        or bool(
                            {value.casefold() for value in _calls(argument)}
                            & returning_tainted
                        )
                    )
                ]
                if not tainted_arguments:
                    continue
                if call in initial_parameters:
                    initial_parameters[call].update(tainted_arguments)
                    continue
                if not collect_issues or not _dereferences_ship_handle(call):
                    continue
                for argument_index in tainted_arguments:
                    found.append(
                        RuntimeIssue(
                            "error",
                            "runtime-shipgetbad-opaque-dereference",
                            f"Аргумент {argument_index + 1} вызова {call} происходит из ShipGetBad и разыменовывается без повторного разрешения среди живых кораблей текущей системы; raw handle разрешён только для ==/!= до live-membership и type guard",
                            str(project.path) if project.path else None,
                            f"{block.location} line {block.start_line + line_offset}",
                            line.strip(),
                        )
                    )
        return returns_raw, found

    changed = True
    while changed:
        before_parameters = {name: set(values) for name, values in initial_parameters.items()}
        before_returns = set(returning_tainted)
        for name, block in blocks.items():
            returns_raw, _found = analyze(block, collect_issues=False)
            if returns_raw:
                returning_tainted.add(name)
        changed = before_parameters != initial_parameters or before_returns != returning_tainted

    issues: list[RuntimeIssue] = []
    seen: set[tuple[str | None, str | None, str | None]] = set()
    for block in blocks.values():
        _returns_raw, found = analyze(block, collect_issues=True)
        for issue in found:
            key = (issue.code, issue.location, issue.evidence)
            if key not in seen:
                seen.add(key)
                issues.append(issue)
    return issues


def _unguarded_order_summaries(
    functions: dict[str, FunctionBlock],
) -> dict[str, set[int]]:
    summaries: dict[str, set[int]] = {name: set() for name in functions}
    sites = {name: _function_call_sites(block) for name, block in functions.items()}
    changed = True
    while changed:
        changed = False
        for name, block in functions.items():
            parameters = _function_parameters(block)
            if not parameters:
                continue
            for line_offset, _depth, call, arguments in sites[name]:
                if line_offset == 0:
                    continue
                affected: list[str] = []
                if _order_call_mutates(call, arguments):
                    actual = _simple_identifier(arguments[_ORDER_MUTATION_CALLS[call]])
                    if actual:
                        affected.append(actual)
                for parameter_index in summaries.get(call, set()):
                    if parameter_index < len(arguments):
                        actual = _simple_identifier(arguments[parameter_index])
                        if actual:
                            affected.append(actual)
                for actual in affected:
                    if actual not in parameters or _has_transit_guard_before(
                        block, line_offset, actual
                    ):
                        continue
                    caller_index = parameters.index(actual)
                    if caller_index not in summaries[name]:
                        summaries[name].add(caller_index)
                        changed = True
    return summaries


def _lint_order_rewrite_before_hyperspace_guard(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject an order mutation placed before its own hyperspace barrier."""

    summaries = _unguarded_order_summaries(functions)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    reported: set[tuple[str, str]] = set()
    for name, block in functions.items():
        for line_offset, _depth, call, arguments in _function_call_sites(block):
            if line_offset == 0:
                continue
            affected: list[str] = []
            if _order_call_mutates(call, arguments):
                actual = _simple_identifier(arguments[_ORDER_MUTATION_CALLS[call]])
                if actual:
                    affected.append(actual)
            for parameter_index in summaries.get(call, set()):
                if parameter_index < len(arguments):
                    actual = _simple_identifier(arguments[parameter_index])
                    if actual:
                        affected.append(actual)
            for actual in affected:
                if (name, actual) in reported or _has_transit_guard_before(
                    block, line_offset, actual
                ):
                    continue
                if not _has_late_transit_guard(block, line_offset, actual):
                    continue
                reported.add((name, actual))
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-order-rewrite-in-hyperspace",
                        f"{block.name} меняет приказ/боевую цель корабля {actual} до проверки ShipInHyperSpace; поздний guard не предотвращает отмену незавершённого прыжка. Перенесите transit-barrier перед первым Order*/ShipSetBad",
                        path,
                        f"{block.location} line {block.start_line + line_offset}",
                        block.lines[line_offset].strip(),
                    )
                )
    return issues


def _group_key(expression: str) -> str:
    return _simple_identifier(expression) or re.sub(r"\s+", "", expression).casefold()


def _lint_post_group_mutation_dereference(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    summaries: dict[str, dict[str, set[int]]],
) -> list[RuntimeIssue]:
    """Reject group/ship reads after a helper mutates the same live member."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    assignment = re.compile(
        r"(?:\b(?:int|dword)\s+)?\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    group_read_calls = {"groupcount", "groupship", "grouptoship"}
    reported: set[tuple[str, str]] = set()
    for name, block in functions.items():
        aliases: dict[str, str] = {}
        tainted_groups: dict[str, int] = {}
        tainted_ships: dict[str, int] = {}
        depth = 0
        for line_offset, line in enumerate(block.lines):
            masked = _mask_non_code(line)
            depth_before = depth
            depth += masked.count("{") - masked.count("}")
            if line_offset and re.fullmatch(
                r"\s*(?:exit|return|continue)\s*;?\s*", masked, re.IGNORECASE
            ):
                tainted_groups = {
                    key: origin for key, origin in tainted_groups.items() if origin < depth_before
                }
                tainted_ships = {
                    key: origin for key, origin in tainted_ships.items() if origin < depth_before
                }
                continue

            for match in assignment.finditer(masked):
                target = match.group(1).casefold()
                expression = match.group(2)
                group_calls = _call_arguments(expression, "GroupShip") or _call_arguments(
                    expression, "GroupToShip"
                )
                if group_calls and group_calls[0][1]:
                    aliases[target] = _group_key(group_calls[0][1][0])
                else:
                    alias = _simple_identifier(expression)
                    if alias in aliases:
                        aliases[target] = aliases[alias]

            for _position, call, arguments in _line_call_sites(masked):
                if call in group_read_calls and arguments:
                    group = _group_key(arguments[0])
                    if group in tainted_groups and (name, group) not in reported:
                        reported.add((name, group))
                        issues.append(
                            RuntimeIssue(
                                "error",
                                "runtime-post-group-mutation-dereference",
                                f"{block.name} повторно читает группу {group} после изменения её живого корабля в том же вызове; завершите внешний обработчик и продолжите на следующем Turn",
                                path,
                                f"{block.location} line {block.start_line + line_offset}",
                                line.strip(),
                            )
                        )

                if call in _WORLD_OBJECT_ARGUMENT_TYPES and arguments:
                    ship = _simple_identifier(arguments[0])
                    if (
                        ship in tainted_ships
                        and "ship" in _WORLD_OBJECT_ARGUMENT_TYPES[call].values()
                        and (name, ship) not in reported
                    ):
                        reported.add((name, ship))
                        issues.append(
                            RuntimeIssue(
                                "error",
                                "runtime-post-group-mutation-dereference",
                                f"{block.name} разыменовывает старый Ship handle {ship} после изменения/выхода корабля в том же вызове",
                                path,
                                f"{block.location} line {block.start_line + line_offset}",
                                line.strip(),
                            )
                        )

                effects_by_actual: dict[str, set[str]] = {}
                direct_effect = _SHIP_EFFECT_CALLS.get(call)
                if direct_effect and arguments:
                    actual = _simple_identifier(arguments[0])
                    if actual:
                        effects_by_actual.setdefault(actual, set()).add(direct_effect)
                for effect, parameter_indexes in summaries.get(call, {}).items():
                    for parameter_index in parameter_indexes:
                        if parameter_index >= len(arguments):
                            continue
                        actual = _simple_identifier(arguments[parameter_index])
                        if actual:
                            effects_by_actual.setdefault(actual, set()).add(effect)
                for actual, effects in effects_by_actual.items():
                    if effects & {"takes_off", "ships_out"}:
                        tainted_ships[actual] = depth_before
                    if effects & {"mutates", "takes_off", "ships_out"} and actual in aliases:
                        tainted_groups[aliases[actual]] = depth_before
    return issues


def _lint_cleanup_without_turn_gate(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    summaries: dict[str, dict[str, set[int]]],
) -> list[RuntimeIssue]:
    """Warn when a Turn cleanup relies on exit but has no date throttle."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for container in _iter_code_containers(project):
        if container.field != "Code" or container.code_type != "turn":
            continue
        depths, contexts = _code_line_contexts(list(container.lines))
        top_lines = [
            _mask_non_code(line) if contexts[index] is None else ""
            for index, line in enumerate(container.lines)
        ]
        text = "\n".join(top_lines)
        timer_guard = re.compile(
            r"\bif\s*\(\s*(?:"
            r"CurTurn\s*\(\s*\)\s*<\s*(?P<right>[A-Za-z_][A-Za-z0-9_]*)|"
            r"(?P<left>[A-Za-z_][A-Za-z0-9_]*)\s*>\s*CurTurn\s*\(\s*\)"
            r")\s*\)\s*(?:\{\s*)?exit\b",
            re.IGNORECASE,
        )
        timers = {
            (match.group("right") or match.group("left")).casefold()
            for match in timer_guard.finditer(text)
        }

        for index, line in enumerate(container.lines):
            if contexts[index] is not None:
                continue
            masked = top_lines[index]
            mutations: list[str] = []
            for _position, call, arguments in _line_call_sites(masked):
                if call in {"shipout", "shipdestroy"} and arguments:
                    mutations.append(call)
                elif summaries.get(call, {}).get("ships_out"):
                    mutations.append(call)
            if not mutations:
                continue
            following = "\n".join(top_lines[index : min(len(top_lines), index + 8)])
            if not re.search(r"\b(?:exit|return)\b", following, re.IGNORECASE):
                continue
            gate_window = "\n".join(
                top_lines[max(0, index - 24) : min(len(top_lines), index + 8)]
            )
            throttled = any(
                re.search(
                    rf"\b{re.escape(timer)}\s*=(?!=)\s*CurTurn\s*\(\s*\)\s*\+\s*(?:1\b|max\s*\(\s*1\b)",
                    gate_window,
                    re.IGNORECASE,
                )
                for timer in timers
            )
            if throttled:
                continue
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-cleanup-without-turn-gate",
                    "Turn-cleanup удаляет/выводит корабль и делает exit, но не имеет парного барьера CurTurn()<next_turn и next_turn=CurTurn()+1; глобальный обработчик может войти повторно в ту же игровую дату",
                    path,
                    f"{container.location}:{index + 1}",
                    line.strip(),
                )
            )
    return issues


def _has_safe_follow_context(
    lines: tuple[str, ...],
    line_offset: int,
    actor: str,
    target: str,
) -> bool:
    prefix = _mask_non_code("\n".join(lines[: line_offset + 1]))
    actor_re = re.escape(actor)
    target_re = re.escape(target)
    target_normal = re.search(
        rf"\bShipInNormalSpace\s*\(\s*{target_re}\s*\)", prefix, re.IGNORECASE
    )
    actor_normal = re.search(
        rf"\bShipInNormalSpace\s*\(\s*{actor_re}\s*\)", prefix, re.IGNORECASE
    )
    same_star = re.search(
        rf"ShipStar\s*\(\s*{actor_re}\s*\)\s*==\s*ShipStar\s*\(\s*{target_re}\s*\)|"
        rf"ShipStar\s*\(\s*{target_re}\s*\)\s*==\s*ShipStar\s*\(\s*{actor_re}\s*\)",
        prefix,
        re.IGNORECASE,
    )
    mismatch_exit = re.search(
        rf"ShipStar\s*\(\s*{actor_re}\s*\)\s*!=\s*ShipStar\s*\(\s*{target_re}\s*\)[^;{{}}]*(?:\)|&&|\|\|)[^{{}}]*(?:exit|continue|return)|"
        rf"ShipStar\s*\(\s*{target_re}\s*\)\s*!=\s*ShipStar\s*\(\s*{actor_re}\s*\)[^;{{}}]*(?:\)|&&|\|\|)[^{{}}]*(?:exit|continue|return)",
        prefix,
        re.IGNORECASE | re.DOTALL,
    )
    return bool(target_normal and actor_normal and (same_star or mismatch_exit))


def _lint_stale_shipgetbad_follow(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Warn when a transient ShipGetBad target is propagated without validation."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    assignment = re.compile(
        r"(?:\b(?:int|dword)\s+)?\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    for container in _iter_code_containers(project):
        _depths, contexts = _code_line_contexts(list(container.lines))
        targets_by_scope: dict[str, dict[str, str]] = {}
        reported: set[tuple[str, str]] = set()
        for line_offset, line in enumerate(container.lines):
            scope = contexts[line_offset] or "<top>"
            targets = targets_by_scope.setdefault(scope, {})
            masked = _mask_non_code(line)
            for match in assignment.finditer(masked):
                target = match.group(1).casefold()
                calls = _call_arguments(match.group(2), "ShipGetBad")
                if calls and calls[0][1] and (
                    protected := _simple_identifier(calls[0][1][0])
                ):
                    targets[target] = protected
                elif match.group(2).strip() == "0":
                    targets.pop(target, None)
            for _position, call, arguments in _line_call_sites(masked):
                if call == "groupsetbad" and len(arguments) >= 2:
                    target = _simple_identifier(arguments[1])
                    if target in targets and (scope, target) not in reported:
                        reported.add((scope, target))
                        issues.append(
                            RuntimeIssue(
                                "warning",
                                "runtime-stale-shipgetbad-follow",
                                f"Цель {target} из ShipGetBad без проверки распространяется на всю группу через GroupSetBad; очистите stale target при разрыве систем и валидируйте normal-space/ShipStar перед follow",
                                path,
                                f"{container.location}:{line_offset + 1}",
                                line.strip(),
                            )
                        )
                if call != "orderfollowship" or len(arguments) < 2:
                    continue
                actor = _simple_identifier(arguments[0])
                target = _simple_identifier(arguments[1])
                if not actor or target not in targets or (scope, target) in reported:
                    continue
                if _has_safe_follow_context(container.lines, line_offset, actor, target):
                    continue
                reported.add((scope, target))
                issues.append(
                    RuntimeIssue(
                        "warning",
                        "runtime-stale-shipgetbad-follow",
                        f"OrderFollowShip использует {target} из ShipGetBad без доказанных normal-space и общей ShipStar; цель может остаться stale после межсистемного разрыва",
                        path,
                        f"{container.location}:{line_offset + 1}",
                        line.strip(),
                    )
                )
    return issues


def _lint_landed_shipout_after_mutation(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    summaries: dict[str, dict[str, set[int]]],
) -> list[RuntimeIssue]:
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for name, block in functions.items():
        states: dict[str, set[str]] = {}
        reported: set[str] = set()
        # Only straight-line statements in the outer function body are joined.
        # Branch-local ShipOut calls are handled conservatively to avoid claiming
        # that mutually exclusive landed/space branches execute together.
        for line_offset, depth, call, arguments in _function_call_sites(block):
            if line_offset == 0 or depth != 1 or not arguments:
                continue
            effects_by_actual: dict[str, set[str]] = {}
            effect = _SHIP_EFFECT_CALLS.get(call)
            direct_actual = _simple_identifier(arguments[0])
            if effect and direct_actual:
                effects_by_actual.setdefault(direct_actual, set()).add(effect)
            callee = summaries.get(call)
            if callee is not None:
                for callee_effect, parameter_indexes in callee.items():
                    for parameter_index in parameter_indexes:
                        if parameter_index >= len(arguments):
                            continue
                        actual = _simple_identifier(arguments[parameter_index])
                        if actual:
                            effects_by_actual.setdefault(actual, set()).add(callee_effect)
            for actual, call_effects in effects_by_actual.items():
                before = set(states.get(actual, set()))
                if "ships_out" in call_effects and before & {"mutated", "takeoff"} and actual not in reported:
                    reported.add(actual)
                    reason = "разгрузки/изменения груза" if "mutated" in before else "OrderTakeOff"
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-landed-shipout-after-mutation",
                            f"{block.name} передаёт {actual} в ShipOut в том же прямом пути после {reason}; завершите обработчик и проверяйте выход в космос на следующем ходу",
                            path,
                            f"{block.location} line {block.start_line + line_offset}",
                            block.lines[line_offset].strip(),
                        )
                    )
                state = states.setdefault(actual, set())
                if "mutates" in call_effects:
                    state.add("mutated")
                if "takes_off" in call_effects:
                    state.add("takeoff")
    return issues


def _lint_group_shipout_iteration(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    summaries: dict[str, dict[str, set[int]]],
) -> list[RuntimeIssue]:
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for item in project.iter_objects():
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        for field in ("Code", "ActCode", "LinkCode"):
            value = item.get(field)
            if not isinstance(value, list):
                continue
            lines = [str(line) for line in value]
            _depths, contexts = _code_line_contexts(lines)
            index = 0
            while index < len(lines):
                header = _mask_non_code(lines[index])
                loop = re.search(r"\bfor\s*\((.*)\)", header, re.IGNORECASE)
                if not loop or "groupcount" not in loop.group(1).casefold():
                    index += 1
                    continue
                clauses = loop.group(1).split(";")
                if len(clauses) != 3:
                    index += 1
                    continue
                group_arguments = [
                    arguments[0]
                    for _position, arguments in _call_arguments(loop.group(1), "GroupCount")
                    if arguments
                ]
                group_keys = {
                    _simple_identifier(argument)
                    or re.sub(r"\s+", "", argument).casefold()
                    for argument in group_arguments
                }
                iterator_match = re.search(
                    r"(?:\bint\s+)?\b([A-Za-z_][A-Za-z0-9_]*)\s*=",
                    clauses[0],
                    re.IGNORECASE,
                )
                if not iterator_match:
                    index += 1
                    continue
                iterator = iterator_match.group(1).casefold()
                reverse = "groupcount" in clauses[0].casefold() and bool(
                    re.search(
                        rf"(?:--\s*{re.escape(iterator)}|{re.escape(iterator)}\s*--|{re.escape(iterator)}\s*=\s*{re.escape(iterator)}\s*-)",
                        clauses[2],
                        re.IGNORECASE,
                    )
                )

                cursor = index
                depth = 0
                opened = False
                while cursor < len(lines):
                    masked_line = _mask_non_code(lines[cursor])
                    if "{" in masked_line:
                        opened = True
                    depth += masked_line.count("{") - masked_line.count("}")
                    cursor += 1
                    if opened and depth <= 0:
                        break
                if not opened:
                    index += 1
                    continue
                body = lines[index:cursor]
                folded_body = _mask_non_code("\n".join(body))
                aliases = {
                    match.group(1).casefold()
                    for match in re.finditer(
                        rf"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*GroupShip\s*\([^,]+,\s*{re.escape(iterator)}\s*\)",
                        folded_body,
                        re.IGNORECASE,
                    )
                }
                removal_positions: list[int] = []
                for alias in aliases:
                    removal_positions.extend(
                        position
                        for position, arguments in _call_arguments(folded_body, "ShipOut")
                        if arguments and _simple_identifier(arguments[0]) == alias
                    )
                    for function_name, summary in summaries.items():
                        for position, arguments in _call_arguments(
                            folded_body, functions[function_name].name
                        ):
                            if any(
                                parameter_index < len(arguments)
                                and _simple_identifier(arguments[parameter_index]) == alias
                                for parameter_index in summary["ships_out"]
                            ):
                                removal_positions.append(position)
                if removal_positions and not reverse:
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-group-mutated-during-iteration",
                            f"Прямой обход GroupShip удаляет текущий корабль через ShipOut, после чего условие цикла повторно вызывает GroupCount; коррекция {iterator} не защищает итератор — вынесите удаление в обратный обход и завершите обработчик до следующего GroupCount",
                            path,
                            f"object #{object_id} {field}:{index + 1}",
                            lines[index].strip(),
                        )
                    )
                elif removal_positions:
                    recount_index = next(
                        (
                            candidate
                            for candidate in range(cursor, len(lines))
                            if contexts[candidate] == contexts[index]
                            and any(
                                (
                                    _simple_identifier(arguments[0])
                                    or re.sub(r"\s+", "", arguments[0]).casefold()
                                )
                                in group_keys
                                for _position, arguments in _call_arguments(
                                    _mask_non_code(lines[candidate]), "GroupCount"
                                )
                                if arguments
                            )
                        ),
                        None,
                    )
                    if recount_index is not None:
                        barrier = any(
                            re.search(r"\b(?:exit|return)\b", _mask_non_code(lines[candidate]), re.IGNORECASE)
                            for candidate in range(cursor, recount_index)
                            if contexts[candidate] == contexts[index]
                        )
                        if not barrier:
                            issues.append(
                                RuntimeIssue(
                                    "error",
                                    "runtime-group-recount-after-mutation",
                                    "После ShipOut код снова вызывает GroupCount в том же обработчике без exit/return; завершите обработчик сразу после обратного прохода и продолжите на следующем ходу",
                                    path,
                                    f"object #{object_id} {field}:{recount_index + 1}",
                                    lines[recount_index].strip(),
                                )
                            )
                index = max(cursor, index + 1)
    return issues
