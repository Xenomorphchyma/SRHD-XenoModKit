from __future__ import annotations

import re

from .lint_core import (
    _RSCRIPT_ARRAY_CALLS,
    _SHIP_EFFECT_CALLS,
    _WORLD_OBJECT_ARGUMENT_TYPES,
    ASSIGN_ZERO_RE,
    CALL_RE,
    FUNCTION_RE,
    FunctionBlock,
    RuntimeIssue,
    _brace_delta,
    _call_arguments,
    _call_graph,
    _calls,
    _code_line_contexts,
    _dialog_code_object_ids,
    _function_call_sites,
    _function_parameters,
    _item_returning_functions,
    _iter_code_containers,
    _line_call_sites,
    _mask_non_code,
    _persistent_array_first_run_gates,
    _reachable,
    _shared_tvars,
    _simple_identifier,
)
from .scripts import RsonProject


def _lint_persistent_array_migrations(project: RsonProject) -> list[RuntimeIssue]:
    gates = _persistent_array_first_run_gates(project)
    if not gates:
        return []
    dialog_objects = _dialog_code_object_ids(project)
    path = str(project.path) if project.path else None
    used_in_turn: set[str] = set()
    for container in _iter_code_containers(project):
        if container.code_type != "turn" or container.object_id in dialog_objects:
            continue
        folded = _mask_non_code("\n".join(container.lines))
        for name in gates:
            if re.search(
                rf"(?:\b(?:{'|'.join(sorted(_RSCRIPT_ARRAY_CALLS))})\s*\(\s*{re.escape(name)}\b|\b{re.escape(name)}\s*\[)",
                folded,
                re.IGNORECASE,
            ):
                used_in_turn.add(name)
    grouped: dict[tuple[str, ...], list[str]] = {}
    for name in sorted(used_in_turn):
        grouped.setdefault(tuple(sorted(gates[name])), []).append(name)
    return [
        RuntimeIssue(
            "warning",
            "runtime-new-persistent-array-without-storage-migration",
            f"Persistent-массивы {', '.join(names)} используются обычным Turn-кодом, но все их newarray находятся под долговечным first-run gate ({', '.join(gate_names)}); старое сохранение может уже пройти этот gate и получить ArrayDim - not array. Добавьте отдельную миграционную границу до первого Array* или сравните старый и новый SCR",
            path,
            evidence=f"arrays={','.join(names)}; gates={','.join(gate_names)}",
        )
        for gate_names, names in sorted(grouped.items())
    ]


def _persistent_item_parameter_sinks(
    functions: dict[str, FunctionBlock],
    shared: set[str],
) -> dict[str, dict[int, set[str]]]:
    """Find helper parameters copied into shared TVars/arrays."""

    result: dict[str, dict[int, set[str]]] = {}
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    indexed_assignment = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[[^]]+\]\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    for name, block in functions.items():
        parameters = _function_parameters(block)
        if not parameters:
            continue
        sinks: dict[int, set[str]] = {}
        for line in block.lines[1:]:
            masked = _mask_non_code(line)
            for match in assignment.finditer(masked):
                target = match.group(1).casefold()
                source = _simple_identifier(match.group(2))
                if target not in shared or source not in parameters:
                    continue
                sinks.setdefault(parameters.index(source), set()).add(target)
            for match in indexed_assignment.finditer(masked):
                target = match.group(1).casefold()
                source = _simple_identifier(match.group(2))
                if target in shared and source in parameters:
                    sinks.setdefault(parameters.index(source), set()).add(target)
            for _position, arguments in _call_arguments(masked, "ArrayAdd"):
                if len(arguments) < 2:
                    continue
                target = _simple_identifier(arguments[0])
                source = _simple_identifier(arguments[1])
                if target in shared and source in parameters:
                    sinks.setdefault(parameters.index(source), set()).add(target)
        if sinks:
            result[name] = sinks
    changed = True
    while changed:
        changed = False
        for name, block in functions.items():
            parameters = _function_parameters(block)
            if not parameters:
                continue
            for callee_name, callee_sinks in tuple(result.items()):
                for line in block.lines[1:]:
                    for _position, arguments in _call_arguments(
                        _mask_non_code(line), functions[callee_name].name
                    ):
                        for callee_index, targets in callee_sinks.items():
                            if callee_index >= len(arguments):
                                continue
                            actual = _simple_identifier(arguments[callee_index])
                            if actual not in parameters:
                                continue
                            caller_index = parameters.index(actual)
                            current = result.setdefault(name, {}).setdefault(caller_index, set())
                            before = len(current)
                            current.update(targets)
                            changed |= len(current) != before
    return result


def _outermost_call_name(expression: str) -> str | None:
    """Name of the call the expression evaluates to, if it is a call at all.

    Only the outer call decides what the value *is*: ``ItemCost(IdToItem(...))``
    evaluates to a number, so the nested ``IdToItem`` says nothing about what the
    assignment stores.
    """
    text = _mask_non_code(expression).casefold()
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            if depth == 0:
                start = index
                while start > 0 and (text[start - 1].isalnum() or text[start - 1] in "_."):
                    start -= 1
                return text[start:index] or None
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
    return None


def _raw_item_expression(
    expression: str,
    tainted: set[str],
    item_functions: set[str] = frozenset(),
) -> bool:
    folded = _mask_non_code(expression).casefold()
    outer = _outermost_call_name(expression)
    if outer == "id":
        return False
    if outer in {"createquestitem", "idtoitem"} or outer in item_functions:
        return True
    return any(re.search(rf"\b{re.escape(value)}\b", folded) for value in tainted)


def _lint_persistent_item_handles(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject transient Item references persisted beyond their current turn.

    RScript exposes Item values as engine objects.  Persisting the raw dword in
    a TVar/array keeps an address that can become invalid on a later turn.  A
    stable project must persist ``Id(item)`` and resolve it with ``IdToItem``.
    """

    shared = _shared_tvars(project)
    if not shared:
        return []
    helper_sinks = _persistent_item_parameter_sinks(functions, shared)
    item_functions = _item_returning_functions(functions)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    reported: set[tuple[str, int]] = set()
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    indexed_assignment = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[[^]]+\]\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )

    def report(block: FunctionBlock, line_offset: int, target: str, evidence: str) -> None:
        key = (block.name.casefold(), line_offset, target)
        if key in reported:
            return
        reported.add(key)
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-persistent-raw-item-handle",
                f"Сырая ссылка Item сохраняется в {target} между ходами; сохраните Id(item), затем восстанавливайте Item через IdToItem",
                path,
                f"{block.location} line {block.start_line + line_offset}",
                evidence.strip(),
            )
        )

    for block in functions.values():
        tainted: set[str] = set()
        for line_offset, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)
            matches = list(assignment.finditer(masked))
            for match in matches:
                target = match.group(1).casefold()
                expression = match.group(2).strip()
                raw = _raw_item_expression(expression, tainted, item_functions)
                if target in shared and raw:
                    report(block, line_offset, target, line)
                if raw:
                    tainted.add(target)
                else:
                    tainted.discard(target)

            for match in indexed_assignment.finditer(masked):
                target = match.group(1).casefold()
                if target in shared and _raw_item_expression(match.group(2), tainted, item_functions):
                    report(block, line_offset, target, line)

            for _position, arguments in _call_arguments(masked, "LinkItemToScript"):
                if arguments and (linked := _simple_identifier(arguments[0])):
                    tainted.discard(linked)

            for _position, arguments in _call_arguments(masked, "ArrayAdd"):
                if len(arguments) < 2:
                    continue
                target = _simple_identifier(arguments[0])
                if target in shared and _raw_item_expression(arguments[1], tainted):
                    report(block, line_offset, target, line)

            for helper_name, sinks in helper_sinks.items():
                for _position, arguments in _call_arguments(masked, functions[helper_name].name):
                    for parameter_index, targets in sinks.items():
                        if parameter_index >= len(arguments) or not _raw_item_expression(
                            arguments[parameter_index], tainted, item_functions
                        ):
                            continue
                        for target in targets:
                            report(block, line_offset, target, line)
    return issues
_WORLD_OBJECT_DIRECT_RESOLVERS = {
    "idtoplanet": "planet",
    "idtoship": "ship",
}
_WORLD_OBJECT_RESOLVER_GUIDANCE = {
    "planet": "IdToPlanet",
    "star": "локальную ограниченную функцию через GalaxyStars()/GalaxyStar(i)",
    "ship": "IdToShip",
}
_WORLD_OBJECT_RETURN_TYPES: dict[str, tuple[str, int]] = {
    "getshipplanet": ("planet", 1),
    "starplanets": ("planet", 2),
    "planetpirateclan": ("planet", 0),
    "idtoplanet": ("planet", 1),
    "shipstar": ("star", 1),
    "planettostar": ("star", 1),
    "constar": ("star", 2),
    "galaxystar": ("star", 1),
    "starnearbystars": ("star", 2),
    "starships": ("ship", 2),
    "groupship": ("ship", 2),
    "idtoship": ("ship", 1),
    "player": ("ship", 0),
}


def _proven_star_id_resolver(block: FunctionBlock) -> bool:
    """Prove a bounded local replacement for the unavailable IdToStar call."""

    parameters = _function_parameters(block)
    if len(parameters) != 1:
        return False
    identifier = re.escape(parameters[0])
    body = _mask_non_code(block.body_text)
    loop_pattern = re.compile(
        r"\bfor\s*\(\s*(?:int\s+)?(?P<cursor>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*0\s*;"
        r"\s*(?P=cursor)\s*<\s*GalaxyStars\s*\(\s*\)\s*;\s*"
        r"(?:(?P=cursor)\s*=\s*(?P=cursor)\s*\+\s*1|(?P=cursor)\s*\+\+|\+\+\s*(?P=cursor))\s*\)",
        re.IGNORECASE,
    )
    loop = loop_pattern.search(body)
    if not loop:
        return False
    open_brace = body.find("{", loop.end())
    if open_brace < 0:
        return False
    depth = 0
    close_brace = -1
    for position in range(open_brace, len(body)):
        if body[position] == "{":
            depth += 1
        elif body[position] == "}":
            depth -= 1
            if depth == 0:
                close_brace = position
                break
    if close_brace < 0:
        return False
    loop_body = body[open_brace + 1:close_brace]
    cursor = re.escape(loop.group("cursor"))
    candidate_pattern = re.compile(
        rf"\b(?:dword\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*GalaxyStar\s*\(\s*{cursor}\s*\)",
        re.IGNORECASE,
    )
    candidate_match = candidate_pattern.search(loop_body)
    if not candidate_match:
        return False
    candidate = re.escape(candidate_match.group(1))
    comparison = re.search(
        rf"(?:Id\s*\(\s*{candidate}\s*\)\s*==\s*{identifier}\b|"
        rf"\b{identifier}\s*==\s*Id\s*\(\s*{candidate}\s*\))",
        loop_body[candidate_match.end():],
        re.IGNORECASE,
    )
    result_match = re.search(
        rf"\bresult\s*=(?!=)\s*{candidate}\s*;",
        loop_body[candidate_match.end():],
        re.IGNORECASE,
    )
    zero_match = re.search(r"\bresult\s*=(?!=)\s*0\s*;", body, re.IGNORECASE)
    return bool(
        comparison
        and result_match
        and comparison.start() <= result_match.start()
        and zero_match
        and zero_match.start() < loop.start()
    )


def _world_object_resolver_kinds(
    functions: dict[str, FunctionBlock],
) -> dict[str, str]:
    resolvers = dict(_WORLD_OBJECT_DIRECT_RESOLVERS)
    resolvers.update(
        {
            name: "star"
            for name, block in functions.items()
            if _proven_star_id_resolver(block)
        }
    )
    return resolvers


def _has_fresh_world_assignment(
    lines: list[str],
    line_index: int,
    variable: str,
    kind: str,
    depths: list[int],
    contexts: list[str | None],
) -> bool:
    """Prove a same-invocation scratch assignment before a typed object use."""

    assignment = re.compile(rf"\b{re.escape(variable)}\s*=(?!=)", re.IGNORECASE)
    for previous_index in range(line_index - 1, -1, -1):
        if contexts[previous_index] != contexts[line_index]:
            continue
        masked = _mask_non_code(lines[previous_index])
        match = assignment.search(masked)
        if not match:
            continue
        if depths[previous_index] > depths[line_index]:
            return False
        prefix = masked[:match.start()].strip().casefold()
        if prefix.startswith(("if", "while", "for", "switch")):
            return False
        rhs = masked[match.end():].lstrip()
        call_match = CALL_RE.match(rhs)
        if not call_match:
            return False
        call = call_match.group(1)
        return_type = _WORLD_OBJECT_RETURN_TYPES.get(call.casefold())
        if not return_type or return_type[0] != kind:
            return False
        parsed = _call_arguments(rhs, call)
        return bool(parsed and len(parsed[0][1]) >= return_type[1])
    return False


def _world_object_parameter_requirements(
    functions: dict[str, FunctionBlock],
) -> dict[str, dict[int, set[str]]]:
    """Infer Planet/Star/Ship parameter roles through local helper calls."""

    requirements: dict[str, dict[int, set[str]]] = {name: {} for name in functions}
    sites = {name: _function_call_sites(block) for name, block in functions.items()}
    changed = True
    while changed:
        changed = False
        for name, block in functions.items():
            parameters = _function_parameters(block)
            if not parameters:
                continue
            for _line, _depth, call, arguments in sites[name]:
                constraints: dict[int, set[str]] = {}
                for index, value in _WORLD_OBJECT_ARGUMENT_TYPES.get(call, {}).items():
                    constraints.setdefault(index, set()).add(value)
                for index, values in requirements.get(call, {}).items():
                    constraints.setdefault(index, set()).update(values)
                for argument_index, kinds in constraints.items():
                    if argument_index >= len(arguments):
                        continue
                    actual = _simple_identifier(arguments[argument_index])
                    if actual not in parameters:
                        continue
                    parameter_index = parameters.index(actual)
                    current = requirements[name].setdefault(parameter_index, set())
                    before = len(current)
                    current.update(kinds)
                    changed |= len(current) != before
    return requirements


def _top_level_code_lines(
    project: RsonProject,
) -> list[tuple[int | None, str, int, str]]:
    result: list[tuple[int | None, str, int, str]] = []
    for item in project.iter_objects():
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        for field in ("Code", "ActCode", "LinkCode"):
            value = item.get(field)
            if not isinstance(value, list):
                continue
            in_function = False
            opened = False
            depth = 0
            for line_number, raw_line in enumerate(value, start=1):
                line = str(raw_line)
                masked = _mask_non_code(line)
                if not in_function and FUNCTION_RE.match(masked):
                    in_function = True
                    opened = False
                    depth = 0
                if in_function:
                    if "{" in masked:
                        opened = True
                    depth += masked.count("{") - masked.count("}")
                    if opened and depth <= 0:
                        in_function = False
                    continue
                result.append((object_id, field, line_number, line))
    return result


def _world_object_uses(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    requirements: dict[str, dict[int, set[str]]],
) -> dict[tuple[str, str], tuple[str, str]]:
    shared = _shared_tvars(project)
    uses: dict[tuple[str, str], tuple[str, str]] = {}
    for item in project.iter_objects():
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        containers: list[tuple[str, list[str]]] = []
        for field, value in item.items():
            if field in {"Code", "ActCode", "LinkCode"} and isinstance(value, list):
                containers.append((field, [str(line) for line in value]))
            elif field.casefold().endswith("code") and isinstance(value, str):
                containers.append((field, value.splitlines()))
        for field, lines in containers:
            depths, contexts = _code_line_contexts(lines)
            for line_number, line in enumerate(lines, start=1):
                masked = _mask_non_code(line)
                for _position, call, arguments in _line_call_sites(masked):
                    constraints: dict[int, set[str]] = {}
                    for index, value in _WORLD_OBJECT_ARGUMENT_TYPES.get(call, {}).items():
                        constraints.setdefault(index, set()).add(value)
                    for index, values in requirements.get(call, {}).items():
                        constraints.setdefault(index, set()).update(values)
                    for argument_index, kinds in constraints.items():
                        if argument_index >= len(arguments):
                            continue
                        actual = _simple_identifier(arguments[argument_index])
                        if actual not in shared:
                            continue
                        for kind in kinds:
                            if _has_fresh_world_assignment(
                                lines,
                                line_number - 1,
                                actual,
                                kind,
                                depths,
                                contexts,
                            ):
                                continue
                            uses.setdefault(
                                (actual, kind),
                                (f"object #{object_id} {field}:{line_number}", line.strip()),
                            )
    return uses


def _lint_persistent_world_object_handles(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Require persistent world objects to be refreshed from stable IDs.

    Planet/Star/Ship references stored in TVars can survive in a save while the
    underlying engine object does not.  The safe migration pattern clears the
    old reference first, resolves a persistent ID through a proven resolver,
    and stores the ID whenever a new reference is selected.
    """

    shared = _shared_tvars(project)
    if not shared:
        return []
    requirements = _world_object_parameter_requirements(functions)
    uses = _world_object_uses(project, functions, requirements)
    if not uses:
        return []

    all_code = "\n".join(
        _mask_non_code(str(line))
        for item in project.iter_objects()
        for field, value in item.items()
        for line in (
            value
            if field in {"Code", "ActCode", "LinkCode"} and isinstance(value, list)
            else value.splitlines()
            if field.casefold().endswith("code") and isinstance(value, str)
            else []
        )
    )
    graph = _call_graph(functions)
    top_level_calls = {
        call.casefold()
        for _object_id, _field, _line_number, line in _top_level_code_lines(project)
        for call in _calls(line)
        if call.casefold() in functions
    }
    reachable_restorers = _reachable(top_level_calls, graph)
    restorations: dict[tuple[str, str], list[tuple[str, bool, bool, bool]]] = {}
    resolver_kinds = _world_object_resolver_kinds(functions)
    resolver_names = "|".join(
        re.escape(functions[name].name if name in functions else name)
        for name in sorted(resolver_kinds, key=len, reverse=True)
    )
    resolver_pattern = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*"
        rf"({resolver_names})\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)"
        r"\s*(?:,[^()]*)?\)",
        re.IGNORECASE,
    )
    for function_name, block in functions.items():
        depth = 0
        depths: list[int] = []
        for line in block.lines:
            depths.append(depth)
            depth += _brace_delta(line)
        for line_offset, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)
            for match in resolver_pattern.finditer(masked):
                target = match.group(1).casefold()
                resolver = match.group(2).casefold()
                identifier = match.group(3).casefold()
                if target not in shared:
                    continue
                kind = resolver_kinds.get(resolver, "")
                if not kind:
                    continue
                cleared = False
                for previous_offset, previous in enumerate(block.lines[1:line_offset], start=1):
                    if depths[previous_offset] != 1:
                        continue
                    if target in {
                        value.casefold()
                        for value in ASSIGN_ZERO_RE.findall(_mask_non_code(previous))
                    }:
                        cleared = True
                prefix = masked[:match.start()]
                if depths[line_offset] == 1 and target in {
                    value.casefold() for value in ASSIGN_ZERO_RE.findall(prefix)
                }:
                    cleared = True
                id_is_shared = identifier in shared
                id_is_stored = bool(
                    re.search(
                        rf"\b{re.escape(identifier)}\s*=(?!=)\s*Id\s*\(\s*{re.escape(target)}\s*\)",
                        all_code,
                        re.IGNORECASE,
                    )
                )
                restorations.setdefault((target, kind), []).append(
                    (identifier, cleared, id_is_shared and id_is_stored, function_name in reachable_restorers)
                )

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    labels = {"planet": "Planet", "star": "Star", "ship": "Ship"}
    for key, (location, evidence) in sorted(uses.items()):
        variable, kind = key
        candidates = restorations.get(key, [])
        valid = any(cleared and stored and reachable for _id, cleared, stored, reachable in candidates)
        if valid:
            continue
        if not candidates:
            reason = f"нет восстановления через {_WORLD_OBJECT_RESOLVER_GUIDANCE[kind]}"
        elif not any(cleared for _id, cleared, _stored, _reachable in candidates):
            reason = "старая ссылка не обнуляется до условного восстановления"
        elif not any(stored for _id, _cleared, stored, _reachable in candidates):
            reason = "ID не хранится в общем TVar через Id(object)"
        else:
            reason = "функция восстановления не вызывается из исполняемого кода объекта"
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-persistent-world-object-handle",
                f"Общий TVar {variable} используется как {labels[kind]}, но небезопасен для сохранений: {reason}; храните числовой ID, сначала обнуляйте старую ссылку и используйте доказанный восстановитель ({_WORLD_OBJECT_RESOLVER_GUIDANCE[kind]})",
                path,
                location,
                evidence,
            )
        )
    return issues


def _ship_effect_summaries(
    functions: dict[str, FunctionBlock],
) -> dict[str, dict[str, set[int]]]:
    summaries = {
        name: {"mutates": set(), "takes_off": set(), "ships_out": set()}
        for name in functions
    }
    sites = {name: _function_call_sites(block) for name, block in functions.items()}
    changed = True
    while changed:
        changed = False
        for name, block in functions.items():
            parameters = _function_parameters(block)
            if not parameters:
                continue
            for _line, _depth, call, arguments in sites[name]:
                direct_effect = _SHIP_EFFECT_CALLS.get(call)
                if direct_effect and arguments:
                    actual = _simple_identifier(arguments[0])
                    if actual in parameters:
                        index = parameters.index(actual)
                        if index not in summaries[name][direct_effect]:
                            summaries[name][direct_effect].add(index)
                            changed = True
                callee = summaries.get(call)
                if callee is None:
                    continue
                for effect, parameter_indexes in callee.items():
                    for parameter_index in parameter_indexes:
                        if parameter_index >= len(arguments):
                            continue
                        actual = _simple_identifier(arguments[parameter_index])
                        if actual not in parameters:
                            continue
                        index = parameters.index(actual)
                        if index not in summaries[name][effect]:
                            summaries[name][effect].add(index)
                            changed = True
    return summaries
