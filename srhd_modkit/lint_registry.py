from __future__ import annotations

import re
from typing import Mapping, Sequence

from .lint_core import (
    _MOBILE_SHIP_FACTORY_CALLS,
    _SHIP_MUTATION_ARGUMENTS,
    IDENTIFIER_RE,
    FunctionBlock,
    RuntimeIssue,
    _assignment_parts,
    _call_graph,
    _calls,
    _dialog_scoped_turn_objects,
    _function_parameters,
    _leading_if_condition,
    _line_call_sites,
    _line_depths,
    _mask_non_code,
    _range_has_unconditional_exit,
    _reachable,
    _runtime_analysis_blocks,
    _runtime_call_path,
    _simple_for_range,
    _simple_identifier,
    _statement_body_range,
)
from .scripts import RsonProject


def _ship_mutation_positions(call: str, arguments: Sequence[str]) -> tuple[int, ...]:
    """Return ship argument positions for proven state-changing APIs."""

    if call.startswith("order") and arguments:
        return (0,)
    return tuple(
        position
        for position in _SHIP_MUTATION_ARGUMENTS.get(call, ())
        if position < len(arguments)
    )


def _shared_runtime_registries(project: RsonProject) -> tuple[set[str], set[str]]:
    tvars: set[str] = set()
    groups: set[str] = set()
    for item in project.iter_objects():
        name = str(item.get("Name", "")).strip().casefold()
        kind = str(item.get("Type", "")).casefold()
        if not name:
            continue
        if kind == "tvar":
            tvars.add(name)
        elif kind == "tgroup":
            groups.add(name)
    return tvars, groups


def _registry_publisher_summaries(
    blocks: Mapping[str, FunctionBlock],
    tvars: set[str],
    groups: set[str],
) -> dict[str, dict[int, set[str]]]:
    """Map helper parameter positions to persistent registries they publish."""

    summaries: dict[str, dict[int, set[str]]] = {name: {} for name in blocks}
    changed = True
    while changed:
        changed = False
        for name, block in blocks.items():
            parameters = _function_parameters(block)
            if not parameters:
                continue
            found: dict[int, set[str]] = {
                index: set(values) for index, values in summaries[name].items()
            }
            for line in block.lines[1:]:
                masked = _mask_non_code(line)
                assignment = _assignment_parts(masked)
                if assignment is not None and assignment[0] in tvars:
                    target, expression = assignment
                    identifiers = {value.casefold() for value in IDENTIFIER_RE.findall(expression)}
                    for index, parameter in enumerate(parameters):
                        if parameter in identifiers:
                            found.setdefault(index, set()).add(target)
                for _position, call, arguments in _line_call_sites(masked):
                    if call == "arrayadd" and len(arguments) >= 2:
                        registry = _simple_identifier(arguments[0])
                        value = _simple_identifier(arguments[1])
                        if registry in tvars and value in parameters:
                            found.setdefault(parameters.index(value), set()).add(registry)
                    elif call == "shipjoin" and len(arguments) >= 2:
                        registry = _simple_identifier(arguments[0])
                        value = _simple_identifier(arguments[1])
                        if registry in groups and value in parameters:
                            found.setdefault(parameters.index(value), set()).add(registry)
                    if call not in summaries:
                        continue
                    for callee_index, registries in summaries[call].items():
                        if callee_index >= len(arguments):
                            continue
                        value = _simple_identifier(arguments[callee_index])
                        if value in parameters:
                            found.setdefault(parameters.index(value), set()).update(registries)
            if found != summaries[name]:
                summaries[name] = found
                changed = True
    return summaries


def _registry_reader_summaries(
    blocks: Mapping[str, FunctionBlock],
    registries: set[str],
) -> dict[str, set[str]]:
    """Infer helpers whose result returns a value from a shared registry."""

    summaries: dict[str, set[str]] = {name: set() for name in blocks}
    changed = True
    while changed:
        changed = False
        for name, block in blocks.items():
            found = set(summaries[name])
            for line in block.lines[1:]:
                assignment = _assignment_parts(_mask_non_code(line))
                if assignment is None or assignment[0] != "result":
                    continue
                expression = assignment[1]
                found.update(
                    value.casefold()
                    for value in IDENTIFIER_RE.findall(expression)
                    if value.casefold() in registries
                )
                for call in _calls(expression):
                    found.update(summaries.get(call.casefold(), ()))
            if found != summaries[name]:
                summaries[name] = found
                changed = True
    return summaries


def _ship_mutator_parameter_summaries(
    blocks: Mapping[str, FunctionBlock],
) -> dict[str, set[int]]:
    """Infer helper parameters that are passed to ship-mutating APIs."""

    summaries: dict[str, set[int]] = {name: set() for name in blocks}
    changed = True
    while changed:
        changed = False
        for name, block in blocks.items():
            parameters = _function_parameters(block)
            if not parameters:
                continue
            found = set(summaries[name])
            for line in block.lines[1:]:
                for _position, call, arguments in _line_call_sites(_mask_non_code(line)):
                    positions = _ship_mutation_positions(call, arguments)
                    positions += tuple(summaries.get(call, ()))
                    for position in positions:
                        if position >= len(arguments):
                            continue
                        value = _simple_identifier(arguments[position])
                        if value in parameters:
                            found.add(parameters.index(value))
            if found != summaries[name]:
                summaries[name] = found
                changed = True
    return summaries


def _expression_registries(
    expression: str,
    registries: set[str],
    reader_summaries: Mapping[str, set[str]],
) -> set[str]:
    found = {
        value.casefold()
        for value in IDENTIFIER_RE.findall(expression)
        if value.casefold() in registries
    }
    for call in _calls(expression):
        found.update(reader_summaries.get(call.casefold(), ()))
    return found


def _registry_mutation_sites(
    block: FunctionBlock,
    registries: set[str],
    reader_summaries: Mapping[str, set[str]],
    mutator_summaries: Mapping[str, set[int]],
) -> list[tuple[int, str, str]]:
    """Find mutations of ships restored from a persistent registry."""

    resolved: dict[str, set[str]] = {}
    sites: list[tuple[int, str, str]] = []
    for line_index, line in enumerate(block.lines[1:], start=1):
        masked = _mask_non_code(line)
        assignment = _assignment_parts(masked)
        if assignment is not None:
            target, expression = assignment
            sources: set[str] = set()
            for _position, call, arguments in _line_call_sites(expression):
                if call == "idtoship" and arguments:
                    sources.update(
                        _expression_registries(arguments[0], registries, reader_summaries)
                    )
                elif call == "groupship" and arguments:
                    registry = _simple_identifier(arguments[0])
                    if registry in registries:
                        sources.add(registry)
            alias = _simple_identifier(expression)
            if alias in resolved:
                sources.update(resolved[alias])
            if sources:
                resolved[target] = sources
            elif target in resolved:
                resolved.pop(target)

        for _position, call, arguments in _line_call_sites(masked):
            positions = _ship_mutation_positions(call, arguments)
            positions += tuple(mutator_summaries.get(call, ()))
            for position in positions:
                if position >= len(arguments):
                    continue
                value = _simple_identifier(arguments[position])
                for registry in sorted(resolved.get(value or "", ())):
                    sites.append((line_index, registry, line.strip()))
    return sites


def _loop_ranges(block: FunctionBlock) -> tuple[tuple[int, int], ...]:
    ranges: list[tuple[int, int]] = []
    for line_index, line in enumerate(block.lines[1:], start=1):
        if not re.search(r"\b(?:for|while)\s*\(", _mask_non_code(line), re.IGNORECASE):
            continue
        body = _statement_body_range(block.lines, line_index)
        if body is None:
            continue
        literal_range = _simple_for_range(line, {})
        if literal_range is not None and literal_range[2] <= literal_range[1]:
            continue
        ranges.append((line_index, body[1]))
    return tuple(ranges)


def _batch_publications(
    block: FunctionBlock,
    publisher_summaries: Mapping[str, Mapping[int, set[str]]],
    tvars: set[str],
    groups: set[str],
) -> list[tuple[int, int, str, str, str]]:
    """Return constructor/publication pairs inside potentially repeated loops."""

    publications: list[tuple[int, int, str, str, str]] = []
    registries = tvars | groups
    for loop_start, loop_end in _loop_ranges(block):
        fresh_handles: set[str] = set()
        fresh_ids: set[str] = set()
        constructor_line: int | None = None
        constructor_call = ""
        for line_index in range(loop_start, loop_end + 1):
            line = block.lines[line_index]
            masked = _mask_non_code(line)
            assignment = _assignment_parts(masked)
            if assignment is not None:
                target, expression = assignment
                calls = {call.casefold() for call in _calls(expression)}
                factories = calls & _MOBILE_SHIP_FACTORY_CALLS
                if factories:
                    fresh_handles.add(target)
                    constructor_line = constructor_line or line_index
                    constructor_call = constructor_call or sorted(factories)[0]
                elif re.search(
                    rf"\bId\s*\(\s*(?:{'|'.join(re.escape(value) for value in sorted(fresh_handles))})\s*\)",
                    expression,
                    re.IGNORECASE,
                ) if fresh_handles else False:
                    fresh_ids.add(target)
                else:
                    alias = _simple_identifier(expression)
                    if alias in fresh_handles:
                        fresh_handles.add(target)
                    elif alias in fresh_ids:
                        fresh_ids.add(target)

                if target in tvars:
                    identifiers = {
                        value.casefold() for value in IDENTIFIER_RE.findall(expression)
                    }
                    if identifiers & (fresh_handles | fresh_ids) and constructor_line is not None:
                        publications.append(
                            (constructor_line, line_index, constructor_call, target, line.strip())
                        )

            for _position, call, arguments in _line_call_sites(masked):
                published: set[str] = set()
                if call == "arrayadd" and len(arguments) >= 2:
                    registry = _simple_identifier(arguments[0])
                    value = _simple_identifier(arguments[1])
                    if registry in tvars and value in fresh_handles | fresh_ids:
                        published.add(registry)
                elif call == "shipjoin" and len(arguments) >= 2:
                    registry = _simple_identifier(arguments[0])
                    value = _simple_identifier(arguments[1])
                    if registry in groups and value in fresh_handles:
                        published.add(registry)
                for parameter, targets in publisher_summaries.get(call, {}).items():
                    if parameter >= len(arguments):
                        continue
                    value = _simple_identifier(arguments[parameter])
                    if value in fresh_handles | fresh_ids:
                        published.update(targets & registries)
                if constructor_line is None:
                    continue
                for registry in sorted(published):
                    publications.append(
                        (constructor_line, line_index, constructor_call, registry, line.strip())
                    )
    return publications


def _early_exit_guard_variables(
    block: FunctionBlock,
    before_line: int,
    tvars: set[str],
) -> set[str]:
    depths = _line_depths(block.lines)
    guarded: set[str] = set()
    for line_index in range(1, min(before_line, len(block.lines))):
        if depths[line_index] > 1:
            continue
        parsed = _leading_if_condition(block.lines[line_index])
        if parsed is None:
            continue
        body = _statement_body_range(block.lines, line_index)
        same_line_exit = bool(
            re.search(
                r"\b(?:exit|return)\s*;",
                _mask_non_code(block.lines[line_index])[parsed[1] + 1 :],
                re.IGNORECASE,
            )
        )
        if not same_line_exit and (
            body is None or not _range_has_unconditional_exit(block.lines, body[0], body[1])
        ):
            continue
        guarded.update(
            value.casefold()
            for value in IDENTIFIER_RE.findall(parsed[0])
            if value.casefold() in tvars
        )
    return guarded


def _has_batch_reentry_barrier(
    block: FunctionBlock,
    constructor_line: int,
    traversal_line: int,
    tvars: set[str],
) -> bool:
    assigned_before_spawn = {
        assignment[0]
        for line in block.lines[1:constructor_line]
        if (assignment := _assignment_parts(_mask_non_code(line))) is not None
        and assignment[0] in tvars
    }
    if not assigned_before_spawn:
        return False
    guarded = _early_exit_guard_variables(block, traversal_line + 1, tvars)
    return bool(assigned_before_spawn & guarded)


def _lint_batch_ship_spawn_reentry(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Warn about a partially published ship batch visible to nested Turn code."""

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
    reachable = _reachable(background_roots, graph)
    tvars, groups = _shared_runtime_registries(project)
    registries = tvars | groups
    if not background_roots or not registries:
        return []
    registry_labels = {
        str(item.get("Name", "")).strip().casefold(): str(item.get("Name", "")).strip()
        for item in project.iter_objects()
        if str(item.get("Name", "")).strip().casefold() in registries
    }

    publishers = _registry_publisher_summaries(blocks, tvars, groups)
    readers = _registry_reader_summaries(blocks, registries)
    mutators = _ship_mutator_parameter_summaries(blocks)
    direct_traversals = {
        name: _registry_mutation_sites(block, registries, readers, mutators)
        for name, block in blocks.items()
    }

    traversal_summaries: dict[str, set[str]] = {
        name: {registry for _line, registry, _evidence in sites}
        for name, sites in direct_traversals.items()
    }
    changed = True
    while changed:
        changed = False
        for name, callees in graph.items():
            found = set(traversal_summaries[name])
            for callee in callees:
                found.update(traversal_summaries.get(callee, ()))
            if found != traversal_summaries[name]:
                traversal_summaries[name] = found
                changed = True

    issues: list[RuntimeIssue] = []
    reported: set[tuple[str, int, str]] = set()
    for name in sorted(reachable):
        block = blocks[name]
        for constructor_line, publication_line, constructor, registry, publication in _batch_publications(
            block, publishers, tvars, groups
        ):
            traversal: tuple[int, str] | None = next(
                (
                    (line_index, evidence)
                    for line_index, candidate, evidence in direct_traversals[name]
                    if candidate == registry and line_index < constructor_line
                ),
                None,
            )
            if traversal is None:
                for line_index, line in enumerate(block.lines[1:constructor_line], start=1):
                    callees = {
                        call.casefold()
                        for call in _calls(line)
                        if call.casefold() in traversal_summaries
                        and registry in traversal_summaries[call.casefold()]
                    }
                    if callees:
                        traversal = (line_index, line.strip())
                        break
            if traversal is None or _has_batch_reentry_barrier(
                block, constructor_line, traversal[0], tvars
            ):
                continue
            key = (name, constructor_line)
            if key in reported:
                continue
            reported.add(key)
            call_path = _runtime_call_path(background_roots, graph, blocks, name)
            registry_label = registry_labels.get(registry, registry)
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-batch-ship-spawn-partial-registry-reentry",
                    f"Фоновый Turn-граф ({call_path}) создаёт несколько кораблей через "
                    f"{constructor} в цикле и публикует часть партии в общий реестр "
                    f"{registry_label} до завершения цикла. Ранее тот же обработчик обходит "
                    "этот реестр и изменяет восстановленные корабли, а ранний re-entry "
                    "barrier не доказан. Если конструктор повторно запустит Turn/AI, "
                    "вложенный вызов увидит частично созданную партию. Установите "
                    "persistent/scalar barrier до первого Buy* и проверяйте его до "
                    "обхода реестра либо публикуйте партию только после завершения "
                    "создания. Одиночная настройка свежего Buy* этим правилом не "
                    "запрещается",
                    path,
                    f"{block.location} line {block.start_line + constructor_line}",
                    f"traversal: {traversal[1]} | publication: {publication}",
                )
            )
    return issues
_SCRIPT_DATA_CROSS_TRANSITION_CALLS = {
    "orderjump",
    "orderlanding",
    "ordertakeoff",
    "transfership",
}


def _fresh_ship_returning_functions(
    blocks: Mapping[str, FunctionBlock],
) -> set[str]:
    """Infer helpers that return a ship created by a Buy* factory."""

    result: set[str] = set()
    changed = True
    while changed:
        changed = False
        for name, block in blocks.items():
            fresh: set[str] = set()
            returns_fresh = False
            for line in block.lines[1:]:
                assignment = _assignment_parts(_mask_non_code(line))
                if assignment is None:
                    continue
                target, expression = assignment
                calls = {call.casefold() for call in _calls(expression)}
                alias = _simple_identifier(expression)
                source = bool(calls & (_MOBILE_SHIP_FACTORY_CALLS | result))
                source |= alias in fresh
                if target == "result":
                    returns_fresh |= source
                elif source:
                    fresh.add(target)
                else:
                    fresh.discard(target)
            if returns_fresh and name not in result:
                result.add(name)
                changed = True
    return result


def _fresh_ship_parameter_taint(
    blocks: Mapping[str, FunctionBlock],
    reachable: set[str],
    returning: set[str],
) -> dict[str, set[int]]:
    """Propagate fresh Buy* handles through user-function parameters."""

    tainted_parameters: dict[str, set[int]] = {name: set() for name in blocks}
    changed = True
    while changed:
        changed = False
        for name in sorted(reachable):
            block = blocks[name]
            parameters = _function_parameters(block)
            fresh = {
                parameter
                for index, parameter in enumerate(parameters)
                if index in tainted_parameters[name]
            }
            for line in block.lines[1:]:
                masked = _mask_non_code(line)
                assignment = _assignment_parts(masked)
                if assignment is not None:
                    target, expression = assignment
                    calls = {call.casefold() for call in _calls(expression)}
                    alias = _simple_identifier(expression)
                    if calls & (_MOBILE_SHIP_FACTORY_CALLS | returning) or alias in fresh:
                        fresh.add(target)
                    else:
                        fresh.discard(target)
                for _position, call, arguments in _line_call_sites(masked):
                    if call not in blocks:
                        continue
                    callee_parameters = _function_parameters(blocks[call])
                    for argument_index, argument in enumerate(arguments):
                        actual = _simple_identifier(argument)
                        if actual not in fresh or argument_index >= len(callee_parameters):
                            continue
                        if argument_index not in tainted_parameters[call]:
                            tainted_parameters[call].add(argument_index)
                            changed = True
    return tainted_parameters


def _expression_has_fresh_ship_id(expression: str, fresh: set[str]) -> bool:
    return any(
        call == "id"
        and bool(arguments)
        and _simple_identifier(arguments[0]) in fresh
        for _position, call, arguments in _line_call_sites(expression)
    )


def _fresh_registry_publication_sites(
    blocks: Mapping[str, FunctionBlock],
    reachable: set[str],
    tvars: set[str],
    publisher_summaries: Mapping[str, Mapping[int, set[str]]],
    returning: set[str],
    parameter_taint: Mapping[str, set[int]],
) -> dict[str, tuple[str, int, str]]:
    """Return the first persistent registry publication of a fresh Buy* ship."""

    sites: dict[str, tuple[str, int, str]] = {}
    for name in sorted(reachable):
        block = blocks[name]
        parameters = _function_parameters(block)
        fresh = {
            parameter
            for index, parameter in enumerate(parameters)
            if index in parameter_taint[name]
        }
        fresh_ids: set[str] = set()
        for line_index, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)
            assignment = _assignment_parts(masked)
            if assignment is not None:
                target, expression = assignment
                calls = {call.casefold() for call in _calls(expression)}
                alias = _simple_identifier(expression)
                if calls & (_MOBILE_SHIP_FACTORY_CALLS | returning) or alias in fresh:
                    fresh.add(target)
                    fresh_ids.discard(target)
                elif _expression_has_fresh_ship_id(expression, fresh) or alias in fresh_ids:
                    fresh_ids.add(target)
                    fresh.discard(target)
                else:
                    fresh.discard(target)
                    fresh_ids.discard(target)
                if target in tvars:
                    identifiers = {
                        value.casefold() for value in IDENTIFIER_RE.findall(expression)
                    }
                    if identifiers & (fresh | fresh_ids):
                        sites.setdefault(target, (name, line_index, line.strip()))

            for _position, call, arguments in _line_call_sites(masked):
                published: set[str] = set()
                if call == "arrayadd" and len(arguments) >= 2:
                    registry = _simple_identifier(arguments[0])
                    value = _simple_identifier(arguments[1])
                    if registry in tvars and value in fresh | fresh_ids:
                        published.add(registry)
                for parameter, registries in publisher_summaries.get(call, {}).items():
                    if parameter >= len(arguments):
                        continue
                    argument = arguments[parameter]
                    value = _simple_identifier(argument)
                    if (
                        value in fresh | fresh_ids
                        or _expression_has_fresh_ship_id(argument, fresh)
                    ):
                        published.update(registries & tvars)
                for registry in sorted(published):
                    sites.setdefault(registry, (name, line_index, line.strip()))
    return sites


def _registry_ship_return_summaries(
    blocks: Mapping[str, FunctionBlock],
    registries: set[str],
    reader_summaries: Mapping[str, set[str]],
) -> dict[str, set[str]]:
    """Infer helpers that return IdToShip values from persistent registries."""

    summaries: dict[str, set[str]] = {name: set() for name in blocks}
    changed = True
    while changed:
        changed = False
        for name, block in blocks.items():
            resolved: dict[str, set[str]] = {}
            registry_ids: dict[str, set[str]] = {}
            found = set(summaries[name])
            for line in block.lines[1:]:
                assignment = _assignment_parts(_mask_non_code(line))
                if assignment is None:
                    continue
                target, expression = assignment
                sources: set[str] = set()
                id_sources = _expression_registries(
                    expression, registries, reader_summaries
                )
                id_alias = _simple_identifier(expression)
                if id_alias in registry_ids:
                    id_sources.update(registry_ids[id_alias])
                for _position, call, arguments in _line_call_sites(expression):
                    if call == "idtoship" and arguments:
                        argument_sources = _expression_registries(
                            arguments[0], registries, reader_summaries
                        )
                        argument_alias = _simple_identifier(arguments[0])
                        if argument_alias in registry_ids:
                            argument_sources.update(registry_ids[argument_alias])
                        sources.update(argument_sources)
                    sources.update(summaries.get(call, ()))
                alias = _simple_identifier(expression)
                if alias in resolved:
                    sources.update(resolved[alias])
                if target == "result":
                    found.update(sources)
                elif sources:
                    resolved[target] = sources
                else:
                    resolved.pop(target, None)
                if not sources and id_sources:
                    registry_ids[target] = id_sources
                else:
                    registry_ids.pop(target, None)
            if found != summaries[name]:
                summaries[name] = found
                changed = True
    return summaries


def _registry_ship_parameter_sources(
    blocks: Mapping[str, FunctionBlock],
    reachable: set[str],
    registries: set[str],
    reader_summaries: Mapping[str, set[str]],
    return_summaries: Mapping[str, set[str]],
) -> dict[str, dict[int, set[str]]]:
    """Propagate registry provenance of IdToShip handles into helpers."""

    parameter_sources: dict[str, dict[int, set[str]]] = {
        name: {} for name in blocks
    }
    changed = True
    while changed:
        changed = False
        for name in sorted(reachable):
            block = blocks[name]
            parameters = _function_parameters(block)
            resolved: dict[str, set[str]] = {
                parameter: set(parameter_sources[name].get(index, ()))
                for index, parameter in enumerate(parameters)
                if parameter_sources[name].get(index)
            }
            registry_ids: dict[str, set[str]] = {}
            for line in block.lines[1:]:
                masked = _mask_non_code(line)
                assignment = _assignment_parts(masked)
                if assignment is not None:
                    target, expression = assignment
                    sources: set[str] = set()
                    id_sources = _expression_registries(
                        expression, registries, reader_summaries
                    )
                    id_alias = _simple_identifier(expression)
                    if id_alias in registry_ids:
                        id_sources.update(registry_ids[id_alias])
                    for _position, call, arguments in _line_call_sites(expression):
                        if call == "idtoship" and arguments:
                            argument_sources = _expression_registries(
                                arguments[0], registries, reader_summaries
                            )
                            argument_alias = _simple_identifier(arguments[0])
                            if argument_alias in registry_ids:
                                argument_sources.update(registry_ids[argument_alias])
                            sources.update(argument_sources)
                        sources.update(return_summaries.get(call, ()))
                    alias = _simple_identifier(expression)
                    if alias in resolved:
                        sources.update(resolved[alias])
                    if sources:
                        resolved[target] = sources
                    else:
                        resolved.pop(target, None)
                    if not sources and id_sources:
                        registry_ids[target] = id_sources
                    else:
                        registry_ids.pop(target, None)
                for _position, call, arguments in _line_call_sites(masked):
                    if call not in blocks:
                        continue
                    callee_parameters = _function_parameters(blocks[call])
                    for argument_index, argument in enumerate(arguments):
                        value = _simple_identifier(argument)
                        sources = resolved.get(value or "", set())
                        if not sources or argument_index >= len(callee_parameters):
                            continue
                        current = parameter_sources[call].setdefault(argument_index, set())
                        before = len(current)
                        current.update(sources)
                        if len(current) != before:
                            changed = True
    return parameter_sources


def _registry_ship_lifecycle_sites(
    block: FunctionBlock,
    parameter_sources: Mapping[int, set[str]],
    registries: set[str],
    reader_summaries: Mapping[str, set[str]],
    return_summaries: Mapping[str, set[str]],
) -> tuple[
    list[tuple[int, str, str, str]],
    list[tuple[int, str, str]],
]:
    """Return transition and GetData sites for registry-restored ships."""

    parameters = _function_parameters(block)
    resolved: dict[str, set[str]] = {
        parameter: set(parameter_sources.get(index, ()))
        for index, parameter in enumerate(parameters)
        if parameter_sources.get(index)
    }
    registry_ids: dict[str, set[str]] = {}
    transitions: list[tuple[int, str, str, str]] = []
    data_reads: list[tuple[int, str, str]] = []
    for line_index, line in enumerate(block.lines[1:], start=1):
        masked = _mask_non_code(line)
        assignment = _assignment_parts(masked)
        if assignment is not None:
            target, expression = assignment
            sources: set[str] = set()
            id_sources = _expression_registries(
                expression, registries, reader_summaries
            )
            id_alias = _simple_identifier(expression)
            if id_alias in registry_ids:
                id_sources.update(registry_ids[id_alias])
            for _position, call, arguments in _line_call_sites(expression):
                if call == "idtoship" and arguments:
                    argument_sources = _expression_registries(
                        arguments[0], registries, reader_summaries
                    )
                    argument_alias = _simple_identifier(arguments[0])
                    if argument_alias in registry_ids:
                        argument_sources.update(registry_ids[argument_alias])
                    sources.update(argument_sources)
                sources.update(return_summaries.get(call, ()))
            alias = _simple_identifier(expression)
            if alias in resolved:
                sources.update(resolved[alias])
            if sources:
                resolved[target] = sources
            else:
                resolved.pop(target, None)
            if not sources and id_sources:
                registry_ids[target] = id_sources
            else:
                registry_ids.pop(target, None)

        for _position, call, arguments in _line_call_sites(masked):
            ship_position: int | None = None
            if call in _SCRIPT_DATA_CROSS_TRANSITION_CALLS and arguments:
                ship_position = 0
            elif call == "getdata" and len(arguments) >= 2:
                ship_position = 1
            if ship_position is None:
                continue
            ship = _simple_identifier(arguments[ship_position])
            for registry in sorted(resolved.get(ship or "", ())):
                if call == "getdata":
                    data_reads.append((line_index, registry, line.strip()))
                else:
                    transitions.append((line_index, registry, call, line.strip()))
    return transitions, data_reads


def _lint_fresh_ship_script_data_cross_transition(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Warn when object-owned script data crosses a fresh ship transition."""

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
    reachable = _reachable(background_roots, graph)
    tvars, groups = _shared_runtime_registries(project)
    if not background_roots or not tvars:
        return []

    publishers = _registry_publisher_summaries(blocks, tvars, groups)
    readers = _registry_reader_summaries(blocks, tvars)
    fresh_returning = _fresh_ship_returning_functions(blocks)
    fresh_parameters = _fresh_ship_parameter_taint(
        blocks, reachable, fresh_returning
    )
    publications = _fresh_registry_publication_sites(
        blocks,
        reachable,
        tvars,
        publishers,
        fresh_returning,
        fresh_parameters,
    )

    registry_returns = _registry_ship_return_summaries(blocks, tvars, readers)
    parameter_sources = _registry_ship_parameter_sources(
        blocks,
        reachable,
        tvars,
        readers,
        registry_returns,
    )
    transition_sites: dict[str, tuple[str, int, str, str]] = {}
    transfer_sites: dict[str, tuple[str, int, str, str]] = {}
    data_sites: list[tuple[str, int, str, str]] = []
    for name in sorted(reachable):
        transitions, reads = _registry_ship_lifecycle_sites(
            blocks[name],
            parameter_sources[name],
            tvars,
            readers,
            registry_returns,
        )
        for line_index, registry, call, evidence in transitions:
            transition_sites.setdefault(
                registry, (name, line_index, call, evidence)
            )
            if call == "transfership":
                transfer_sites.setdefault(
                    registry, (name, line_index, call, evidence)
                )
        for line_index, registry, evidence in reads:
            data_sites.append((name, line_index, registry, evidence))

    issues: list[RuntimeIssue] = []
    reads_by_registry: dict[str, list[tuple[str, int, str]]] = {}
    for name, line_index, registry, evidence in data_sites:
        reads_by_registry.setdefault(registry, []).append(
            (name, line_index, evidence)
        )
    eligible_registries = {
        registry
        for registry in reads_by_registry
        if registry in transition_sites
        and (registry in publications or registry in transfer_sites)
    }
    for registry in sorted(eligible_registries):
        registry_reads = reads_by_registry[registry]
        name, line_index, evidence = registry_reads[0]
        selected_transition = (
            transition_sites[registry]
            if registry in publications
            else transfer_sites[registry]
        )
        transition_name, transition_line, transition_call, transition = (
            selected_transition
        )
        block = blocks[name]
        call_path = _runtime_call_path(background_roots, graph, blocks, name)
        reader_names = sorted(
            {
                blocks[reader].name
                for reader, _line, _evidence in registry_reads
            }
        )
        if registry in publications:
            publication_name, publication_line, publication = publications[registry]
            origin_message = "ID свежего Buy*-корабля публикуется в тот же реестр"
            publication_evidence = (
                f"publication {blocks[publication_name].location} line "
                f"{blocks[publication_name].start_line + publication_line}: "
                f"{publication} | "
            )
        else:
            origin_message = (
                "корабль восстановлен из persistent-ID и проходит TransferShip"
            )
            publication_evidence = f"persistent registry: {registry} | "
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-fresh-ship-script-data-cross-transition",
                f"В фоновом Turn-графе ({call_path}) обнаружено "
                f"{len(registry_reads)} чтений GetData у кораблей, "
                f"восстановленных из persistent-реестра {registry}. Для этого "
                f"lifecycle доказана опасная граница: {origin_message}; затем "
                f"фиксируется движковый переход {transition_call}. Runtime-"
                "свидетельство показывает, что ShipIsTakeoff, ShipInHyperSpace "
                "и стабильное spatial-размещение не доказывают доступность "
                "внутреннего script-data после такой границы: GetData способен "
                "завершить NextDay с EAccessViolation. Храните сценарные поля во "
                "внешней persistent-таблице по слоту/числовому ID. Обычный GetData "
                "без полного lifecycle-графа этим правилом не запрещается",
                path,
                f"{block.location} line {block.start_line + line_index}",
                f"{publication_evidence}transition {blocks[transition_name].location} "
                f"line {blocks[transition_name].start_line + transition_line}: "
                f"{transition} | readers: {', '.join(reader_names)} | "
                f"first read: {evidence}",
            )
        )
    return issues
