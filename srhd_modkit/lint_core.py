from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping

from .blockpar import BlockParDocument, BlockParNode
from .scripts import RsonProject

IDENTIFIER_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
FUNCTION_RE = re.compile(r"^\s*function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.IGNORECASE)
FUNCTION_HEADER_RE = re.compile(
    r"^\s*function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)",
    re.IGNORECASE,
)
ASSIGN_ZERO_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*0\s*;")
ASSIGN_ONE_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*1\s*;")
ASSIGN_TURN_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*CurTurn\s*\(\s*\)\s*;", re.IGNORECASE)
VARIABLE_DECL_RE = re.compile(
    r"\b(?:int|dword|str|float|double|bool)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
    re.IGNORECASE,
)
VARIABLE_ASSIGN_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)")


# Calls that need a fully initialized world/player context or can walk a large
# part of the game state. The list is deliberately explicit: unknown calls are
# followed through the local function graph rather than guessed by their name.
WORLD_CALLS = {
    "player",
    "shipstar",
    "getshipplanet",
    "getshipruins",
    "shopitems",
    "storageitems",
    "galaxystars",
    "starnearbystars",
    "starplanets",
    "starruins",
    "starowner",
    "starbattle",
    "itemcost",
    "itemtype",
    "itemlevel",
    "eqmodule",
    "moduletoequipment",
    "itemextraspecialscountbytype",
    "itemextraspecialsaddbytype",
    "itemextraspecialsdeletebytype",
    "addplanetnews",
}
CONTROL_CALLS = {
    "if",
    "while",
    "for",
    "switch",
    "return",
    "function",
}


# Official RScript examples use Player() in onGlobal to decide whether GRun()
# should start the script.  These read-only bootstrap calls are therefore not
# evidence of unsafe world mutation by themselves.  Keep the allow-list narrow:
# any additional call on the same statement remains a startup warning.
STARTUP_BOOTSTRAP_CALLS = {
    "player",
    "getshippiraterank",
    "gcntrun",
    "isscriptactive",
    "grun",
}
_KNOWN_UNAVAILABLE_ENGINE_CALLS = {
    "idtostar": (
        "IdToStar отсутствует в игровом API SRHD 2.1.2500; "
        "RScript может собрать такое имя, но игра завершит ход с Not link var :IdToStar. "
        "Определите локальную ограниченную функцию восстановления через "
        "GalaxyStars()/GalaxyStar(i) или храните ID планеты"
    ),
}


@dataclass(frozen=True)
class RuntimeIssue:
    severity: str
    code: str
    message: str
    path: str | None = None
    location: str | None = None
    evidence: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ImportedFunctionReference:
    script_name: str
    library: str
    function: str
    alias: str | None
    call_arities: tuple[int, ...]
    path: str | None
    location: str
    evidence: str


@dataclass(frozen=True)
class ImportedFunctionReport:
    references: int
    dynamic_references: int
    complete: bool
    checked_dlls: tuple[str, ...]
    issues: tuple[RuntimeIssue, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "references": self.references,
            "dynamic_references": self.dynamic_references,
            "complete": self.complete,
            "checked_dlls": list(self.checked_dlls),
            "issues": [issue.as_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class LiteralCTReference:
    key: str
    path: str | None
    location: str
    evidence: str
    nonempty_sinks: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CustomFactionUse:
    faction: str
    path: str | None
    location: str
    evidence: str
    reachable: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FunctionBlock:
    name: str
    object_id: int | None
    field: str
    start_line: int
    lines: tuple[str, ...]
    code_type: str = ""

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def body_text(self) -> str:
        return "\n".join(self.lines[1:])

    @property
    def location(self) -> str:
        return f"object #{self.object_id} {self.field}:{self.start_line} function {self.name}"


@dataclass(frozen=True)
class CodeContainer:
    object_id: int | None
    field: str
    lines: tuple[str, ...]
    code_type: str = ""

    @property
    def location(self) -> str:
        return f"object #{self.object_id} {self.field}"


def _iter_code_containers(project: RsonProject) -> Iterable[CodeContainer]:
    """Yield every executable RSON field, including string OnActCode handlers."""

    for item in project.iter_objects():
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        code_type = str(item.get("Code.Type", "")).casefold()
        for field, value in item.items():
            if not field.casefold().endswith("code"):
                continue
            if isinstance(value, list):
                lines = tuple(str(line) for line in value)
            elif isinstance(value, str):
                lines = tuple(value.splitlines())
            else:
                continue
            yield CodeContainer(object_id, field, lines, code_type)


def _mask_non_code(text: str) -> str:
    """Replace comments and string contents with spaces, preserving offsets."""
    output: list[str] = []
    state = "code"
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""
        if state == "line-comment":
            if char == "\n":
                state = "code"
                output.append(char)
            else:
                output.append(" ")
        elif state == "block-comment":
            if char == "*" and following == "/":
                output.extend((" ", " "))
                index += 1
                state = "code"
            else:
                output.append("\n" if char == "\n" else " ")
        elif state == "string":
            if char == "\\" and following:
                output.extend((" ", " "))
                index += 1
            elif char == quote:
                output.append(" ")
                state = "code"
            else:
                output.append("\n" if char == "\n" else " ")
        elif char == "/" and following == "/":
            output.extend((" ", " "))
            index += 1
            state = "line-comment"
        elif char == "/" and following == "*":
            output.extend((" ", " "))
            index += 1
            state = "block-comment"
        elif char in {"'", '"'}:
            quote = char
            output.append(" ")
            state = "string"
        else:
            output.append(char)
        index += 1
    return "".join(output)


def _calls(text: str) -> set[str]:
    masked = _mask_non_code(text)
    return {
        match.group(1)
        for match in CALL_RE.finditer(masked)
        if match.group(1).casefold() not in CONTROL_CALLS
    }


def _brace_delta(text: str) -> int:
    masked = _mask_non_code(text)
    return masked.count("{") - masked.count("}")


def _extract_functions(project: RsonProject) -> tuple[dict[str, FunctionBlock], list[RuntimeIssue]]:
    functions: dict[str, FunctionBlock] = {}
    issues: list[RuntimeIssue] = []
    for item in project.iter_objects():
        for field in ("Code", "ActCode", "LinkCode"):
            lines = item.get(field)
            if not isinstance(lines, list):
                continue
            index = 0
            while index < len(lines):
                match = FUNCTION_RE.match(_mask_non_code(lines[index]))
                if not match:
                    index += 1
                    continue
                start = index
                depth = 0
                opened = False
                while index < len(lines):
                    masked_line = _mask_non_code(lines[index])
                    if "{" in masked_line:
                        opened = True
                    depth += masked_line.count("{") - masked_line.count("}")
                    index += 1
                    if opened and depth <= 0:
                        break
                block = FunctionBlock(
                    match.group(1),
                    item.get("#") if isinstance(item.get("#"), int) else None,
                    field,
                    start + 1,
                    tuple(str(value) for value in lines[start:index]),
                    str(item.get("Code.Type", "")).casefold(),
                )
                key = block.name.casefold()
                if key in functions:
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-duplicate-function",
                            f"Функция {block.name} определена несколько раз; порядок вызова неоднозначен",
                            str(project.path) if project.path else None,
                            block.location,
                        )
                    )
                else:
                    functions[key] = block
    return functions, issues


def _runtime_analysis_blocks(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> dict[str, FunctionBlock]:
    """Return declared functions plus executable handler segments.

    Several RSON fields execute code directly outside a declared function.
    They need the same data-flow checks, while function declarations embedded
    in a Top object must not be scanned a second time as handler code.
    """

    blocks = dict(functions)
    serial = 0
    for container in _iter_code_containers(project):
        covered: set[int] = set()
        index = 0
        while index < len(container.lines):
            if not FUNCTION_RE.match(_mask_non_code(container.lines[index])):
                index += 1
                continue
            end = _brace_block_end(container.lines, index)
            covered.update(range(index, end + 1))
            index = max(index + 1, end + 1)

        index = 0
        while index < len(container.lines):
            while index < len(container.lines) and index in covered:
                index += 1
            start = index
            while index < len(container.lines) and index not in covered:
                index += 1
            segment = container.lines[start:index]
            if not segment or not any(_mask_non_code(line).strip() for line in segment):
                continue
            serial += 1
            name = f"__handler_{serial}"
            blocks[name] = FunctionBlock(
                name,
                container.object_id,
                container.field,
                start,
                (f"function {name}()", *segment),
                container.code_type,
            )
    return blocks


def _call_graph(functions: dict[str, FunctionBlock]) -> dict[str, set[str]]:
    known = set(functions)
    return {
        name: {call.casefold() for call in _calls(block.body_text) if call.casefold() in known}
        for name, block in functions.items()
    }


def _local_function_names(lines: list[str]) -> set[str]:
    return {
        match.group(1).casefold()
        for line in lines
        if (match := FUNCTION_RE.match(_mask_non_code(str(line))))
    }


def _lint_cross_block_calls(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject calls to a user function defined only in another code object.

    RScript compiles Top code objects as separate scopes.  Merely seeing a
    function with the requested name somewhere in the RSON therefore does not
    make it linkable from a Turn/ActCode/LinkCode object.  The compiler can
    still emit SCR in this situation, but the game fails later with
    ``Not link var :FunctionName``.
    """
    known = set(functions)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for item in project.iter_objects():
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        containers: list[tuple[str, list[str]]] = []
        for field, value in item.items():
            if field in {"Code", "ActCode", "LinkCode"} and isinstance(value, list):
                containers.append((field, [str(line) for line in value]))
            elif field.casefold().endswith("code") and isinstance(value, str):
                containers.append((field, value.splitlines()))
        for field, lines in containers:
            local = _local_function_names(lines)
            reported: set[str] = set()
            for line_number, line in enumerate(lines, start=1):
                declaration = FUNCTION_RE.match(_mask_non_code(line))
                declared = declaration.group(1).casefold() if declaration else None
                for call in sorted(value.casefold() for value in _calls(line)):
                    if call == declared or call not in known or call in local or call in reported:
                        continue
                    target = functions[call]
                    # Projects produced by RScript 4.10f use an explicit Init
                    # Top as the shared function library for runtime objects.
                    # Unlabelled/Global code objects remain separate scopes.
                    caller_code_type = str(item.get("Code.Type", "")).casefold()
                    if target.code_type == "init" and field == "Code" and caller_code_type == "turn":
                        continue
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-cross-block-function-call",
                            f"Вызов {target.name} не слинкуется: функция определена в другом RSON code object; перенесите код или определение в один {field}",
                            path,
                            f"object #{object_id} {field}:{line_number}",
                            line.strip(),
                        )
                    )
                    reported.add(call)
    return issues


def _lint_unavailable_engine_calls(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject engine-like calls proven unavailable at runtime.

    RScript serializes unknown external call names without resolving them
    against the game executable.  A same-project function with that name is
    still valid and is checked separately for code-object scope.
    """

    known = set(functions)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for item in project.iter_objects():
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        containers: list[tuple[str, list[str]]] = []
        for field, value in item.items():
            if field in {"Code", "ActCode", "LinkCode"} and isinstance(value, list):
                containers.append((field, [str(line) for line in value]))
            elif field.casefold().endswith("code") and isinstance(value, str):
                containers.append((field, value.splitlines()))
        for field, lines in containers:
            local = _local_function_names(lines)
            reported: set[str] = set()
            for line_number, line in enumerate(lines, start=1):
                declaration = FUNCTION_RE.match(_mask_non_code(line))
                declared = declaration.group(1).casefold() if declaration else None
                for call in sorted(value.casefold() for value in _calls(line)):
                    if (
                        call == declared
                        or call not in _KNOWN_UNAVAILABLE_ENGINE_CALLS
                        or call in local
                        or call in known
                        or call in reported
                    ):
                        continue
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-unsupported-engine-call",
                            _KNOWN_UNAVAILABLE_ENGINE_CALLS[call],
                            path,
                            f"object #{object_id} {field}:{line_number}",
                            line.strip(),
                        )
                    )
                    reported.add(call)
    return issues
_OBJECT_API_ARGUMENTS: dict[str, tuple[int, ...]] = {
    "dist": (0, 1),
    "getequipmentstats": (0,),
    "id": (0,),
    "itemexist": (0,),
    "planettostar": (0,),
    "relationtoranger": (0, 1),
    "shipcanjump": (0, 1, 2),
    "shipowner": (0,),
    "shipstar": (0,),
    "shipistakeoff": (0,),
    "shipinnormalspace": (0,),
    "shiptypen": (0,),
    "starowner": (0,),
    "starplanets": (0,),
    "starruins": (0,),
    "starships": (0,),
}


def _iter_parsed_calls(text: str, function_name: str) -> Iterable[tuple[int, list[str], int]]:
    masked = _mask_non_code(text)
    pattern = re.compile(rf"\b{re.escape(function_name)}\s*\(", re.IGNORECASE)
    for match in pattern.finditer(masked):
        open_paren = masked.find("(", match.start())
        parsed = _split_call_arguments(text, open_paren)
        if parsed is not None:
            arguments, end = parsed
            yield match.start(), arguments, end


def _negative_null_condition(condition: str, variable: str) -> bool:
    wanted = re.escape(variable)
    value = condition.strip()
    return bool(
        re.fullmatch(
            rf"(?:!\s*{wanted}|{wanted}\s*(?:==|<=)\s*0|0\s*(?:==|>=)\s*{wanted})",
            value,
            re.IGNORECASE,
        )
    )


def _strip_balanced_outer_parentheses(expression: str) -> str:
    value = expression.strip()
    while value.startswith("(") and value.endswith(")"):
        depth = 0
        closes_at_end = False
        for index, char in enumerate(value):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    closes_at_end = index == len(value) - 1
                    break
        if not closes_at_end:
            break
        value = value[1:-1].strip()
    return value


def _split_top_level_boolean(expression: str, operator: str) -> list[str]:
    value = _strip_balanced_outer_parentheses(expression)
    result: list[str] = []
    depth = 0
    start = 0
    index = 0
    while index < len(value):
        char = value[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and value.startswith(operator, index):
            result.append(value[start:index].strip())
            index += len(operator)
            start = index
            continue
        index += 1
    result.append(value[start:].strip())
    return result


def _positive_object_condition(condition: str, variable: str) -> bool:
    wanted = re.escape(variable)
    value = condition.strip()
    return bool(
        re.fullmatch(
            rf"(?:{wanted}|{wanted}\s*(?:!=|>)\s*0|0\s*(?:!=|<)\s*{wanted})",
            value,
            re.IGNORECASE,
        )
    )


def _has_unbraced_control_prefix(lines: tuple[str, ...], index: int) -> bool:
    for line in reversed(lines[:index]):
        prior = _mask_non_code(line).strip()
        if prior:
            return prior.casefold() in {"else", "do"} or (prior.endswith(")") and "{" not in prior)
    return False


def _rscript_array_names(project: RsonProject) -> set[str]:
    names: set[str] = set()
    new_array = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*newarray\s*\(",
        re.IGNORECASE,
    )
    for item in project.iter_objects():
        if str(item.get("Type", "")).casefold() == "tvar":
            init = str(item.get("Init", ""))
            if re.search(r"\bnewarray\s*\(\s*1\s*\)", init, re.IGNORECASE) or (
                str(item.get("Var.Type", "")).casefold() == "array"
                and init.strip() == "1"
            ):
                name = str(item.get("Name", "")).strip()
                if name:
                    names.add(name.casefold())
    for container in _iter_code_containers(project):
        for line in container.lines:
            masked = _mask_non_code(line)
            for match in new_array.finditer(masked):
                arguments = _call_arguments(match.group(0) + masked[match.end() :], "newarray")
                if arguments and arguments[0][1] and arguments[0][1][0].strip() == "1":
                    names.add(match.group(1).casefold())
            for call in ("ArrayAdd", "ArrayClear", "ArrayDelete"):
                for _position, arguments in _call_arguments(masked, call):
                    if arguments and (name := _simple_identifier(arguments[0])):
                        names.add(name)
    return names
_RSCRIPT_ARRAY_CALLS = {
    "arrayadd",
    "arraychange",
    "arrayclear",
    "arraydelete",
    "arraydim",
    "arrayfind",
    "arrayfindinsorted",
    "arrayrandomize",
    "arraysort",
    "arraysortpartial",
}


def _condition_sets_for_lines(
    lines: tuple[str, ...],
    targets: set[int],
) -> dict[int, frozenset[str]]:
    """Return exact enclosing if conditions for selected source lines."""

    result: dict[int, set[str]] = {target: set() for target in targets}
    for index, line in enumerate(lines):
        if not re.search(r"\bif\s*\(", _mask_non_code(line), re.IGNORECASE):
            continue
        condition = _first_if_condition("\n".join(lines[index : min(len(lines), index + 8)]))
        body = _statement_body_range(lines, index)
        if condition is None or body is None:
            continue
        normalized = re.sub(r"\s+", "", _mask_non_code(condition)).casefold()
        for target in targets:
            if body[0] <= target <= body[1]:
                result[target].add(normalized)
    return {index: frozenset(values) for index, values in result.items()}


def _array_allocation_sizes(project: RsonProject) -> dict[str, set[int]]:
    result: dict[str, set[int]] = {}
    direct = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*newarray\s*\(\s*([+-]?\d+)\s*\)",
        re.IGNORECASE,
    )
    for item in project.iter_objects():
        if str(item.get("Type", "")).casefold() != "tvar":
            continue
        name = str(item.get("Name", "")).strip().casefold()
        init = str(item.get("Init", ""))
        match = re.fullmatch(r"\s*newarray\s*\(\s*([+-]?\d+)\s*\)\s*;?\s*", init, re.IGNORECASE)
        if name and match:
            result.setdefault(name, set()).add(int(match.group(1)))
    for container in _iter_code_containers(project):
        for line in container.lines:
            for match in direct.finditer(_mask_non_code(line)):
                result.setdefault(match.group(1).casefold(), set()).add(int(match.group(2)))
    return result


def _numeric_variable_bounds(project: RsonProject) -> dict[str, tuple[int, int]]:
    """Collect conservative literal/RndObject ranges used by loop contracts."""

    values: dict[str, list[tuple[int, int]]] = {}
    assignment = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )

    def remember(name: str, low: int, high: int) -> None:
        values.setdefault(name.casefold(), []).append((min(low, high), max(low, high)))

    for item in project.iter_objects():
        if str(item.get("Type", "")).casefold() != "tvar":
            continue
        name = str(item.get("Name", "")).strip()
        if str(item.get("Var.Type", "")).casefold() == "array":
            continue
        value = _constant_int(str(item.get("Init", "")))
        if name and value is not None:
            remember(name, value, value)
    for container in _iter_code_containers(project):
        for line in container.lines:
            masked = _mask_non_code(line)
            for match in assignment.finditer(masked):
                expression = match.group(2).strip()
                literal = _constant_int(expression)
                if literal is not None:
                    remember(match.group(1), literal, literal)
                    continue
                calls = _call_arguments(expression, "RndObject")
                if not calls or len(calls[0][1]) < 2:
                    continue
                low = _constant_int(calls[0][1][0])
                high = _constant_int(calls[0][1][1])
                if low is not None and high is not None:
                    remember(match.group(1), low, high)
    return {
        name: (min(low for low, _high in ranges), max(high for _low, high in ranges))
        for name, ranges in values.items()
    }


def _statement_body_range(lines: tuple[str, ...], header: int) -> tuple[int, int] | None:
    """Return the body range of a braced or single-statement control line."""

    masked = _mask_non_code(lines[header])
    if "{" in masked:
        return header, _brace_block_end(lines, header)
    index = header + 1
    while index < len(lines) and not _mask_non_code(lines[index]).strip():
        index += 1
    if index >= len(lines):
        return None
    if "{" in _mask_non_code(lines[index]):
        return index, _brace_block_end(lines, index)
    return index, index


def _simple_for_range(
    line: str,
    bounds: dict[str, tuple[int, int]],
) -> tuple[str, int, int] | None:
    match = re.search(r"\bfor\s*\((.*)\)", _mask_non_code(line), re.IGNORECASE)
    if not match:
        return None
    clauses = match.group(1).split(";")
    if len(clauses) != 3:
        return None
    initial = re.fullmatch(
        r"\s*(?:int\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([+-]?\d+)\s*",
        clauses[0],
        re.IGNORECASE,
    )
    if not initial:
        return None
    iterator = initial.group(1).casefold()
    low = int(initial.group(2))
    condition = re.fullmatch(
        rf"\s*{re.escape(iterator)}\s*(<=|<)\s*([A-Za-z_][A-Za-z0-9_]*|[+-]?\d+)\s*",
        clauses[1],
        re.IGNORECASE,
    )
    if not condition:
        return None
    raw_bound = condition.group(2)
    if re.fullmatch(r"[+-]?\d+", raw_bound):
        high = int(raw_bound)
    else:
        known = bounds.get(raw_bound.casefold())
        if known is None:
            return None
        high = known[1]
    if condition.group(1) == "<":
        high -= 1
    increment = re.sub(r"\s+", "", clauses[2]).casefold()
    if increment not in {
        f"{iterator}={iterator}+1",
        f"{iterator}++",
        f"++{iterator}",
    }:
        return None
    return iterator, low, high


def _index_range(
    expression: str,
    local_ranges: dict[str, tuple[int, int]],
    bounds: dict[str, tuple[int, int]],
) -> tuple[int, int] | None:
    folded = re.sub(r"\s+", "", expression).casefold()
    literal = _constant_int(folded)
    if literal is not None:
        return literal, literal
    affine = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)([+-]\d+)?", folded)
    if not affine:
        return None
    base = local_ranges.get(affine.group(1)) or bounds.get(affine.group(1))
    if base is None:
        return None
    offset = int(affine.group(2) or "0")
    return base[0] + offset, base[1] + offset


def _brace_block_end(lines: tuple[str, ...], start: int) -> int:
    depth = 0
    opened = False
    for index in range(start, len(lines)):
        masked = _mask_non_code(lines[index])
        opened |= "{" in masked
        depth += masked.count("{") - masked.count("}")
        if opened and depth <= 0:
            return index
    return start
_LOCAL_DECLARATION_STATEMENT_RE = re.compile(
    r"\b(?:int|dword|str|float|double|bool|unknown)\s+([^;\r\n]+)",
    re.IGNORECASE,
)


def _local_declaration_sites(text: str) -> list[tuple[str, int]]:
    """Return every name from typed declarations, including comma lists."""

    result: list[tuple[str, int]] = []
    for statement in _LOCAL_DECLARATION_STATEMENT_RE.finditer(_mask_non_code(text)):
        payload = statement.group(1)
        payload_start = statement.start(1)
        declarations: list[tuple[str, int]] = []
        depth = 0
        start = 0
        for index, char in enumerate(payload):
            if char in "([":
                depth += 1
            elif char in ")]":
                depth = max(0, depth - 1)
            elif char == "," and depth == 0:
                declarations.append((payload[start:index], start))
                start = index + 1
        declarations.append((payload[start:], start))
        for declaration, offset in declarations:
            match = re.match(
                r"\s*(?:(?:int|dword|str|float|double|bool|unknown)\s+)?"
                r"([A-Za-z_][A-Za-z0-9_]*)\b",
                declaration,
                re.IGNORECASE,
            )
            if match:
                result.append(
                    (
                        match.group(1).casefold(),
                        payload_start + offset + match.start(1),
                    )
                )
    return result


def _local_declaration_names(text: str) -> set[str]:
    return {name for name, _position in _local_declaration_sites(text)}
_ITEM_RETURN_CALLS = {
    "createequipment",
    "createhull",
    "createitem",
    "createquestitem",
    "getitemfromship",
    "groupitem",
    "idtoitem",
    "planetitems",
    "shipeqinslot",
    "shopitems",
    "staritems",
    "storageitems",
}


def _item_returning_functions(functions: dict[str, FunctionBlock]) -> set[str]:
    """Infer helpers whose result is a proven Item object."""

    result: set[str] = set()
    changed = True
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    while changed:
        changed = False
        sources = _ITEM_RETURN_CALLS | result
        for name, block in functions.items():
            item_vars: set[str] = set()
            returns_item = False
            for line in block.lines[1:]:
                masked = _mask_non_code(line)
                for match in assignment.finditer(masked):
                    target = match.group(1).casefold()
                    expression = match.group(2)
                    calls = {call.casefold() for call in _calls(expression)}
                    identifiers = {value.casefold() for value in IDENTIFIER_RE.findall(expression)}
                    is_item = bool(calls & sources or identifiers & item_vars)
                    if target == "result" and is_item:
                        returns_item = True
                    elif target != "result":
                        if is_item:
                            item_vars.add(target)
                        else:
                            item_vars.discard(target)
            if returns_item and name not in result:
                result.add(name)
                changed = True
    return result


def _reachable(starts: Iterable[str], graph: dict[str, set[str]]) -> set[str]:
    pending = [name.casefold() for name in starts if name.casefold() in graph]
    result: set[str] = set()
    while pending:
        name = pending.pop()
        if name in result:
            continue
        result.add(name)
        pending.extend(graph.get(name, ()))
    return result


def _has_exit_guard(lines: tuple[str, ...], variable: str, before: int) -> bool:
    wanted = variable.casefold()
    for index in range(1, max(1, before)):
        window = "\n".join(lines[index : min(before, index + 7)])
        masked = _mask_non_code(window)
        folded = masked.casefold()
        if "if" not in folded or "exit" not in folded:
            continue
        negative = re.search(rf"!\s*{re.escape(wanted)}\b", folded)
        zero = re.search(rf"\b{re.escape(wanted)}\s*==\s*0\b", folded)
        if negative or zero:
            return True
    return False


def _has_turn_grace(lines: tuple[str, ...], variable: str, before: int) -> bool:
    prefix = _mask_non_code("\n".join(lines[1:before])).casefold()
    wanted = re.escape(variable.casefold())
    comparisons = (
        rf"curturn\s*\(\s*\)\s*<=\s*{wanted}\b",
        rf"\b{wanted}\s*>=\s*curturn\s*\(\s*\)",
    )
    return "exit" in prefix and any(re.search(pattern, prefix) for pattern in comparisons)


def _runtime_call_path(
    starts: set[str],
    graph: Mapping[str, set[str]],
    functions: Mapping[str, FunctionBlock],
    target: str,
) -> str:
    """Return one shortest runtime call path for a diagnostic message."""

    def display(name: str) -> str:
        block = functions[name]
        if name.startswith("__handler_"):
            return "Turn" if block.code_type == "turn" else "Handler"
        return block.name

    wanted = target.casefold()
    incoming = {
        child
        for parent in starts
        for child in graph.get(parent.casefold(), ())
    }
    roots = {
        start.casefold() for start in starts
        if start.casefold() in functions and start.casefold() not in incoming
    }
    if not roots:
        roots = {start.casefold() for start in starts if start.casefold() in functions}
    pending: list[tuple[str, tuple[str, ...]]] = [
        (start, (start,)) for start in sorted(roots)
    ]
    visited: set[str] = set()
    while pending:
        name, path = pending.pop(0)
        if name in visited:
            continue
        visited.add(name)
        if name == wanted:
            labels: list[str] = []
            for item in path:
                label = display(item)
                if not labels or labels[-1] != label:
                    labels.append(label)
            return " -> ".join(labels)
        for child in sorted(graph.get(name, ())):
            if child in functions and child not in visited:
                pending.append((child, (*path, child)))
    return functions[wanted].name if wanted in functions else target


def _dialog_scoped_turn_objects(project: RsonProject) -> set[int]:
    """Find Turn graph nodes reached from dialog events, not the game clock."""

    objects = {
        item["#"]: item
        for item in project.iter_objects()
        if isinstance(item.get("#"), int)
    }
    turns = {
        object_id
        for object_id, item in objects.items()
        if str(item.get("Code.Type", "")).casefold() == "turn"
    }
    dialog_sources = {
        object_id
        for object_id, item in objects.items()
        if str(item.get("Type", "")).casefold().startswith("tdialog")
        or str(item.get("Code.Type", "")).casefold() == "dialogbegin"
    }
    outgoing: dict[int, set[int]] = {object_id: set() for object_id in objects}
    incoming: dict[int, set[int]] = {object_id: set() for object_id in turns}
    links = project.data.get("Visual.Links", [])
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            begin = link.get("Begin")
            end = link.get("End")
            if begin in objects and end in objects:
                outgoing[begin].add(end)
                if end in turns:
                    incoming[end].add(begin)

    entry_states: dict[int, set[bool]] = {object_id: set() for object_id in turns}
    pending: list[tuple[int, bool]] = []
    for object_id in turns:
        parent = objects[object_id].get("Parent")
        if parent in dialog_sources:
            pending.append((object_id, True))
        elif parent not in (-1, None):
            pending.append((object_id, False))
        if not incoming[object_id]:
            pending.append((object_id, False))
        for source in incoming[object_id]:
            if source in dialog_sources:
                pending.append((object_id, True))
            elif source not in turns:
                pending.append((object_id, False))

    seen: set[tuple[int, bool]] = set()
    while pending:
        current, dialog_scoped = pending.pop()
        state = (current, dialog_scoped)
        if state in seen:
            continue
        seen.add(state)
        entry_states[current].add(dialog_scoped)
        for child in outgoing.get(current, ()):
            if child in turns:
                pending.append((child, dialog_scoped))
    return {
        object_id
        for object_id, states in entry_states.items()
        if states == {True}
    }


def _call_arguments(text: str, function_name: str) -> list[tuple[int, list[str]]]:
    """Return balanced argument lists for calls in already masked code."""

    pattern = re.compile(rf"\b{re.escape(function_name)}\s*\(", re.IGNORECASE)
    result: list[tuple[int, list[str]]] = []
    for match in pattern.finditer(text):
        depth = 1
        start = match.end()
        index = start
        argument_start = start
        arguments: list[str] = []
        while index < len(text) and depth:
            char = text[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    arguments.append(text[argument_start:index].strip())
                    result.append((match.start(), arguments))
                    break
            elif char == "," and depth == 1:
                arguments.append(text[argument_start:index].strip())
                argument_start = index + 1
            index += 1
    return result


def _function_parameters(block: FunctionBlock) -> tuple[str, ...]:
    """Return normalized parameter names, accepting decompiler type prefixes."""

    header = FUNCTION_HEADER_RE.match(_mask_non_code(block.lines[0])) if block.lines else None
    if not header or not header.group(2).strip():
        return ()
    parameters: list[str] = []
    for declaration in header.group(2).split(","):
        names = IDENTIFIER_RE.findall(declaration)
        if not names:
            return ()
        parameters.append(names[-1].casefold())
    return tuple(parameters)


def _simple_identifier(expression: str) -> str | None:
    value = expression.strip().casefold()
    return value if IDENTIFIER_RE.fullmatch(value) else None


def _shared_tvars(project: RsonProject) -> set[str]:
    return {
        str(item.get("Name", "")).casefold()
        for item in project.iter_objects()
        if str(item.get("Type", "")).casefold() == "tvar" and str(item.get("Name", "")).strip()
    }


def _dialog_code_object_ids(project: RsonProject) -> set[int]:
    result = _dialog_scoped_turn_objects(project)
    for item in project.iter_objects():
        object_id = item.get("#")
        if not isinstance(object_id, int):
            continue
        if str(item.get("Code.Type", "")).casefold() == "dialogbegin":
            result.add(object_id)
        elif str(item.get("Type", "")).casefold().startswith("tdialog"):
            result.add(object_id)
    return result


def _enclosing_if_conditions(lines: tuple[str, ...], line_index: int) -> list[str]:
    result: list[str] = []
    for index in range(line_index + 1):
        if _brace_block_end(lines, index) < line_index:
            continue
        condition = _first_if_condition(
            "\n".join(lines[index : min(len(lines), index + 8)])
        )
        if condition is not None:
            result.append(condition)
    return result


def _persistent_array_first_run_gates(project: RsonProject) -> dict[str, set[str]]:
    """Map arrays initialized only below a negated long-lived scalar gate."""

    arrays = _rscript_array_names(project) & _shared_tvars(project)
    scalar_tvars = _shared_tvars(project) - arrays
    assignments: dict[str, list[set[str]]] = {name: [] for name in arrays}
    assignment = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*newarray\s*\(",
        re.IGNORECASE,
    )
    for container in _iter_code_containers(project):
        for index, line in enumerate(container.lines):
            for match in assignment.finditer(_mask_non_code(line)):
                name = match.group(1).casefold()
                if name not in assignments:
                    continue
                gates: set[str] = set()
                for condition in _enclosing_if_conditions(container.lines, index):
                    folded = _mask_non_code(condition)
                    for gate in scalar_tvars:
                        wanted = re.escape(gate)
                        if re.search(
                            rf"(?:!\s*{wanted}\b|\b{wanted}\s*(?:==|<=)\s*0\b|\b0\s*(?:==|>=)\s*{wanted}\b)",
                            folded,
                            re.IGNORECASE,
                        ):
                            gates.add(gate)
                assignments[name].append(gates)
    return {
        name: set.intersection(*gate_sets)
        for name, gate_sets in assignments.items()
        if gate_sets and all(gate_sets) and set.intersection(*gate_sets)
    }
_WORLD_OBJECT_ARGUMENT_TYPES: dict[str, dict[int, str]] = {
    "planettostar": {0: "planet"},
    "planetrace": {0: "planet"},
    "planeteco": {0: "planet"},
    "planetowner": {0: "planet"},
    "buywarrior": {0: "planet"},
    "starname": {0: "star"},
    "starowner": {0: "star"},
    "starbattle": {0: "star"},
    "starenemythreatlevel": {0: "star"},
    "starplanets": {0: "star"},
    "starships": {0: "star"},
    "starruins": {0: "star"},
    "starnearbystars": {0: "star"},
    "shipstar": {0: "ship"},
    "getshipplanet": {0: "ship"},
    "getshipruins": {0: "ship"},
    "shipout": {0: "ship"},
    "shipinhyperspace": {0: "ship"},
    "shipinnormalspace": {0: "ship"},
    "shipgetbad": {0: "ship"},
}


def _line_call_sites(masked: str) -> list[tuple[int, str, list[str]]]:
    calls: list[tuple[int, str, list[str]]] = []
    for match in CALL_RE.finditer(masked):
        name = match.group(1)
        if name.casefold() in CONTROL_CALLS:
            continue
        parsed = _call_arguments(masked[match.start():], name)
        if parsed:
            calls.append((match.start(), name.casefold(), parsed[0][1]))
    return sorted(calls)


def _code_line_contexts(lines: list[str]) -> tuple[list[int], list[str | None]]:
    depths: list[int] = []
    contexts: list[str | None] = []
    depth = 0
    function_name: str | None = None
    function_opened = False
    function_depth = 0
    for line in lines:
        masked = _mask_non_code(line)
        match = FUNCTION_RE.match(masked) if function_name is None else None
        if match:
            function_name = match.group(1).casefold()
            function_opened = False
            function_depth = 0
        depths.append(depth)
        contexts.append(function_name)
        delta = masked.count("{") - masked.count("}")
        depth += delta
        if function_name is not None:
            function_opened |= "{" in masked
            function_depth += delta
            if function_opened and function_depth <= 0:
                function_name = None
    return depths, contexts
_SHIP_EFFECT_CALLS = {
    "getitemfromship": "mutates",
    "ordertakeoff": "takes_off",
    "shipout": "ships_out",
    "shipdestroy": "ships_out",
}


def _function_call_sites(block: FunctionBlock) -> list[tuple[int, int, str, list[str]]]:
    """Return line/depth/call/args records in source order."""

    result: list[tuple[int, int, str, list[str]]] = []
    depth = 0
    for line_offset, line in enumerate(block.lines):
        masked = _mask_non_code(line)
        depth_before = depth
        for _position, name, arguments in _line_call_sites(masked):
            result.append((line_offset, depth_before, name, arguments))
        depth += masked.count("{") - masked.count("}")
    return result
_ORDER_MUTATION_CALLS = {
    "ordernone": 0,
    "orderfollowship": 0,
    "orderjump": 0,
    "orderlanding": 0,
    "shipsetbad": 0,
    "orderlock": 0,
}


def _order_call_mutates(call: str, arguments: list[str]) -> bool:
    if call == "orderlock" and len(arguments) < 2:
        return False
    if call == "shipsetbad" and len(arguments) < 2:
        return False
    return call in _ORDER_MUTATION_CALLS and bool(arguments)


def _line_depths(lines: tuple[str, ...]) -> list[int]:
    result: list[int] = []
    depth = 0
    for line in lines:
        result.append(depth)
        depth += _brace_delta(line)
    return result


def _variable_reassigned(
    lines: tuple[str, ...],
    variable: str,
    start: int,
    end: int,
) -> bool:
    assignment = re.compile(rf"\b{re.escape(variable)}\s*=(?!=)", re.IGNORECASE)
    return any(assignment.search(_mask_non_code(lines[index])) for index in range(start, end))


def _has_exit_transit_condition(text: str, variable: str) -> bool:
    """Recognize one balanced if(condition) whose taken path exits."""

    masked = _mask_non_code(text)
    match = re.search(r"\bif\s*\(", masked, re.IGNORECASE)
    if not match:
        return False
    start = match.end()
    depth = 1
    close = -1
    for index in range(start, len(masked)):
        if masked[index] == "(":
            depth += 1
        elif masked[index] == ")":
            depth -= 1
            if depth == 0:
                close = index
                break
    if close < 0:
        return False
    condition = masked[start:close]
    wanted = re.escape(variable)
    positive_hyper = False
    for hyper in re.finditer(
        rf"\bShipInHyperSpace\s*\(\s*{wanted}\s*\)", condition, re.IGNORECASE
    ):
        prefix = condition[: hyper.start()].rstrip()
        if not prefix.endswith("!"):
            positive_hyper = True
            break
    non_normal = bool(
        re.search(
            rf"!\s*ShipInNormalSpace\s*\(\s*{wanted}\s*\)",
            condition,
            re.IGNORECASE,
        )
    )
    if not (positive_hyper or non_normal):
        return False
    rest = masked[close + 1 :].lstrip()
    if re.match(r"(?:exit|return|continue)\b", rest, re.IGNORECASE):
        return True
    if not rest.startswith("{"):
        return False
    depth = 0
    block_close = -1
    for index, char in enumerate(rest):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                block_close = index
                break
    if block_close < 0:
        return False
    body = rest[1:block_close].strip()
    return bool(re.search(r"(?:exit|return|continue)\s*;?\s*$", body, re.IGNORECASE))


def _has_transit_guard_before(
    block: FunctionBlock,
    line_offset: int,
    variable: str,
) -> bool:
    """Prove a dominating early exit or enclosing normal-space branch."""

    lines = block.lines
    depths = _line_depths(lines)
    wanted = re.escape(variable)
    for index in range(1, line_offset):
        window = "\n".join(lines[index:line_offset])
        if (
            _has_exit_transit_condition(window, variable)
            and depths[index] <= depths[line_offset]
            and not _variable_reassigned(lines, variable, index + 1, line_offset + 1)
        ):
            return True

    for index in range(1, line_offset + 1):
        masked = _mask_non_code(lines[index])
        if "if" not in masked.casefold() or "{" not in masked:
            continue
        positive = re.search(
            rf"!\s*ShipInHyperSpace\s*\(\s*{wanted}\s*\)", masked, re.IGNORECASE
        ) or re.search(
            rf"\bShipInNormalSpace\s*\(\s*{wanted}\s*\)", masked, re.IGNORECASE
        )
        if "||" in masked or not positive or _brace_block_end(lines, index) < line_offset:
            continue
        if not _variable_reassigned(lines, variable, index + 1, line_offset + 1):
            return True

    same_line_prefix = _mask_non_code(lines[line_offset])
    direct_call_positions = [
        position
        for position, call, arguments in _line_call_sites(same_line_prefix)
        if _order_call_mutates(call, arguments)
        and arguments
        and _simple_identifier(arguments[0]) == variable
    ]
    if direct_call_positions:
        prefix = same_line_prefix[: min(direct_call_positions)]
        if re.search(
            rf"!\s*ShipInHyperSpace\s*\(\s*{wanted}\s*\)", prefix, re.IGNORECASE
        ) or re.search(
            rf"\bShipInNormalSpace\s*\(\s*{wanted}\s*\)", prefix, re.IGNORECASE
        ):
            return True
    return False


def _has_late_transit_guard(
    block: FunctionBlock,
    line_offset: int,
    variable: str,
) -> bool:
    depths = _line_depths(block.lines)
    origin_depth = depths[line_offset]
    for index in range(line_offset + 1, len(block.lines)):
        masked_line = _mask_non_code(block.lines[index])
        if depths[index] <= origin_depth and re.fullmatch(
            r"\s*(?:exit|return|continue)\s*;?\s*", masked_line, re.IGNORECASE
        ):
            return False
        window = "\n".join(block.lines[index : min(len(block.lines), index + 8)])
        if _has_exit_transit_condition(window, variable):
            return True
    return False
_MOBILE_SHIP_SOURCES = {
    "buyranger",
    "buytransport",
    "buywarrior",
    "groupship",
    "grouptoship",
    "player",
    "starships",
}


def _mobile_ship_returning_functions(
    functions: dict[str, FunctionBlock],
) -> set[str]:
    """Infer helpers that return a mobile ship obtained from a proven source."""

    result: set[str] = set()
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    changed = True
    while changed:
        changed = False
        sources = _MOBILE_SHIP_SOURCES | result
        for name, block in functions.items():
            mobile: set[str] = set()
            returns_mobile = False
            for line in block.lines[1:]:
                for match in assignment.finditer(_mask_non_code(line)):
                    target = match.group(1).casefold()
                    expression = match.group(2)
                    calls = {call.casefold() for call in _calls(expression)}
                    identifiers = {
                        value.casefold() for value in IDENTIFIER_RE.findall(expression)
                    }
                    proven = bool(calls & sources or (not calls and identifiers & mobile))
                    if target == "result":
                        returns_mobile |= proven
                    elif proven:
                        mobile.add(target)
                    else:
                        mobile.discard(target)
            if returns_mobile and name not in result:
                result.add(name)
                changed = True
    return result


def _mobile_ship_variables(
    block: FunctionBlock,
    returning_functions: set[str],
) -> set[str]:
    """Find variables with evidence that they can denote a dockable mobile ship."""

    body = _mask_non_code(block.body_text)
    parameters = set(_function_parameters(block))
    mobile = {
        parameter
        for parameter in parameters
        if re.search(
            rf"\b(?:GetShipPlanet|GetShipRuins|ShipIsTakeoff)\s*\(\s*{re.escape(parameter)}\s*\)",
            body,
            re.IGNORECASE,
        )
    }
    assignment = re.compile(
        r"(?:\b(?:int|dword|str|float|double|bool|unknown)\s+)?"
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*([^;]+)",
        re.IGNORECASE,
    )
    sources = _MOBILE_SHIP_SOURCES | returning_functions
    changed = True
    while changed:
        changed = False
        for line in block.lines[1:]:
            for match in assignment.finditer(_mask_non_code(line)):
                target = match.group(1).casefold()
                expression = match.group(2)
                calls = {call.casefold() for call in _calls(expression)}
                identifiers = {
                    value.casefold() for value in IDENTIFIER_RE.findall(expression)
                }
                if calls & sources or (not calls and identifiers & mobile):
                    if target not in mobile:
                        mobile.add(target)
                        changed = True
    return mobile


def _exiting_if_condition(text: str) -> str | None:
    """Return a balanced if-condition only when its taken branch exits."""

    masked = _mask_non_code(text)
    match = re.search(r"\bif\s*\(", masked, re.IGNORECASE)
    if not match:
        return None
    start = match.end()
    depth = 1
    close = -1
    for index in range(start, len(masked)):
        if masked[index] == "(":
            depth += 1
        elif masked[index] == ")":
            depth -= 1
            if depth == 0:
                close = index
                break
    if close < 0:
        return None
    rest = masked[close + 1 :].lstrip()
    if re.match(r"(?:exit|return|continue)\b", rest, re.IGNORECASE):
        return masked[start:close]
    if not rest.startswith("{"):
        return None
    depth = 0
    block_close = -1
    for index, char in enumerate(rest):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                block_close = index
                break
    if block_close < 0:
        return None
    body = rest[1:block_close].strip()
    if re.search(r"(?:exit|return|continue)\s*;?\s*$", body, re.IGNORECASE):
        return masked[start:close]
    return None


def _first_if_condition(text: str) -> str | None:
    masked = _mask_non_code(text)
    match = re.search(r"\bif\s*\(", masked, re.IGNORECASE)
    if not match:
        return None
    start = match.end()
    depth = 1
    for index in range(start, len(masked)):
        if masked[index] == "(":
            depth += 1
        elif masked[index] == ")":
            depth -= 1
            if depth == 0:
                return masked[start:index]
    return None
_RESOURCE_FREE_CUSTOM_FACTION = "SubFactionFixedStanding"
_BASE_CUSTOM_FACTION_EMBLEM_KEYS = frozenset(
    value.casefold()
    for value in (
        "2Blazer",
        "2Fei",
        "2Gaal",
        "2Keller",
        "2Kling",
        "2Maloc",
        "2None",
        "2Peleng",
        "2People",
        "2PirateClan",
        "2PirateClanFei",
        "2PirateClanGaal",
        "2PirateClanMaloc",
        "2PirateClanPeleng",
        "2PirateClanPeople",
        "2Terron",
    )
)


def literal_custom_faction_uses(project: RsonProject) -> list[CustomFactionUse]:
    """Extract non-empty literal ShipCustomFaction setters from executable code."""

    functions, _issues = _extract_functions(project)
    blocks = _runtime_analysis_blocks(project, functions)
    graph = _call_graph(blocks)
    reachable = _reachable(
        {name for name in blocks if name.startswith("__handler_")},
        graph,
    )
    path = str(project.path) if project.path else None
    result: list[CustomFactionUse] = []
    pattern = re.compile(r"\bShipCustomFaction\s*\(", re.IGNORECASE)
    for name, block in blocks.items():
        text = "\n".join(block.lines[1:])
        masked = _mask_non_code(text)
        for match in pattern.finditer(masked):
            open_paren = masked.find("(", match.start())
            parsed = _split_call_arguments(text, open_paren)
            if parsed is None:
                continue
            arguments, end = parsed
            if len(arguments) < 2:
                continue
            faction = _literal_string(arguments[1])
            if faction in {None, "", _RESOURCE_FREE_CUSTOM_FACTION}:
                continue
            line_index = text.count("\n", 0, match.start()) + 1
            result.append(
                CustomFactionUse(
                    faction,
                    path,
                    f"{block.location} line {block.start_line + line_index}",
                    text[match.start():end].strip(),
                    name in reachable,
                )
            )
    return result


def _custom_faction_emblem_keys(document: BlockParDocument) -> set[str]:
    """Return flattened Data/Race/Emblem keys used by the BlockPar path API."""

    result: set[str] = set()

    def collect(node: BlockParNode, prefix: str = "") -> None:
        for parameter in node.parameters:
            if parameter.value.strip():
                result.add((prefix + parameter.key).casefold())
        for child in node.children:
            collect(child, prefix + child.name)

    def walk(nodes: Iterable[BlockParNode], path: tuple[str, ...] = ()) -> None:
        for node in nodes:
            current = (*path, node.name.casefold())
            if len(current) >= 2 and current[-2:] == ("race", "emblem"):
                collect(node)
            else:
                walk(node.children, current)

    walk(document.roots)
    return result


def _condition_call_polarity(condition: str, call: str, variable: str) -> set[bool]:
    """Return True for positive and False for directly negated call occurrences."""

    result: set[bool] = set()
    pattern = re.compile(
        rf"\b{re.escape(call)}\s*\(\s*{re.escape(variable)}\s*(?:,|\))",
        re.IGNORECASE,
    )
    for match in pattern.finditer(condition):
        prefix = condition[: match.start()].rstrip()
        result.add(not prefix.endswith("!"))
    return result


def _literal_string(expression: str) -> str | None:
    value = expression.strip()
    if len(value) < 2 or value[0] not in {"'", '"'} or value[-1] != value[0]:
        return None
    # A concatenation is not a literal, but it also starts and ends with a quote:
    # `'a.' + name + '.b'` would otherwise be read as the key `a.' + name + '.b`.
    # Only an expression that is nothing but one quoted run qualifies.
    if value.count(value[0]) != 2:
        return None
    return value[1:-1]


def _constant_int(expression: str) -> int | None:
    value = expression.strip()
    return int(value) if re.fullmatch(r"[+-]?\d+", value) else None


def _runtime_object_graph(
    project: RsonProject,
) -> tuple[dict[int, dict[str, Any]], dict[int, set[int]]]:
    objects = {
        item["#"]: item
        for item in project.iter_objects()
        if isinstance(item.get("#"), int)
    }
    outgoing: dict[int, set[int]] = {object_id: set() for object_id in objects}
    links = project.data.get("Visual.Links", [])
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            begin, end = link.get("Begin"), link.get("End")
            if begin in objects and end in objects:
                outgoing[begin].add(end)
    for object_id, item in objects.items():
        parent = item.get("Parent")
        if parent in objects:
            outgoing[parent].add(object_id)
    return objects, outgoing


def _reachable_object_ids(starts: Iterable[int], outgoing: Mapping[int, set[int]]) -> set[int]:
    pending = [value for value in starts if value in outgoing]
    result: set[int] = set()
    while pending:
        object_id = pending.pop()
        if object_id in result:
            continue
        result.add(object_id)
        pending.extend(outgoing.get(object_id, ()))
    return result


def _leading_if_condition(line: str) -> tuple[str, int] | None:
    masked = _mask_non_code(line)
    match = re.search(r"\bif\s*\(", masked, re.IGNORECASE)
    if not match:
        return None
    start = masked.find("(", match.start()) + 1
    depth = 1
    for index in range(start, len(masked)):
        char = masked[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return masked[start:index], index
    return None


def _range_has_unconditional_exit(
    lines: tuple[str, ...],
    start: int,
    end: int,
) -> bool:
    if start == end:
        return bool(
            re.search(
                r"\b(?:exit|return)\s*;",
                _mask_non_code(lines[start]),
                re.IGNORECASE,
            )
        )
    depth = 0
    opened = False
    for index in range(start, min(end + 1, len(lines))):
        masked = _mask_non_code(lines[index])
        before = depth
        if index == start:
            opened = "{" in masked
        if opened and before == 1 and re.fullmatch(
            r"\s*(?:exit|return)\s*;\s*",
            masked,
            re.IGNORECASE,
        ):
            return True
        depth += masked.count("{") - masked.count("}")
    return False
_MOBILE_SHIP_FACTORY_CALLS = {
    "buybigwarrior",
    "buypirate",
    "buyranger",
    "buytranclucator",
    "buytransport",
    "buywarrior",
}
_SHIP_MUTATION_ARGUMENTS: dict[str, tuple[int, ...]] = {
    "additemtoship": (1,),
    "chameleon": (0,),
    "delitemfromship": (1,),
    "notalktoship": (0,),
    "setdata": (2,),
    "setname": (0,),
    "shipcalcparam": (0,),
    "shipcustomfaction": (0,),
    "shipdestroy": (0,),
    "shipface": (0,),
    "shipfreeflight": (0,),
    "shipjoin": (1,),
    "shipjointoscript": (1,),
    "shipout": (0,),
    "shipowner": (0,),
    "shippicksitem": (0,),
    "shiprefuel": (0,),
    "shiprepaireq": (0,),
    "shipsetbad": (0,),
    "shipsetcoords": (0,),
    "shipstanding": (0,),
    "transfership": (0,),
}


def _assignment_parts(masked: str) -> tuple[str, str] | None:
    match = re.search(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]+\])?\s*=(?!=)\s*([^;]+)",
        masked,
        re.IGNORECASE,
    )
    if not match:
        return None
    return match.group(1).casefold(), match.group(2).strip()


def _split_call_arguments(text: str, open_paren: int) -> tuple[list[str], int] | None:
    arguments: list[str] = []
    start = open_paren + 1
    depth = 1
    quote = ""
    escaped = False
    index = start
    while index < len(text):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                arguments.append(text[start:index].strip())
                return arguments, index + 1
        elif char == "," and depth == 1:
            arguments.append(text[start:index].strip())
            start = index + 1
        index += 1
    return None


def _node_parameters(nodes: Iterable[BlockParNode], prefix: str = ""):
    for node in nodes:
        node_path = f"{prefix}/{node.name}" if prefix else node.name
        for parameter in node.parameters:
            yield node_path, parameter.key, parameter.value
        yield from _node_parameters(node.children, node_path)
