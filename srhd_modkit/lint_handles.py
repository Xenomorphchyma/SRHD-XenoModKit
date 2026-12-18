from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

from .lint_core import (
    _OBJECT_API_ARGUMENTS,
    CALL_RE,
    FUNCTION_RE,
    FunctionBlock,
    RuntimeIssue,
    _brace_block_end,
    _call_arguments,
    _calls,
    _exiting_if_condition,
    _function_parameters,
    _has_unbraced_control_prefix,
    _iter_code_containers,
    _iter_parsed_calls,
    _line_call_sites,
    _line_depths,
    _literal_string,
    _local_function_names,
    _mask_non_code,
    _negative_null_condition,
    _positive_object_condition,
    _runtime_analysis_blocks,
    _simple_identifier,
    _split_call_arguments,
    _split_top_level_boolean,
    _statement_body_range,
    _strip_balanced_outer_parentheses,
    _variable_reassigned,
)
from .native_loader import (
    NativeScriptFunctionInfo,
)
from .rscript_api import RSCRIPT_RUNTIME_CALLS
from .scripts import RsonProject

# RScript evaluates boolean operands eagerly, but not every engine API rejects
# a zero handle.  These consumers are plausible object dereferences without a
# dedicated crash trace; keep them advisory until game evidence proves that
# API(0) is itself unsafe.  In particular Name(0), CoordX/Y and ItemSize are not
# listed because real mods intentionally use zero-tolerant forms.
_ADVISORY_OBJECT_API_ARGUMENTS: dict[str, tuple[int, ...]] = {
    "planetowner": (0,),
    "planetrace": (0,),
}


# Only producers whose nullable/raw return behaviour is confirmed by game
# runtime evidence belong here.  Keeping the table explicit avoids guessing
# from function-name prefixes while still letting the data-flow rule apply to
# every mod and every executable RSON field.
_NULLABLE_HANDLE_PRODUCERS: dict[str, str] = {
    "galaxystar": "star",
    "starruins": "ship",
}
_NULLABLE_HANDLE_CONSUMERS: dict[str, dict[int, frozenset[str]]] = {
    "dist": {
        0: frozenset({"star"}),
        1: frozenset({"star"}),
    },
    "id": {0: frozenset({"ship", "star"})},
    "relationtoranger": {
        0: frozenset({"ship"}),
        1: frozenset({"ship"}),
    },
    "shipowner": {0: frozenset({"ship"})},
    "shipstar": {0: frozenset({"ship"})},
    "shiptypen": {0: frozenset({"ship"})},
    "starbattle": {0: frozenset({"star"})},
    "starenemythreatlevel": {0: frozenset({"star"})},
    "starname": {0: frozenset({"star"})},
    "starnearbystars": {0: frozenset({"star"})},
    "starowner": {0: frozenset({"star"})},
    "starplanets": {0: frozenset({"star"})},
    "starruins": {0: frozenset({"star"})},
    "starships": {0: frozenset({"star"})},
}


@dataclass(frozen=True)
class _NullableHandleOrigin:
    kind: str
    producer: str
    line_offset: int
    type_selector: str | None = None
    proven_nonzero: bool = False
    bounded_until: int | None = None


def _boolean_statement(masked: str, position: int) -> tuple[int, int, str]:
    start = max(
        masked.rfind(";", 0, position),
        masked.rfind("{", 0, position),
        masked.rfind("}", 0, position),
    ) + 1
    end_candidates = [
        value
        for value in (
            masked.find(";", position),
            masked.find("{", position),
            masked.find("}", position),
        )
        if value >= 0
    ]
    end = min(end_candidates) if end_candidates else len(masked)
    return start, end, masked[start:end]


def _call_is_inside_leading_control_condition(statement: str, relative: int) -> bool | None:
    """Distinguish an if/while condition from its unbraced body statement."""

    match = re.match(
        r"\s*(?:(?:else\s+)?if|while|for)\s*\(",
        statement,
        re.IGNORECASE,
    )
    if not match:
        return None
    depth = 1
    close = -1
    for index in range(match.end(), len(statement)):
        if statement[index] == "(":
            depth += 1
        elif statement[index] == ")":
            depth -= 1
            if depth == 0:
                close = index
                break
    if close < 0:
        return None
    return match.end() <= relative < close


def _same_line_positive_control_guard(
    masked_line: str,
    call_position: int,
    variable: str,
) -> bool:
    """Recognize ``if(object) Api(object);`` without treating && as proof."""

    match = re.match(r"\s*if\s*\(", masked_line, re.IGNORECASE)
    if not match:
        return False
    depth = 1
    close = -1
    for index in range(match.end(), len(masked_line)):
        if masked_line[index] == "(":
            depth += 1
        elif masked_line[index] == ")":
            depth -= 1
            if depth == 0:
                close = index
                break
    if close < 0 or call_position <= close:
        return False
    return _positive_object_condition(masked_line[match.end() : close], variable)


def _same_expression_null_guard(expression: str, variable: str) -> bool:
    wanted = re.escape(variable)
    return bool(
        re.search(
            rf"(?:!\s*{wanted}\b|\b{wanted}\s*(?:==|<=)\s*0\b|\b0\s*(?:==|>=)\s*{wanted}\b)",
            expression,
            re.IGNORECASE,
        )
    )


def _same_expression_positive_guard(expression: str, variable: str) -> bool:
    wanted = re.escape(variable)
    return bool(
        re.search(
            rf"(?:^|[=(&|])\s*{wanted}\s*&&",
            expression,
            re.IGNORECASE,
        )
    )


def _predicate_call_for_variable(
    condition: str,
    variable: str,
    nonnull_predicates: dict[str, frozenset[int]],
) -> bool:
    value = _strip_balanced_outer_parentheses(condition)
    match = CALL_RE.match(value)
    if match is None or match.start() != 0:
        return False
    function = match.group(1).casefold()
    indexes = nonnull_predicates.get(function)
    if not indexes:
        return False
    open_paren = value.find("(", match.start())
    parsed = _split_call_arguments(value, open_paren)
    if parsed is None:
        return False
    arguments, end = parsed
    if value[end:].strip():
        return False
    return any(
        index < len(arguments) and _simple_identifier(arguments[index]) == variable.casefold()
        for index in indexes
    )


def _negative_predicate_call_for_variable(
    condition: str,
    variable: str,
    nonnull_predicates: dict[str, frozenset[int]],
) -> bool:
    value = _strip_balanced_outer_parentheses(condition)
    return value.startswith("!") and _predicate_call_for_variable(
        value[1:].strip(),
        variable,
        nonnull_predicates,
    )


def _condition_calls_are_null_safe_for_variable(
    condition: str,
    variable: str,
    nonnull_predicates: dict[str, frozenset[int]],
) -> bool:
    """Allow raw comparisons and proven predicates, reject other dereferences."""

    masked = _mask_non_code(condition)
    wanted = variable.casefold()
    for _position, call, arguments in _line_call_sites(masked):
        safe_indexes = nonnull_predicates.get(call, frozenset())
        for index, argument in enumerate(arguments):
            if _simple_identifier(argument) == wanted and index not in safe_indexes:
                return False
    return True


def _safe_compound_negative_nonnull_condition(
    condition: str,
    variable: str,
    nonnull_predicates: dict[str, frozenset[int]],
) -> bool:
    """Prove null rejection in an eager-safe disjunctive exit guard."""

    terms = _split_top_level_boolean(condition, "||")
    if len(terms) < 2:
        return False
    has_null_rejection = any(
        _negative_null_condition(term, variable)
        or _negative_predicate_call_for_variable(term, variable, nonnull_predicates)
        for term in terms
    )
    return has_null_rejection and _condition_calls_are_null_safe_for_variable(
        condition,
        variable,
        nonnull_predicates,
    )


def _positive_nonnull_condition(
    condition: str,
    variable: str,
    nonnull_predicates: dict[str, frozenset[int]],
) -> bool:
    return _positive_object_condition(condition, variable) or _predicate_call_for_variable(
        condition,
        variable,
        nonnull_predicates,
    )


def _negative_nonnull_condition(
    condition: str,
    variable: str,
    nonnull_predicates: dict[str, frozenset[int]],
) -> bool:
    value = _strip_balanced_outer_parentheses(condition)
    if _negative_null_condition(value, variable) or _safe_compound_negative_nonnull_condition(
        value,
        variable,
        nonnull_predicates,
    ):
        return True
    return _negative_predicate_call_for_variable(value, variable, nonnull_predicates)


def _nonnull_predicate_summaries(
    functions: dict[str, FunctionBlock],
) -> dict[str, frozenset[int]]:
    """Infer user predicates whose true result proves an argument is non-null."""

    summaries: dict[str, frozenset[int]] = {}
    changed = True
    while changed:
        changed = False
        for name, block in functions.items():
            parameters = _function_parameters(block)
            proven = set(summaries.get(name, ()))
            for parameter_index, parameter in enumerate(parameters):
                if parameter_index in proven:
                    continue
                zero_lines: list[int] = []
                nonzero_lines: list[int] = []
                for line_index, line in enumerate(block.lines[1:], start=1):
                    for match in re.finditer(
                        r"\bresult\s*=\s*([+-]?\d+)\s*;",
                        _mask_non_code(line),
                        re.IGNORECASE,
                    ):
                        if int(match.group(1)) == 0:
                            zero_lines.append(line_index)
                        else:
                            nonzero_lines.append(line_index)
                if not zero_lines or not nonzero_lines:
                    continue
                if _variable_reassigned(block.lines, parameter, 1, len(block.lines)):
                    continue
                for guard_line in range(1, len(block.lines)):
                    if re.match(
                        r"\s*if\b",
                        _mask_non_code(block.lines[guard_line]),
                        re.IGNORECASE,
                    ) is None:
                        continue
                    condition = _exiting_if_condition(
                        "\n".join(block.lines[guard_line : min(len(block.lines), guard_line + 8)])
                    )
                    if condition is None or not _negative_nonnull_condition(
                        condition,
                        parameter,
                        summaries,
                    ):
                        continue
                    unsafe_before_guard = any(
                        _simple_identifier(argument) == parameter
                        for prior_line in block.lines[1:guard_line]
                        for _position, _call, arguments in _line_call_sites(
                            _mask_non_code(prior_line)
                        )
                        for argument in arguments
                    )
                    if unsafe_before_guard:
                        continue
                    if any(line < guard_line for line in zero_lines) and all(
                        line > guard_line for line in nonzero_lines
                    ):
                        proven.add(parameter_index)
                        break
            frozen = frozenset(proven)
            if frozen != summaries.get(name, frozenset()):
                summaries[name] = frozen
                changed = True
    return summaries


def _has_explicit_object_guard(
    block: FunctionBlock,
    line_offset: int,
    variable: str,
    *,
    after_line: int = 0,
    nonnull_predicates: dict[str, frozenset[int]] | None = None,
) -> bool:
    """Prove a separate dominating null guard before an object dereference."""

    lines = block.lines
    depths = _line_depths(lines)
    first = max(1, after_line + 1)
    predicates = nonnull_predicates or {}

    # Early-exit form: ``if(!object) continue/exit/return;``.  The condition
    # must be only the null test; an &&/|| neighbour is deliberately not used
    # as proof because RScript does not guarantee lazy boolean evaluation.
    for index in range(first, line_offset):
        if re.match(r"\s*if\b", _mask_non_code(lines[index]), re.IGNORECASE) is None:
            continue
        window = "\n".join(lines[index : min(line_offset, index + 8)])
        condition = _exiting_if_condition(window)
        if condition is None or not _negative_nonnull_condition(
            condition,
            variable,
            predicates,
        ):
            continue
        if depths[index] > depths[line_offset] or _variable_reassigned(
            lines, variable, index + 1, line_offset + 1
        ):
            continue
        return True

    # Enclosing positive branch: ``if(object) { ... dereference ... }``.
    for index in range(first, line_offset):
        control = re.match(
            r"\s*if\s*\(([^()]*)\)\s*(.*)$",
            _mask_non_code(lines[index]),
            re.IGNORECASE,
        )
        if control is None or not _positive_nonnull_condition(
            control.group(1),
            variable,
            predicates,
        ):
            continue
        remainder = control.group(2).strip()
        if remainder.startswith("{"):
            if _brace_block_end(lines, index) < line_offset:
                continue
        elif remainder:
            # The one unbraced body statement is already on the guard line,
            # so it cannot dominate a later call.
            continue
        else:
            next_statement = next(
                (
                    candidate
                    for candidate in range(index + 1, line_offset + 1)
                    if _mask_non_code(lines[candidate]).strip()
                ),
                -1,
            )
            if next_statement < 0:
                continue
            if _mask_non_code(lines[next_statement]).lstrip().startswith("{"):
                if _brace_block_end(lines, next_statement) < line_offset:
                    continue
            elif next_statement != line_offset:
                continue
        if _variable_reassigned(lines, variable, index + 1, line_offset + 1):
            continue
        return True
    return False


def _lint_object_api_behind_boolean_guard(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    nonnull_predicates: dict[str, frozenset[int]],
) -> list[RuntimeIssue]:
    """Do not treat neighbouring &&/|| operands as lazy safety guards."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for block in _runtime_analysis_blocks(project, functions).values():
        text = "\n".join(block.lines[1:])
        masked = _mask_non_code(text)
        reported: set[tuple[int, str, str]] = set()
        consumers = (
            *(
                (call, indexes, "error", "runtime-object-api-behind-boolean-guard")
                for call, indexes in _OBJECT_API_ARGUMENTS.items()
            ),
            *(
                (
                    call,
                    indexes,
                    "warning",
                    "runtime-nullable-object-consumer-same-expression-guard",
                )
                for call, indexes in _ADVISORY_OBJECT_API_ARGUMENTS.items()
            ),
        )
        for call, indexes, severity, code in consumers:
            for position, arguments, _end in _iter_parsed_calls(text, call):
                statement_start, _statement_end, statement = _boolean_statement(masked, position)
                in_control_condition = _call_is_inside_leading_control_condition(
                    statement,
                    position - statement_start,
                )
                if in_control_condition is False:
                    continue
                if "&&" not in statement and "||" not in statement:
                    continue
                for index in indexes:
                    if index >= len(arguments):
                        continue
                    variable = _simple_identifier(arguments[index])
                    guarded = variable is not None and (
                        _same_expression_null_guard(statement, variable)
                        or _same_expression_positive_guard(
                            statement[: max(0, position - statement_start)],
                            variable,
                        )
                    )
                    if not guarded:
                        continue
                    line_number = text.count("\n", 0, position) + 1
                    if _has_explicit_object_guard(
                        block,
                        line_number,
                        variable,
                        nonnull_predicates=nonnull_predicates,
                    ) or _has_bounded_star_origin(block, line_number, variable):
                        continue
                    key = (line_number, call, variable)
                    if key in reported:
                        continue
                    reported.add(key)
                    issues.append(
                        RuntimeIssue(
                            severity,
                            code,
                            (
                                f"{call} получает объект {variable}, безопасность которого доказывается только соседним операндом &&/||. "
                                "RScript runtime не гарантирует короткое замыкание; вынесите проверку объекта в отдельный предшествующий if/exit, а вызов API — в следующую инструкцию"
                                if severity == "error"
                                else
                                f"{call} получает возможный nullable-объект {variable} за проверкой в том же &&/||. "
                                "RScript вычисляет соседние операнды eagerly, но падение этого API на 0 пока не подтверждено; отдельный guard устранит зависимость от неявного поведения движка"
                            ),
                            path,
                            f"{block.location} line {block.start_line + line_number}",
                            block.lines[line_number].strip(),
                        )
                    )
    return issues


def _nullable_handle_producer(expression: str) -> tuple[str, str | None] | None:
    """Return a confirmed nullable producer when it is the outer assignment call."""

    raw = expression.strip()
    masked = _mask_non_code(raw).strip()
    match = CALL_RE.match(masked)
    if not match:
        return None
    producer = match.group(1).casefold()
    if producer not in _NULLABLE_HANDLE_PRODUCERS:
        return None
    parsed = _call_arguments(raw, producer)
    if not parsed:
        return None
    arguments = parsed[0][1]
    selector = _literal_string(arguments[1]) if producer == "starruins" and len(arguments) > 1 else None
    return producer, selector


def _argument_contains_nullable_producer(argument: str, kinds: frozenset[str]) -> str | None:
    calls = {call.casefold() for call in _calls(argument)}
    return next(
        (
            producer
            for producer, kind in _NULLABLE_HANDLE_PRODUCERS.items()
            if producer in calls and kind in kinds
        ),
        None,
    )


def _bounded_galaxy_star_end(block: FunctionBlock, line_offset: int, expression: str) -> int | None:
    """Recognize an in-range lookup in a live, zero-based GalaxyStars loop.

    Stored IDs, snapshot counts and an inclusive upper bound are deliberately
    not accepted. The proof expires at the loop boundary.
    """
    lookup = re.fullmatch(r"\s*GalaxyStar\s*\(\s*([A-Za-z_]\w*)\s*\)\s*", expression, re.IGNORECASE)
    if not lookup:
        return None
    cursor = lookup.group(1).casefold()
    loop_re = re.compile(
        rf"\bfor\s*\(\s*(?:int\s+|dword\s+)?{cursor}\s*=\s*\d+\s*;\s*"
        rf"{cursor}\s*<\s*GalaxyStars\s*\(\s*\)\s*;\s*"
        rf"(?:{cursor}\s*=\s*{cursor}\s*\+\s*1|{cursor}\s*\+\+|\+\+\s*{cursor})\s*\)",
        re.IGNORECASE,
    )
    for header in range(1, line_offset):
        if not loop_re.search(_mask_non_code(block.lines[header])):
            continue
        body = _statement_body_range(block.lines, header)
        if body is None or not body[0] <= line_offset <= body[1]:
            continue
        prefix = _mask_non_code("\n".join(block.lines[header + 1:line_offset + 1]))
        if re.search(rf"\b{cursor}\s*(?:=(?!=)|\+=|-=|\+\+|--)|(?:\+\+|--)\s*\b{cursor}\b", prefix):
            continue
        # Passing the iterator to a user helper may mutate it by reference.
        if any(
            call not in RSCRIPT_RUNTIME_CALLS and any(_simple_identifier(arg) == cursor for arg in args)
            for _position, call, args in _line_call_sites(prefix)
        ):
            continue
        return body[1]
    return None


def _has_bounded_star_origin(block: FunctionBlock, before: int, variable: str) -> bool:
    assignment = re.compile(rf"\b{re.escape(variable)}\s*=(?!=)\s*([^;]+)", re.IGNORECASE)
    for index in range(before - 1, 0, -1):
        matches = list(assignment.finditer(_mask_non_code(block.lines[index])))
        if not matches:
            continue
        end = _bounded_galaxy_star_end(block, index, matches[-1].group(1))
        return _bounded_star_proof_live(block, index, before, variable, end)
    return False


def _bounded_star_proof_live(
    block: FunctionBlock, assigned: int, before: int, variable: str, end: int | None,
) -> bool:
    if end is None or before > end or _has_unbraced_control_prefix(block.lines, assigned):
        return False
    # A conditional assignment does not prove that a later use took that branch.
    if not re.fullmatch(
        rf"\s*(?:(?:dword|int)\s+)?{re.escape(variable)}\s*=(?!=)[^;]+;\s*",
        _mask_non_code(block.lines[assigned]), re.IGNORECASE,
    ):
        return False
    depth = 0
    for line in block.lines[assigned + 1:before + 1]:
        masked = _mask_non_code(line)
        for char in masked:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth < 0:
                    return False
        if any(
            call not in RSCRIPT_RUNTIME_CALLS
            and any(_simple_identifier(arg) == variable for arg in arguments)
            for _position, call, arguments in _line_call_sites(masked)
        ):
            return False
    return True


def _lint_nullable_handle_dereferences(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    nonnull_predicates: dict[str, frozenset[int]],
) -> list[RuntimeIssue]:
    """Require a separate null guard between a raw handle producer and consumer."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    reported: set[tuple[str, int, str, str]] = set()
    redundant_reported: set[tuple[str, int, str]] = set()

    for block in _runtime_analysis_blocks(project, functions).values():
        origins: dict[str, _NullableHandleOrigin] = {}
        unguarded_reported_origins: set[tuple[str, int, str]] = set()
        for line_offset, line in enumerate(block.lines[1:], start=1):
            masked = _mask_non_code(line)

            for position, call, arguments in _line_call_sites(masked):
                constraints = _NULLABLE_HANDLE_CONSUMERS.get(call, {})
                for argument_index, kinds in constraints.items():
                    if argument_index >= len(arguments):
                        continue
                    argument = arguments[argument_index]
                    variable = _simple_identifier(argument)
                    origin = origins.get(variable) if variable is not None else None
                    producer = None
                    guarded = False
                    if origin is not None and origin.kind in kinds:
                        producer = origin.producer
                        guarded = (
                            origin.proven_nonzero
                            or _bounded_star_proof_live(block, origin.line_offset, line_offset, variable, origin.bounded_until)
                            or _same_line_positive_control_guard(masked, position, variable)
                            or _has_explicit_object_guard(
                                block,
                                line_offset,
                                variable,
                                after_line=origin.line_offset,
                                nonnull_predicates=nonnull_predicates,
                            )
                        )
                    elif variable is None:
                        producer = _argument_contains_nullable_producer(argument, kinds)
                        if producer == "galaxystar":
                            guarded = _bounded_galaxy_star_end(block, line_offset, argument) is not None

                    origin_key = (
                        variable,
                        origin.line_offset,
                        origin.producer,
                    ) if variable is not None and origin is not None else None
                    if (
                        producer is not None
                        and not guarded
                        and (origin_key is None or origin_key not in unguarded_reported_origins)
                    ):
                        label = variable or f"результат {producer}"
                        key = (block.name.casefold(), line_offset, call, label)
                        if key not in reported:
                            reported.add(key)
                            issues.append(
                                RuntimeIssue(
                                    "error",
                                    "runtime-object-api-without-explicit-guard",
                                    f"{call} разыменовывает {label}, полученный через nullable/raw producer {producer}, без отдельного доминирующего null-guard. Сначала завершите if(!object) continue/exit/return, затем вызывайте объектный API",
                                    path,
                                    f"{block.location} line {block.start_line + line_offset}",
                                    line.strip(),
                                )
                            )
                            if origin_key is not None:
                                unguarded_reported_origins.add(origin_key)

                    selector = origin.type_selector if origin is not None else None
                    direct_starruins = "starruins" in {
                        value.casefold() for value in _calls(argument)
                    }
                    if call == "shiptypen" and (
                        (origin is not None and origin.producer == "starruins" and selector is not None)
                        or direct_starruins
                    ):
                        key = (block.name.casefold(), line_offset, variable or "<expression>")
                        if key not in redundant_reported:
                            redundant_reported.add(key)
                            detail = f" с селектором {selector!r}" if selector is not None else " с типовым селектором"
                            issues.append(
                                RuntimeIssue(
                                    "warning",
                                    "runtime-redundant-star-ruins-type-dereference",
                                    f"ShipTypeN повторно разыменовывает результат StarRuins{detail}; StarRuins уже выполняет типизированный поиск. После отдельного null-guard используйте найденный объект без лишнего ShipTypeN",
                                    path,
                                    f"{block.location} line {block.start_line + line_offset}",
                                    line.strip(),
                                )
                            )

            # Apply assignments only after calls on this line were checked so
            # a right-hand consumer still sees the previous value of a target.
            for match in assignment.finditer(masked):
                target = match.group(1).casefold()
                # ``masked`` preserves offsets but blanks string contents; use
                # the original slice so StarRuins' literal type selector is
                # retained for the redundant ShipTypeN diagnostic.
                expression = line[match.start(2) : match.end(2)].strip()
                producer = _nullable_handle_producer(expression)
                if producer is not None:
                    producer_name, selector = producer
                    origins[target] = _NullableHandleOrigin(
                        _NULLABLE_HANDLE_PRODUCERS[producer_name],
                        producer_name,
                        line_offset,
                        selector,
                        bounded_until=(
                            _bounded_galaxy_star_end(block, line_offset, expression)
                            if producer_name == "galaxystar" else None
                        ),
                    )
                    continue
                alias = _simple_identifier(expression)
                source = origins.get(alias) if alias is not None else None
                if source is not None:
                    origins[target] = _NullableHandleOrigin(
                        source.kind,
                        source.producer,
                        line_offset,
                        source.type_selector,
                        source.proven_nonzero
                        or _has_explicit_object_guard(
                            block,
                            line_offset,
                            alias,
                            after_line=source.line_offset,
                            nonnull_predicates=nonnull_predicates,
                        ),
                        source.bounded_until if _bounded_star_proof_live(
                            block, source.line_offset, line_offset, alias, source.bounded_until,
                        ) else None,
                    )
                else:
                    origins.pop(target, None)
    return issues


def _line_comment_start(line: str) -> int | None:
    """Return the first // outside an RScript string literal."""

    quote = ""
    escaped = False
    for index, char in enumerate(line[:-1]):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == "/" and line[index + 1] == "/":
            return index
    return None


def _lint_apostrophes_in_line_comments(project: RsonProject) -> list[RuntimeIssue]:
    """Reject apostrophes that old SRHD runtime linking can parse as quotes."""

    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for container in _iter_code_containers(project):
        for line_number, line in enumerate(container.lines, start=1):
            comment_start = _line_comment_start(line)
            comment = line[comment_start + 2 :] if comment_start is not None else ""
            if comment_start is None or comment.count("'") % 2 == 0:
                continue
            issues.append(
                RuntimeIssue(
                    "error",
                    "runtime-apostrophe-in-line-comment",
                    "Непарный апостроф в //-комментарии может нарушить линковку старого runtime и завершить ход с Not link var; замените его типографским апострофом, дефисом или переформулируйте комментарий",
                    path,
                    f"{container.location}:{line_number}",
                    line.strip(),
                )
            )
    return issues


def _callable_tvars(project: RsonProject) -> set[str]:
    result = {
        str(item.get("Name", "")).casefold()
        for item in project.iter_objects()
        if str(item.get("Type", "")).casefold() == "tvar" and str(item.get("Name", "")).strip()
    }
    imported_assignment = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*ImportedFunction\s*\(",
        re.IGNORECASE,
    )
    for container in _iter_code_containers(project):
        for line in container.lines:
            result.update(
                match.group(1).casefold()
                for match in imported_assignment.finditer(_mask_non_code(line))
            )
    return result


def _lint_unresolved_user_functions(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
    native_functions: Mapping[str, NativeScriptFunctionInfo] | None = None,
) -> list[RuntimeIssue]:
    """Reject calls absent from the local scope, imports and SRHD API registry."""

    known_project = set(functions)
    native_functions = native_functions or {}
    shared_init = {name for name, block in functions.items() if block.code_type == "init"}
    callables = _callable_tvars(project)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for container in _iter_code_containers(project):
        local = _local_function_names(list(container.lines))
        available = set(RSCRIPT_RUNTIME_CALLS) | callables | local | set(native_functions)
        if container.field == "Code" and container.code_type == "turn":
            available.update(shared_init)
        reported: set[str] = set()
        for line_number, line in enumerate(container.lines, start=1):
            declaration = FUNCTION_RE.match(_mask_non_code(line))
            declared = declaration.group(1).casefold() if declaration else None
            for original in sorted(_calls(line), key=str.casefold):
                call = original.casefold()
                if call == declared or call in available or call in known_project or call in reported:
                    continue
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-unresolved-user-function",
                        f"Вызов {original} не определён в этом code object, не импортирован и отсутствует в реестре API SRHD 2.1.2500; игра может завершить ход с Not link var :{original}",
                        path,
                        f"{container.location}:{line_number}",
                        line.strip(),
                    )
                )
                reported.add(call)
        container_text = "\n".join(container.lines)
        masked_container = _mask_non_code(container_text)
        called_native = {call.casefold() for call in _calls(container_text)}
        for native_name, native_info in native_functions.items():
            if native_name not in called_native or not native_info.arities:
                continue
            for position, arguments in _call_arguments(masked_container, native_info.name):
                arity = 0 if len(arguments) == 1 and not arguments[0] else len(arguments)
                if arity not in native_info.arities:
                    line_number = masked_container.count("\n", 0, position) + 1
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-native-loader-function-arity-mismatch",
                            f"Нативная функция {native_info.name} из XenoNativeLoader ожидает аргументы {native_info.arities}, получено {arity}; проверяйте Native Script API manifest",
                            path,
                            f"{container.location}:{line_number}",
                            native_info.source,
                        )
                    )
    return issues
