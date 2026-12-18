from __future__ import annotations

import re
from typing import Mapping

from .lint_core import (
    _RSCRIPT_ARRAY_CALLS,
    FUNCTION_RE,
    CodeContainer,
    FunctionBlock,
    RuntimeIssue,
    _array_allocation_sizes,
    _brace_block_end,
    _call_graph,
    _calls,
    _condition_sets_for_lines,
    _constant_int,
    _dialog_scoped_turn_objects,
    _extract_functions,
    _has_unbraced_control_prefix,
    _index_range,
    _iter_code_containers,
    _line_call_sites,
    _literal_string,
    _local_declaration_sites,
    _mask_non_code,
    _numeric_variable_bounds,
    _reachable,
    _rscript_array_names,
    _runtime_analysis_blocks,
    _shared_tvars,
    _simple_for_range,
    _simple_identifier,
    _statement_body_range,
)
from .scripts import RsonProject


def _newarray_initialized_names(project: RsonProject) -> set[str]:
    """Return variables that are initialized as arrays somewhere in the project."""

    result = _declared_newarray_names(project)
    assignment = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*newarray\s*\(",
        re.IGNORECASE,
    )
    for item in project.iter_objects():
        if str(item.get("Type", "")).casefold() != "tvar":
            continue
        name = str(item.get("Name", "")).strip()
        if name and re.search(r"\bnewarray\s*\(", str(item.get("Init", "")), re.IGNORECASE):
            result.add(name.casefold())
    for container in _iter_code_containers(project):
        for line in container.lines:
            result.update(
                match.group(1).casefold()
                for match in assignment.finditer(_mask_non_code(line))
            )
    return result


def _declared_newarray_names(project: RsonProject) -> set[str]:
    """Return TVars whose graph declaration always creates an array.

    Unlike :func:`_newarray_initialized_names`, this deliberately ignores
    assignments in executable code.  A ``newarray`` hidden in a migration or
    another branch does not prove that a clean-start path initialized the
    value before its first ``Array*`` call.
    """

    return {
        str(item.get("Name", "")).strip().casefold()
        for item in project.iter_objects()
        if str(item.get("Type", "")).casefold() == "tvar"
        and str(item.get("Name", "")).strip()
        and (
            str(item.get("Var.Type", "")).casefold() == "array"
            or re.search(r"\bnewarray\s*\(", str(item.get("Init", "")), re.IGNORECASE)
        )
    }
_NEWARRAY_ASSIGNMENT_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*newarray\s*\(",
    re.IGNORECASE,
)


def _lint_array_initialization_paths(project: RsonProject) -> list[RuntimeIssue]:
    """Find partial array initializers that rely on unrelated migrations.

    The old check accepted a persistent array when ``newarray`` appeared
    anywhere in the RSON.  That is unsound: an old-save migration may allocate
    a value while a clean-start initializer reaches ``ArrayClear`` first.  A
    block that allocates at least one persistent array is treated as an array
    initializer and every Array* use in it must be dominated by an allocation
    of the same value (or by a graph-level TVar initializer).
    """

    functions, _duplicates = _extract_functions(project)
    # Function boundaries are stable scopes for this proof.  A handler segment
    # can legitimately mix first-run branches with steady-state code executed
    # on later turns, so treating the whole segment as one initializer creates
    # false positives.
    blocks = functions
    shared = _shared_tvars(project)
    declared = _declared_newarray_names(project)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    reported: set[tuple[str, str]] = set()

    for block in blocks.values():
        allocation_matches: dict[int, list[re.Match[str]]] = {}
        call_sites_by_line: dict[int, list[tuple[int, str, list[str]]]] = {}
        for line_index, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)
            matches = list(_NEWARRAY_ASSIGNMENT_RE.finditer(masked))
            if matches:
                allocation_matches[line_index] = matches
            call_sites = [
                value for value in _line_call_sites(masked)
                if value[1] in _RSCRIPT_ARRAY_CALLS and value[2]
            ]
            if call_sites:
                call_sites_by_line[line_index] = call_sites
        conditions_by_line = _condition_sets_for_lines(
            block.lines,
            set(allocation_matches) | set(call_sites_by_line),
        )
        allocations: dict[str, list[tuple[int, int, frozenset[str]]]] = {}
        for line_index, matches in allocation_matches.items():
            conditions = conditions_by_line.get(line_index, frozenset())
            for match in matches:
                name = match.group(1).casefold()
                if name in shared:
                    allocations.setdefault(name, []).append(
                        (line_index, match.start(), conditions)
                    )
        if not allocations:
            continue

        for line_index, call_sites in call_sites_by_line.items():
            line = block.lines[line_index]
            use_conditions = conditions_by_line.get(line_index, frozenset())
            for position, call, arguments in call_sites:
                name = _simple_identifier(arguments[0])
                if name not in shared or name in declared:
                    continue
                dominates = any(
                    (assignment_line < line_index or (
                        assignment_line == line_index and assignment_position < position
                    ))
                    and assignment_conditions.issubset(use_conditions)
                    for assignment_line, assignment_position, assignment_conditions
                    in allocations.get(name, ())
                )
                if dominates:
                    continue
                key = (block.name, name)
                if key in reported:
                    continue
                reported.add(key)
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-persistent-array-use-before-newarray",
                        f"Функция/обработчик {block.name} инициализирует persistent-массивы, но {call}({name}) достижим без предшествующего newarray(...) того же массива. newarray в другой миграции или ветви не защищает чистый запуск; игра завершит Turn с 'ArrayClear - not array' или аналогичной ошибкой",
                        path,
                        f"{block.location} line {block.start_line + line_index}",
                        line.strip(),
                    )
                )
    return issues


def _paired_dynamic_array_mutations(
    project: RsonProject,
    left: str,
    right: str,
) -> bool:
    """Prove a conservative lock-step invariant for two dynamic arrays.

    The proof deliberately does not infer equality from naming or from a single
    ``ArrayDim`` comparison.  Both arrays must be dynamic service-slot arrays and
    every ArrayClear/ArrayAdd/ArrayDelete operation must occur in a container with
    the same operation multiplicity for both names.  This covers the common
    rebuild-both-arrays-then-DAdd pattern while retaining warnings for a pair that
    is only accidentally synchronized on one path.
    """

    sizes = _array_allocation_sizes(project)
    shared = _shared_tvars(project)
    array_names = _rscript_array_names(project)
    dynamic_names = {
        name
        for name in (left.casefold(), right.casefold())
        if name in shared
        and name in array_names
        and all(value <= 1 for value in sizes.get(name, {1}))
    }
    if len(dynamic_names) != 2:
        return False

    operations_seen = False
    for container in _iter_code_containers(project):
        counts = {
            left.casefold(): {"arrayclear": 0, "arrayadd": 0, "arraydelete": 0},
            right.casefold(): {"arrayclear": 0, "arrayadd": 0, "arraydelete": 0},
        }
        for line in container.lines:
            for _position, call, arguments in _line_call_sites(_mask_non_code(line)):
                if call not in counts[left.casefold()] or not arguments:
                    continue
                name = _simple_identifier(arguments[0])
                if name in counts:
                    counts[name][call] += 1
                    operations_seen = True
        if any(counts[name][operation] != 0 for name in counts for operation in counts[name]):
            if counts[left.casefold()] != counts[right.casefold()]:
                return False

    return operations_seen


def _loop_ranges_by_line(
    lines: tuple[str, ...],
    bounds: dict[str, tuple[int, int]],
    fixed_sizes: Mapping[str, int] | None = None,
) -> dict[int, dict[str, tuple[int, int]]]:
    result: dict[int, dict[str, tuple[int, int]]] = {}
    for index, line in enumerate(lines):
        loop = _simple_for_range(line, bounds)
        if loop is None and fixed_sizes:
            match = re.search(
                r"\bfor\s*\(\s*(?:int\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([+-]?\d+)\s*;\s*"
                r"\1\s*<\s*ArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)",
                _mask_non_code(line),
                re.IGNORECASE,
            )
            if match and match.group(3).casefold() in fixed_sizes:
                loop = (
                    match.group(1).casefold(),
                    int(match.group(2)),
                    fixed_sizes[match.group(3).casefold()] - 1,
                )
        body = _statement_body_range(lines, index) if loop else None
        if not loop or not body:
            continue
        iterator, low, high = loop
        for body_index in range(body[0], body[1] + 1):
            result.setdefault(body_index, {})[iterator] = (low, high)
    return result


def _typed_scalar_expression(expression: str) -> bool:
    raw = expression.strip()
    if _literal_string(raw) is not None:
        return True
    folded = _mask_non_code(expression).strip()
    if _constant_int(folded) is not None:
        return True
    if re.fullmatch(r"(?:true|false)", folded, re.IGNORECASE):
        return True
    if re.search(
        r"\b(?:Id|CurTurn|CT|Format|GalaxyMoney|RndObject)\s*\(",
        folded,
        re.IGNORECASE,
    ):
        return True
    return bool(
        re.search(r"\d", folded)
        and re.fullmatch(r"[+\-\d.\s()*/%]+", folded)
    )


def _lint_fixed_array_contracts(project: RsonProject) -> list[RuntimeIssue]:
    """Validate typed slots and statically provable bounds of newarray(N>1)."""

    sizes = {
        name: next(iter(values))
        for name, values in _array_allocation_sizes(project).items()
        if len(values) == 1 and next(iter(values)) > 1
    }
    if not sizes:
        return []
    path = str(project.path) if project.path else None
    bounds = _numeric_variable_bounds(project)
    functions, _duplicates = _extract_functions(project)
    blocks = _runtime_analysis_blocks(project, functions)
    shared = _shared_tvars(project)
    typed_by_allocation: dict[str, list[set[int]]] = {name: [] for name in sizes}
    read_slots: dict[str, set[int] | None] = {name: set() for name in sizes}
    issues: list[RuntimeIssue] = []
    reported_bounds: set[tuple[str, int, str]] = set()

    indexed = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*([^]]+)\s*\]")
    allocation = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*newarray\s*\(\s*([+-]?\d+)\s*\)",
        re.IGNORECASE,
    )
    assignment_tail = re.compile(r"^\s*=(?!=)\s*([^;]+)")
    runtime_persistent_fixed: set[str] = set()
    runtime_allocation_blocks: dict[str, set[str]] = {}
    for block in blocks.values():
        # Code.Type=Init is a shared function library in decompiled projects;
        # its functions run only when called and do not rebuild arrays on each
        # load.  Only direct Global initialization is known to be recreated.
        if block.code_type == "global":
            continue
        for line in block.lines:
            for match in allocation.finditer(_mask_non_code(line)):
                name = match.group(1).casefold()
                if name in shared and name in sizes and int(match.group(2)) == sizes[name]:
                    runtime_persistent_fixed.add(name)
                    runtime_allocation_blocks.setdefault(name, set()).add(
                        block.name.casefold()
                    )
    terminal_candidates: dict[
        str,
        list[tuple[FunctionBlock, int, str, bool]],
    ] = {}

    # Limit the persistence advisory to code that is actually reachable from
    # the game-clock Turn graph.  A fixed table used only by an Init helper,
    # dialog, or another self-contained operation has the ordinary and valid
    # newarray(N) contract 0..N-1 and must not be treated as the confirmed CSL
    # cross-turn lifecycle failure.
    dialog_scoped_turns = _dialog_scoped_turn_objects(project)
    turn_handlers = {
        name: block
        for name, block in blocks.items()
        if name.startswith("__handler_")
        and block.code_type == "turn"
        and block.object_id not in dialog_scoped_turns
    }
    graph = _call_graph(functions)
    turn_starts = {
        call.casefold()
        for block in turn_handlers.values()
        for call in _calls(block.body_text)
        if call.casefold() in functions
    }
    periodic_blocks = set(turn_handlers) | _reachable(turn_starts, graph)

    for block in blocks.values():
        loops = _loop_ranges_by_line(block.lines, bounds, sizes)
        active_allocations: dict[str, set[int]] = {}
        for line_index, line in enumerate(block.lines):
            masked = _mask_non_code(line)
            dim_loop = re.search(
                r"\bfor\s*\(\s*(?:int\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^;]+);\s*"
                r"\1\s*<=\s*ArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)",
                masked,
                re.IGNORECASE,
            )
            if dim_loop and dim_loop.group(3).casefold() in sizes:
                iterator = dim_loop.group(1).casefold()
                name = dim_loop.group(3).casefold()
                body_range = _statement_body_range(block.lines, line_index)
                body_text = ""
                if body_range:
                    body_text = _mask_non_code(
                        "\n".join(block.lines[body_range[0] : body_range[1] + 1])
                    )
                if re.search(
                    rf"\b{re.escape(name)}\s*\[\s*{re.escape(iterator)}\s*\]",
                    body_text,
                    re.IGNORECASE,
                ):
                    key = (block.name, line_index, name)
                    if key not in reported_bounds:
                        reported_bounds.add(key)
                        issues.append(
                            RuntimeIssue(
                                "error",
                                "runtime-fixed-array-index-contract",
                                f"Цикл допускает {iterator} == ArrayDim({name}) == {sizes[name]}, но последний индекс newarray({sizes[name]}) равен {sizes[name] - 1}. Используйте {iterator} < ArrayDim({name}) или явную верхнюю границу {sizes[name] - 1}",
                                path,
                                f"{block.location} line {block.start_line + line_index}",
                                line.strip(),
                            )
                        )
            for match in allocation.finditer(masked):
                name = match.group(1).casefold()
                if name in sizes and int(match.group(2)) == sizes[name]:
                    slots: set[int] = set()
                    typed_by_allocation[name].append(slots)
                    active_allocations[name] = slots

            for match in indexed.finditer(masked):
                name = match.group(1).casefold()
                if name not in sizes:
                    continue
                direct_dim = re.fullmatch(
                    rf"\s*ArrayDim\s*\(\s*{re.escape(name)}\s*\)\s*",
                    match.group(2),
                    re.IGNORECASE,
                )
                if direct_dim:
                    key = (block.name, line_index, name)
                    if key not in reported_bounds:
                        reported_bounds.add(key)
                        issues.append(
                            RuntimeIssue(
                                "error",
                                "runtime-fixed-array-index-contract",
                                f"{name}[ArrayDim({name})] всегда обращается к индексу {sizes[name]} за пределами newarray({sizes[name]}); последний допустимый индекс — {sizes[name] - 1}",
                                path,
                                f"{block.location} line {block.start_line + line_index}",
                                line.strip(),
                            )
                        )
                index_bounds = _index_range(match.group(2), loops.get(line_index, {}), bounds)
                # The masked line preserves offsets but removes string
                # literals entirely.  Inspect the original tail so a direct
                # string assignment proves that the slot is typed.
                tail = line[match.end():]
                assigned = assignment_tail.match(tail)
                if index_bounds is not None:
                    low, high = index_bounds
                    if (
                        name in runtime_persistent_fixed
                        and low <= sizes[name] - 1 <= high
                    ):
                        terminal_candidates.setdefault(name, []).append(
                            (block, line_index, line, assigned is not None)
                        )
                    if low < 0 or high >= sizes[name]:
                        key = (block.name, line_index, name)
                        if key not in reported_bounds:
                            reported_bounds.add(key)
                            issues.append(
                                RuntimeIssue(
                                    "error",
                                    "runtime-fixed-array-index-contract",
                                    f"Индекс {name}[{match.group(2).strip()}] имеет доказанный диапазон {low}..{high}, но newarray({sizes[name]}) допускает только 0..{sizes[name] - 1}",
                                    path,
                                    f"{block.location} line {block.start_line + line_index}",
                                    line.strip(),
                                )
                            )
                    valid = range(max(0, low), min(sizes[name] - 1, high) + 1)
                else:
                    valid = ()

                if assigned:
                    slots = active_allocations.get(name)
                    if slots is not None and index_bounds is not None and _typed_scalar_expression(assigned.group(1)):
                        slots.update(valid)
                    continue

                current = read_slots[name]
                if index_bounds is None:
                    read_slots[name] = None
                elif current is not None:
                    current.update(valid)

    for name, allocation_slots in sorted(typed_by_allocation.items()):
        required = read_slots[name]
        if not allocation_slots or required == set():
            continue
        for slots in allocation_slots:
            missing = (
                sorted(required - slots)
                if required is not None
                else sorted(set(range(sizes[name])) - slots)
            )
            if not missing:
                continue
            preview = ", ".join(str(value) for value in missing[:8])
            suffix = "…" if len(missing) > 8 else ""
            issues.append(
                RuntimeIssue(
                    "error",
                    "runtime-fixed-array-untyped-slot",
                    f"После newarray({sizes[name]}) массив {name} читается в типизированном выражении, но слоты {preview}{suffix} не доказаны как явно записанные скалярным значением. Ячейки fixed-массива начинаются как unknown, а не как числовой 0",
                    path,
                    evidence=f"array={name}; capacity={sizes[name]}; missing={','.join(map(str, missing))}",
                )
            )
            break

    # newarray(N) normally permits 0..N-1; using N-1 in one self-contained
    # initializer/consumer is valid and common.  The confirmed CSL failure was
    # narrower: a shared fixed table was allocated in one periodic Turn
    # function, retained across turns, and its terminal slot was read from
    # another function on the same Turn call graph.  Report that cross-scope
    # lifecycle as an advisory instead of globally outlawing the last valid
    # index.  Writes alone are not evidence of the failure.
    for name, candidates in sorted(terminal_candidates.items()):
        allocation_blocks = runtime_allocation_blocks.get(name, set())
        cross_scope = [
            candidate for candidate in candidates
            if candidate[0].name.casefold() not in allocation_blocks
            and candidate[0].name.casefold() in periodic_blocks
            and not candidate[3]
        ]
        if not cross_scope or not (allocation_blocks & periodic_blocks):
            continue
        block, line_index, line, _assigned = cross_scope[0]
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-persistent-fixed-array-terminal-slot",
                f"Persistent fixed-массив {name} создаётся в одной функции обработчика хода, а последний допустимый слот {sizes[name] - 1} newarray({sizes[name]}) читается из другой функции того же Turn-графа. Сам индекс корректен по обычному контракту 0..N-1; предупреждение относится только к подтверждённому межходовому риску хранения таблицы. Докажите пересоздание до каждого чтения либо используйте отдельные scalar TVar для малого фиксированного набора",
                path,
                f"{block.location} line {block.start_line + line_index}",
                line.strip(),
            )
        )
    return issues


def _lint_persistent_array_dimension_drift(project: RsonProject) -> list[RuntimeIssue]:
    """Warn about the confirmed fixed-array lifecycle hazard.

    ``newarray(1)`` is the normal dynamic RScript-array representation: ``ArrayClear``
    keeps the service slot and ``ArrayAdd``/``ArrayDim`` operate on the exact saved
    count.  The historical runtime failure concerned a fixed ``newarray(N)`` table,
    so the diagnostic must not classify every growing queue as a save-corruption risk.
    """

    sizes = _array_allocation_sizes(project)
    shared = _shared_tvars(project)
    fixed = {
        name for name, values in sizes.items()
        if name in shared and any(value > 1 for value in values)
    }
    if not fixed:
        return []
    calls: dict[str, set[str]] = {name: set() for name in fixed}
    loops: dict[str, tuple[CodeContainer, int, str]] = {}
    for container in _iter_code_containers(project):
        for line_number, line in enumerate(container.lines, start=1):
            masked = _mask_non_code(line)
            for _position, call, arguments in _line_call_sites(masked):
                if call not in {"arrayclear", "arrayadd"} or not arguments:
                    continue
                name = _simple_identifier(arguments[0])
                if name in calls:
                    calls[name].add(call)
            match = re.search(
                r"\bfor\s*\([^;]*;[^;]*ArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)",
                masked,
                re.IGNORECASE,
            )
            if match and match.group(1).casefold() in fixed:
                loops.setdefault(match.group(1).casefold(), (container, line_number, line))

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for name in sorted(fixed):
        if calls[name] != {"arrayadd", "arrayclear"} or name not in loops:
            continue
        container, line_number, line = loops[name]
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-persistent-array-live-dimension-drift",
                 f"Фиксированный persistent-массив {name}=newarray(N) проходит цикл ArrayClear + ArrayAdd и затем обходится по живому ArrayDim. Для fixed-таблицы сохраняйте явную границу и не смешивайте её с динамической очередью; динамический newarray(1) этим правилом не блокируется",
                path,
                f"{container.location}:{line_number}",
                line.strip(),
            )
        )
    return issues
_LOCAL_DECLARATION_RE = re.compile(
    r"\b(?:int|dword|str|float|double|bool|unknown)\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)\b",
    re.IGNORECASE,
)


def _lint_duplicate_local_declarations(project: RsonProject) -> list[RuntimeIssue]:
    """Reject repeated local names in one RScript runtime scope.

    RScript 4.10f does not give nested ``if`` branches independent local
    scopes.  Redeclaring a name in sibling branches can leave the compiler in a
    modal loop instead of producing a syntax error.
    """

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for container in _iter_code_containers(project):
        function_ranges: list[tuple[int, int, str]] = []
        index = 0
        while index < len(container.lines):
            match = FUNCTION_RE.match(_mask_non_code(container.lines[index]))
            if not match:
                index += 1
                continue
            end = _brace_block_end(container.lines, index)
            function_ranges.append((index, end, match.group(1)))
            index = max(index + 1, end + 1)

        scopes: list[tuple[str, list[tuple[int, str]]]] = []
        covered = {
            line_index
            for start, end, _name in function_ranges
            for line_index in range(start, end + 1)
        }
        top_level = [
            (line_index, container.lines[line_index])
            for line_index in range(len(container.lines))
            if line_index not in covered
        ]
        if top_level:
            scopes.append(("handler", top_level))
        scopes.extend(
            (
                f"function {name}",
                [
                    (line_index, container.lines[line_index])
                    for line_index in range(start, end + 1)
                ],
            )
            for start, end, name in function_ranges
        )

        for scope_name, lines in scopes:
            declarations: dict[str, tuple[int, str]] = {}
            for line_index, line in lines:
                masked = _mask_non_code(line)
                if FUNCTION_RE.match(masked):
                    continue
                for name, _position in _local_declaration_sites(masked):
                    previous = declarations.get(name)
                    if previous is None:
                        declarations[name] = (line_index, line.strip())
                        continue
                    first_line, _first_evidence = previous
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-duplicate-local-declaration",
                            f"Локальное имя {name} повторно объявлено в одном RScript scope ({scope_name}); "
                            f"первое объявление находится на строке {first_line + 1}. Даже разные if-ветви не создают отдельный scope и могут повесить RScript 4.10f",
                            path,
                            f"{container.location}:{line_index + 1}",
                            line.strip(),
                        )
                    )
    return issues


def _array_zero_was_removed(lines: tuple[str, ...], before: int, name: str) -> bool:
    """Prove a dominating, same-scope removal of the initial unknown slot.

    ArrayDelete shifts elements: after deleting slot 0, a populated array is
    zero-based. Do not borrow that fact from a sibling branch/helper or past
    ArrayClear/free/reallocation. Unknown calls receiving the array invalidate
    the proof because RScript arrays can be mutated by reference.
    """
    stack: list[int] = []
    scopes: list[tuple[int, ...]] = []
    for index, line in enumerate(lines):
        scopes.append(tuple(stack))
        for char in _mask_non_code(line):
            if char == "{":
                stack.append(index)
            elif char == "}" and stack:
                stack.pop()
    use_scope = scopes[before]
    candidate = None
    for index in range(before):
        masked = _mask_non_code(lines[index])
        if re.fullmatch(
            rf"\s*ArrayDelete\s*\(\s*{re.escape(name)}\s*,\s*0\s*\)\s*;\s*",
            masked, re.IGNORECASE,
        ) and use_scope[:len(scopes[index])] == scopes[index] and not _has_unbraced_control_prefix(lines, index):
            candidate = index
    if candidate is None:
        return False
    # Include the rest of enclosing loops: a reset after this iteration's read
    # would invalidate zero-based access on the following iteration.
    end = before
    for header in (*use_scope, before):
        if header > candidate and re.search(r"\b(?:for|while)\s*\(", _mask_non_code(lines[header])):
            end = max(end, _brace_block_end(lines, header))
    harmless = {"arrayadd", "arraydelete", "arraydim", "arrayrandomize", "arraysort", "arrayfind", "arrayfindinsorted"}
    for line in lines[candidate + 1:end + 1]:
        masked = _mask_non_code(line)
        if re.search(rf"\b{re.escape(name)}\s*=(?!=)", masked, re.IGNORECASE):
            return False
        for _position, call, arguments in _line_call_sites(masked):
            if call not in harmless and any(_simple_identifier(arg) == name for arg in arguments):
                return False
    return True


def _lint_rscript_arrays(project: RsonProject) -> list[RuntimeIssue]:
    """Check dynamic arrays while accounting for explicit removal of slot 0."""

    arrays = _rscript_array_names(project)
    initialized_arrays = _newarray_initialized_names(project)
    shared_tvars = _shared_tvars(project)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    reported: set[tuple[int | None, str, int, str]] = set()

    def report(
        container: CodeContainer,
        line_number: int,
        code: str,
        severity: str,
        message: str,
        evidence: str,
    ) -> None:
        key = (container.object_id, container.field, line_number, code)
        if key in reported:
            return
        reported.add(key)
        issues.append(
            RuntimeIssue(
                severity,
                code,
                message,
                path,
                f"{container.location}:{line_number}",
                evidence.strip(),
            )
        )

    direct_zero = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*0+\s*\]",
        re.IGNORECASE,
    )
    dim_compare = re.compile(
        r"\bArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*"
        r"(<=|>=|==|!=|<|>)\s*([01])\b",
        re.IGNORECASE,
    )
    reversed_dim_compare = re.compile(
        r"\b([01])\s*(<=|>=|==|!=|<|>)\s*"
        r"ArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)",
        re.IGNORECASE,
    )
    boolean_dim = re.compile(
        r"\bif\s*\(\s*!?\s*ArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*\)",
        re.IGNORECASE,
    )
    for_header = re.compile(r"\bfor\s*\((.*)\)", re.IGNORECASE)

    for container in _iter_code_containers(project):
        masked_lines = tuple(_mask_non_code(line) for line in container.lines)
        for index, (line, masked) in enumerate(zip(container.lines, masked_lines)):
            for _position, call, arguments in _line_call_sites(masked):
                if call not in _RSCRIPT_ARRAY_CALLS or not arguments:
                    continue
                name = _simple_identifier(arguments[0])
                if name not in shared_tvars or name in initialized_arrays:
                    continue
                report(
                    container,
                    index + 1,
                    "runtime-persistent-array-use-without-newarray",
                    "error",
                    f"Persistent TVar {name} передаётся в {call} без единого присваивания newarray(...); "
                    "движок завершит ход с 'not array'. Инициализируйте массив при первом запуске и на миграционной границе старого сохранения",
                    line,
                )

            for match in direct_zero.finditer(masked):
                if match.group(1).casefold() not in arrays or _array_zero_was_removed(
                    container.lines, index, match.group(1).casefold()
                ):
                    continue
                report(
                    container,
                    index + 1,
                    "runtime-rscript-array-service-index",
                    "error",
                    f"{match.group(1)}[0] обращается к служебному vtUnknown-элементу RScript; реальные записи массива начинаются с индекса 1",
                    line,
                )

            for match in dim_compare.finditer(masked):
                name, operator, constant = match.group(1).casefold(), match.group(2), match.group(3)
                unsafe = constant == "0" and operator in {">", "<=", "==", "!=", "<"}
                unsafe |= constant == "1" and operator == ">="
                if name in arrays and unsafe and not _array_zero_was_removed(container.lines, index, name):
                    report(
                        container,
                        index + 1,
                        "runtime-rscript-array-empty-dimension",
                        "error",
                        f"ArrayDim({match.group(1)}) сравнивается как у нулевого массива, но пустой newarray(1)/ArrayClear имеет размер 1; используйте > 1 для наличия записей и <= 1 для пустоты",
                        line,
                    )
            for match in reversed_dim_compare.finditer(masked):
                constant, operator, name = match.group(1), match.group(2), match.group(3).casefold()
                # Reverse the operator to the ArrayDim-left form.
                reverse = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}
                normalized = reverse[operator]
                unsafe = constant == "0" and normalized in {">", "<=", "==", "!=", "<"}
                unsafe |= constant == "1" and normalized == ">="
                if name in arrays and unsafe and not _array_zero_was_removed(container.lines, index, name):
                    report(
                        container,
                        index + 1,
                        "runtime-rscript-array-empty-dimension",
                        "error",
                        f"Проверка размера {match.group(3)} использует нулевую модель массива; у пустого RScript-массива ArrayDim равен 1",
                        line,
                    )
            for match in boolean_dim.finditer(masked):
                if match.group(1).casefold() in arrays and not _array_zero_was_removed(
                    container.lines, index, match.group(1).casefold()
                ):
                    report(
                        container,
                        index + 1,
                        "runtime-rscript-array-empty-dimension",
                        "error",
                        "ArrayDim используется как boolean, но пустой RScript-массив уже имеет истинный размер 1; сравните размер с 1 явно",
                        line,
                    )

            loop = for_header.search(masked)
            if not loop:
                continue
            clauses = loop.group(1).split(";")
            if len(clauses) != 3:
                continue
            iterator_match = re.search(
                r"(?:\bint\s+)?\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
                clauses[0],
                re.IGNORECASE,
            )
            if not iterator_match:
                continue
            iterator = iterator_match.group(1).casefold()
            initial = re.sub(r"\s+", "", iterator_match.group(2)).casefold()
            condition = re.sub(r"\s+", "", clauses[1]).casefold()
            end = _brace_block_end(container.lines, index)
            body = _mask_non_code("\n".join(container.lines[index : end + 1]))
            indexed = {
                match.group(1).casefold()
                for match in re.finditer(
                    rf"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*{re.escape(iterator)}\s*\]",
                    body,
                    re.IGNORECASE,
                )
            }
            indexed &= arrays
            service_indexed = {
                name for name in indexed
                if not _array_zero_was_removed(container.lines, index, name)
            }
            if service_indexed and (
                initial in {"0", "+0"}
                or re.search(rf"\b{re.escape(iterator)}>=0\b", condition)
                or re.search(rf"\b{re.escape(iterator)}>-1\b", condition)
            ):
                report(
                    container,
                    index + 1,
                    "runtime-rscript-array-service-index",
                    "error",
                    f"Цикл разыменовывает {', '.join(sorted(service_indexed))}[{iterator}] и допускает служебный индекс 0; начните прямой обход с 1, а обратный завершайте на >= 1",
                    line,
                )

            shared_indexed = indexed & shared_tvars
            if len(shared_indexed) < 2:
                continue
            prefix = _mask_non_code("\n".join(container.lines[: index + 1]))
            pairs = {
                frozenset((left.casefold(), right.casefold()))
                for left, right in re.findall(
                    r"ArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*(?:==|!=)\s*"
                    r"ArrayDim\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)",
                    prefix,
                    re.IGNORECASE,
                )
            }
            missing = [
                (left, right)
                for pos, left in enumerate(sorted(shared_indexed))
                for right in sorted(shared_indexed)[pos + 1 :]
                if frozenset((left, right)) not in pairs
            ]
            # A dynamic pair whose every mutation is performed together has a
            # stronger invariant than a literal ArrayDim comparison.  This is
            # intentionally limited to the service-slot representation
            # (newarray(1)/Var.Type=Array) and requires matching operation counts
            # in every code container, so a partially updated pair still warns.
            paired_dynamic = {
                frozenset((left, right))
                for pos, left in enumerate(sorted(shared_indexed))
                for right in sorted(shared_indexed)[pos + 1 :]
                if _paired_dynamic_array_mutations(project, left, right)
            }
            missing = [pair for pair in missing if frozenset(pair) not in paired_dynamic]
            if missing:
                left, right = missing[0]
                report(
                    container,
                    index + 1,
                    "runtime-rscript-paired-array-dimension",
                    "warning",
                    f"Один индекс читает persistent-массивы {left} и {right} без доказанного равенства ArrayDim; старое сохранение или частичное обновление может разъединить пары",
                    line,
                )
    return issues
