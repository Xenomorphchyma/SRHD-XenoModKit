from __future__ import annotations

import re

from .lint_core import (
    _OBJECT_API_ARGUMENTS,
    _RSCRIPT_ARRAY_CALLS,
    FUNCTION_RE,
    VARIABLE_ASSIGN_RE,
    CodeContainer,
    FunctionBlock,
    RuntimeIssue,
    _array_allocation_sizes,
    _constant_int,
    _dialog_code_object_ids,
    _dialog_scoped_turn_objects,
    _function_parameters,
    _index_range,
    _iter_code_containers,
    _iter_parsed_calls,
    _local_declaration_names,
    _mask_non_code,
    _numeric_variable_bounds,
    _rscript_array_names,
    _shared_tvars,
    _simple_identifier,
    _statement_body_range,
)
from .rscript_api import RSCRIPT_RUNTIME_CALLS
from .scripts import RsonProject


def _global_initialization_lines(
    project: RsonProject,
    *,
    include_init: bool = True,
) -> list[tuple[int | None, int, str]]:
    result: list[tuple[int | None, int, str]] = []
    for item in project.iter_objects():
        code_type = str(item.get("Code.Type", "")).casefold()
        if code_type not in {"", "global", "init"}:
            continue
        if code_type == "init" and not include_init:
            continue
        if not code_type and str(item.get("Type", "")).casefold() != "top":
            continue
        lines = item.get("Code")
        if not isinstance(lines, list):
            continue
        in_function = False
        function_opened = False
        depth = 0
        for index, line in enumerate(lines, start=1):
            masked = _mask_non_code(line)
            if not in_function and FUNCTION_RE.match(masked):
                in_function = True
                function_opened = False
                depth = 0
            if in_function:
                if "{" in masked:
                    function_opened = True
                depth += masked.count("{") - masked.count("}")
                if function_opened and depth <= 0:
                    in_function = False
                continue
            result.append((item.get("#") if isinstance(item.get("#"), int) else None, index, line))
    return result
_IMPLICIT_RUNTIME_VARIABLES = {
    "ganswerdata",
    "result",
}


def _container_local_names(
    container: CodeContainer,
    functions: dict[str, FunctionBlock],
) -> set[str]:
    text = "\n".join(container.lines)
    names = _local_declaration_names(text)
    for block in functions.values():
        if block.object_id == container.object_id and block.field == container.field:
            names.update(_function_parameters(block))
    return names


def _lint_unregistered_tvar_assignments(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    """Reject assignments that look persistent but have no graph symbol.

    RScript accepts a bare assignment syntactically even when the identifier is
    neither a typed local nor a TVar.  The generated SCR then fails in the game
    with ``Not link var``.  Object names are also linkable symbols, so they are
    part of the project symbol table rather than guessed from naming prefixes.
    """

    shared = _shared_tvars(project)
    implicit_globals = {
        match.group(1).casefold()
        for _object_id, _line_number, line in _global_initialization_lines(project)
        for match in VARIABLE_ASSIGN_RE.finditer(_mask_non_code(line))
    }
    object_names = {
        str(item.get("Name", "")).strip().casefold()
        for item in project.iter_objects()
        if str(item.get("Name", "")).strip()
    }
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for container in _iter_code_containers(project):
        local = _container_local_names(container, functions)
        known = (
            shared
            | implicit_globals
            | object_names
            | local
            | _IMPLICIT_RUNTIME_VARIABLES
            | set(RSCRIPT_RUNTIME_CALLS)
        )
        reported: set[str] = set()
        for line_number, line in enumerate(container.lines, start=1):
            masked = _mask_non_code(line)
            imported = {
                match.group(1).casefold()
                for match in re.finditer(
                    r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*ImportedFunction\s*\(",
                    masked,
                    re.IGNORECASE,
                )
            }
            known.update(imported)
            for match in VARIABLE_ASSIGN_RE.finditer(masked):
                name = match.group(1).casefold()
                if name in known or name in reported:
                    continue
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-code-uses-unregistered-tvar",
                        f"Code присваивает {match.group(1)}, но граф не содержит TVar/именованный объект с таким Name и в текущем scope нет типизированной локальной переменной; текстовое присваивание не объявляет переменную сценария и приводит к Not link var",
                        path,
                        f"{container.location}:{line_number}",
                        line.strip(),
                    )
                )
                reported.add(name)
        text = "\n".join(container.lines)
        call_arguments = dict(_OBJECT_API_ARGUMENTS)
        call_arguments.update({name: (0,) for name in _RSCRIPT_ARRAY_CALLS})
        for call, indexes in call_arguments.items():
            for position, arguments, _end in _iter_parsed_calls(text, call):
                for index in indexes:
                    if index >= len(arguments):
                        continue
                    name = _simple_identifier(arguments[index])
                    if name is None or name in known or name in reported:
                        continue
                    line_number = text.count("\n", 0, position) + 1
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-code-uses-unregistered-tvar",
                            f"{call} читает {name}, но граф не содержит TVar/именованный объект с таким Name и в текущем scope нет типизированной локальной переменной; игра может завершить handler с Not link var :{name}",
                            path,
                            f"{container.location}:{line_number}",
                            container.lines[line_number - 1].strip(),
                        )
                    )
                    reported.add(name)
    return issues
_DIALOG_CONTROL_HEADER_RE = re.compile(
    r"^\s*(?:if|for|while|switch|else|do)\b|^\s*}\s*else\b",
    re.IGNORECASE,
)


def _dialog_control_ranges(lines: tuple[str, ...]) -> tuple[tuple[int, int], ...]:
    """Return conservative source ranges for control statements in a dialog handler.

    The eager-message rule must not treat an assignment in a conditional branch as a
    must-assignment for a later transition outside that branch.  This intentionally uses
    the existing statement-body parser and remains conservative for syntax it cannot
    classify; a false positive is preferable to hiding a real uninitialised caption.
    """

    ranges: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        if not _DIALOG_CONTROL_HEADER_RE.search(_mask_non_code(line)):
            continue
        body = _statement_body_range(lines, index)
        ranges.append((index, body[1] if body is not None else index))
    return tuple(ranges)


def _dialog_control_path(
    ranges: tuple[tuple[int, int], ...], line_index: int,
) -> frozenset[int]:
    """Identify enclosing control headers for one source line."""

    return frozenset(
        header
        for header, end in ranges
        if header <= line_index <= end
    )


def _dialog_must_assignments_before(
    lines: tuple[str, ...],
    text: str,
    position: int,
    assignment: re.Pattern[str],
) -> set[str]:
    """Collect assignments that dominate a transition on all syntactic paths.

    Assignments in a branch only prove a caption for transitions in that same branch (or a
    nested branch).  A branch assignment is deliberately not propagated to a transition
    after the branch, because RScript can execute the other path.  This is a lightweight
    must-analysis, not a claim to emulate the whole language control flow.
    """

    line_index = text.count("\n", 0, position)
    line_start = text.rfind("\n", 0, position) + 1
    before_on_line = position - line_start
    ranges = _dialog_control_ranges(lines)
    transition_path = _dialog_control_path(ranges, line_index)
    result: set[str] = set()
    for index, line in enumerate(lines):
        if index > line_index:
            break
        source = _mask_non_code(line)
        if index == line_index:
            source = source[:before_on_line]
        for match in assignment.finditer(source):
            assignment_path = _dialog_control_path(ranges, index)
            if assignment_path.issubset(transition_path):
                result.add(match.group(1).casefold())
    return result


def _lint_dialog_message_eager_expressions(project: RsonProject) -> list[RuntimeIssue]:
    """Check expressions evaluated from Msg before dialog action handlers."""

    path = str(project.path) if project.path else None
    sizes = {
        name: next(iter(values))
        for name, values in _array_allocation_sizes(project).items()
        if len(values) == 1 and next(iter(values)) > 0
    }
    bounds = _numeric_variable_bounds(project)
    shared = _shared_tvars(project)
    dialog_objects = _dialog_scoped_turn_objects(project)
    dialog_assignments: set[str] = set()
    transition_preassignments: dict[int, list[set[str]]] = {}
    assignment = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*[^;]+",
        re.IGNORECASE,
    )
    objects_by_id = {
        item["#"]: item for item in project.iter_objects() if isinstance(item.get("#"), int)
    }
    links = project.data.get("Visual.Links", [])
    outgoing: dict[int, set[int]] = {}
    incoming: dict[int, set[int]] = {}
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            begin, end = link.get("Begin"), link.get("End")
            if begin in objects_by_id and end in objects_by_id:
                outgoing.setdefault(begin, set()).add(end)
                incoming.setdefault(end, set()).add(begin)

    # A TDialogAnswer carries AMsg.Num, not DMsg.Num: it is not entered by DChange but shown as a
    # child of its parent message, so the parent's incoming transitions are the ones that prepare
    # its caption. The parent is the message whose code adds the answer, i.e. DAdd(<AMsg.Num>).
    answer_numbers = {
        item["#"]: str(item.get("AMsg.Num", "")).strip()
        for item in project.iter_objects()
        if str(item.get("Type", "")).casefold() == "tdialoganswer"
        and isinstance(item.get("#"), int)
    }
    answer_parents: dict[str, set[int]] = {}
    for object_id, item in objects_by_id.items():
        if str(item.get("Type", "")).casefold() != "tdialogmsg":
            continue
        number = _constant_int(str(item.get("DMsg.Num", "")))
        if number is None:
            continue
        for target in outgoing.get(object_id, set()) | {object_id}:
            code = objects_by_id.get(target, {}).get("Code")
            if not isinstance(code, list):
                continue
            for line in code:
                for _position, arguments, _end in _iter_parsed_calls(str(line), "DAdd"):
                    if not arguments:
                        continue
                    key = arguments[0].strip().strip("\"'")
                    if key:
                        answer_parents.setdefault(key, set()).add(number)

    # A node every link into which comes from an answer is a click handler: it runs when the player
    # picks that answer of the message showing it, so the captions are the ones prepared when that
    # message was built - the inherited set, not the node's own assignments.
    click_answers: dict[int, set[str]] = {}
    for object_id, sources in incoming.items():
        if sources and all(source in answer_numbers for source in sources):
            click_answers[object_id] = {answer_numbers[source] for source in sources}

    # A dialog's answers can be injected by the code of a message (InjectAnswer('<Dialog>', ...)).
    # That message is on screen while such an answer is clicked, so a handler of that dialog which
    # returns to it only re-displays the message whose text is already shown.
    injected_answer_source: dict[str, int] = {}
    for object_id, item in objects_by_id.items():
        if str(item.get("Type", "")).casefold() != "tdialogmsg":
            continue
        number = _constant_int(str(item.get("DMsg.Num", "")))
        if number is None:
            continue
        for target in outgoing.get(object_id, set()) | {object_id}:
            code = objects_by_id.get(target, {}).get("Code")
            if not isinstance(code, list):
                continue
            for line in code:
                for _position, arguments, _end in _iter_parsed_calls(str(line), "InjectAnswer"):
                    if not arguments:
                        continue
                    dialog_name = arguments[0].strip().strip("\"'")
                    if dialog_name:
                        injected_answer_source.setdefault(dialog_name, number)

    refresh_pairs: set[tuple[int, int]] = set()
    for object_id, item in objects_by_id.items():
        if str(item.get("Type", "")).casefold() != "tdialog":
            continue
        dialog_name = str(item.get("Name", "")).strip()
        source = injected_answer_source.get(dialog_name)
        if source is None:
            continue
        for target in outgoing.get(object_id, set()):
            refresh_pairs.add((target, source))

    containers = list(_iter_code_containers(project))
    dialog_containers = [
        container
        for container in containers
        if container.object_id in dialog_objects or container.code_type == "dialogbegin"
    ]
    for container in dialog_containers:
        for line in container.lines:
            dialog_assignments.update(
                match.group(1).casefold()
                for match in assignment.finditer(_mask_non_code(line))
            )
    for container in dialog_containers:
        if container.object_id in click_answers:
            continue
        text = "\n".join(container.lines)
        for position, arguments, _end in _iter_parsed_calls(text, "DChange"):
            if not arguments or (number := _constant_int(arguments[0])) is None:
                continue
            if (container.object_id, number) in refresh_pairs:
                continue
            # The message text is resolved when the dialog is built, so every assignment earlier in
            # this container has already happened - not only the statement right before the call.
            # A must-analysis is used here so a conditional assignment is not mistaken for a
            # guarantee on a path that skips the branch.
            transition_preassignments.setdefault(number, []).append(
                _dialog_must_assignments_before(container.lines, text, position, assignment)
            )
    for container in dialog_containers:
        answer_keys = click_answers.get(container.object_id)
        if not answer_keys:
            continue
        text = "\n".join(container.lines)
        for position, arguments, _end in _iter_parsed_calls(text, "DChange"):
            if not arguments or (number := _constant_int(arguments[0])) is None:
                continue
            # A click handler may prepare the caption itself as well - then that is the stronger
            # guarantee, and both sources are acceptable at this transition.
            prepared_here = _dialog_must_assignments_before(
                container.lines, text, position, assignment
            )
            parents_of_clicked = {
                parent
                for answer_key in answer_keys
                for parent in answer_parents.get(answer_key, set())
            }
            if number in parents_of_clicked:
                # The handler opens the message that is already on screen - a return/refresh, not a
                # new message. Its caption is the one being displayed, so nothing has to be prepared.
                continue
            inherited: set[str] = set()
            for parent in parents_of_clicked:
                for prepared in transition_preassignments.get(parent, []):
                    inherited |= prepared
            transition_preassignments.setdefault(number, []).append(prepared_here | inherited)

    template_expression = re.compile(r"<([^<>]+)>")
    indexed = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*([^]]+)\s*\]")
    issues: list[RuntimeIssue] = []
    reported: set[tuple[int | None, str, str]] = set()
    for item in project.iter_objects():
        if str(item.get("Type", "")).casefold() not in {"tdialogmsg", "tdialoganswer"}:
            continue
        message = item.get("Msg")
        if not isinstance(message, str) or "<" not in message:
            continue
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        location = f"object #{object_id} Msg" if object_id is not None else "dialog Msg"
        for placeholder in template_expression.finditer(message):
            expression = placeholder.group(1).strip()
            for match in indexed.finditer(expression):
                name = match.group(1).casefold()
                if name not in sizes:
                    continue
                key = (object_id, "array", f"{name}[{match.group(2)}]".casefold())
                if key in reported:
                    continue
                reported.add(key)
                index_bounds = _index_range(match.group(2), {}, bounds)
                if index_bounds is None:
                    issues.append(
                        RuntimeIssue(
                            "warning",
                            "runtime-dialog-msg-eager-array-index-unproven",
                            f"Поле Msg содержит раннее выражение {match.group(0)!r}, но диапазон индекса не доказан внутри 0..{sizes[name] - 1}. Поля сообщения вычисляются до связанного action-handler. До DChange подготовьте одну строковую переменную для Msg либо оставьте Msg пустым и сформируйте всю реплику одним DText после инициализации и guard",
                            path,
                            location,
                            placeholder.group(0),
                        )
                    )
                    continue
                low, high = index_bounds
                if low < 0 or high >= sizes[name]:
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-dialog-msg-eager-array-index",
                            f"Поле Msg заранее вычисляет {match.group(0)!r} с диапазоном индекса {low}..{high}, но {name}=newarray({sizes[name]}) допускает только 0..{sizes[name] - 1}. Связанный обработчик ещё не успел изменить индекс; игра может завершить вызов сообщения ошибкой массива. До DChange подготовьте одну строковую переменную для Msg либо оставьте Msg пустым и сформируйте всю реплику одним DText",
                            path,
                            location,
                            placeholder.group(0),
                        )
                    )

            simple = _simple_identifier(expression)
            if (
                simple is None
                or simple not in shared
                or simple not in dialog_assignments
            ):
                continue
            message_number = _constant_int(str(item.get("DMsg.Num", "")))
            if message_number is None:
                if str(item.get("Type", "")).casefold() != "tdialoganswer":
                    continue
                parents = answer_parents.get(str(item.get("AMsg.Num", "")).strip(), set())
                if not parents:
                    # Without a proven parent the rule is unsatisfiable: an answer is never entered
                    # by DChange, so its own number has no transitions at all.
                    continue
                transitions = [
                    names
                    for number in sorted(parents)
                    for names in transition_preassignments.get(number, [])
                ]
            else:
                transitions = transition_preassignments.get(message_number, [])
            if transitions and all(simple in names for names in transitions):
                continue
            key = (object_id, "scalar", simple)
            if key in reported:
                continue
            reported.add(key)
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-dialog-msg-eager-mutable-value",
                    f"Поле Msg подставляет изменяемую в диалоговых обработчиках переменную {simple} раньше этих обработчиков. Текст способен показать начальное или устаревшее значение. Рассчитайте строку до DChange либо оставьте Msg пустым и сформируйте всю реплику одним DText",
                    path,
                    location,
                    placeholder.group(0),
                )
            )
    return issues


def _lint_dialog_handler_dtext_overwrite(project: RsonProject) -> list[RuntimeIssue]:
    """Warn when a linked DText replaces an already populated dialog Msg."""

    path = str(project.path) if project.path else None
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

    containers = {
        container.object_id: container
        for container in _iter_code_containers(project)
        if container.object_id is not None
    }
    issues: list[RuntimeIssue] = []
    for object_id, item in objects.items():
        if str(item.get("Type", "")).casefold() != "tdialogmsg":
            continue
        message = item.get("Msg")
        if not isinstance(message, str) or not message.strip():
            continue
        for target_id in sorted(outgoing.get(object_id, ())):
            container = containers.get(target_id)
            if container is None:
                continue
            text = "\n".join(container.lines)
            call = next(_iter_parsed_calls(text, "DText"), None)
            if call is None:
                continue
            position, _arguments, end = call
            line_number = text.count("\n", 0, position) + 1
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-dialog-handler-dtext-overwrite",
                    f"TDialogMsg #{object_id} уже содержит Msg, а связанный handler #{target_id} вызывает DText. DText заменяет текущую реплику, а не дописывает её, поэтому начало текста и разметка/цвет из Msg могут исчезнуть. Сформируйте всю реплику одним Msg либо одним DText",
                    path,
                    f"{container.location}:{line_number}",
                    text[position:end],
                )
            )
    return issues


def _lint_dialog_persistent_arrays(project: RsonProject) -> list[RuntimeIssue]:
    """Block a proven RScript 4.10f compiler hang in dialog handlers."""

    persistent_arrays = _rscript_array_names(project) & _shared_tvars(project)
    if not persistent_arrays:
        return []
    tvar_ids = {
        str(item.get("Name", "")).casefold(): item.get("#")
        for item in project.iter_objects()
        if str(item.get("Type", "")).casefold() == "tvar"
        and str(item.get("Name", "")).strip()
        and isinstance(item.get("#"), int)
    }
    dialog_objects = _dialog_code_object_ids(project)
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    array_call = re.compile(
        rf"\b(?:{'|'.join(sorted(_RSCRIPT_ARRAY_CALLS))})\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)",
        re.IGNORECASE,
    )
    for container in _iter_code_containers(project):
        if container.object_id not in dialog_objects and container.code_type != "dialogbegin":
            continue
        reported: set[str] = set()
        for line_number, line in enumerate(container.lines, start=1):
            masked = _mask_non_code(line)
            names = {
                match.group(1).casefold()
                for match in array_call.finditer(masked)
            }
            names.update(
                match.group(1).casefold()
                for match in re.finditer(
                    r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[",
                    masked,
                )
            )
            for name in sorted(names & persistent_arrays):
                # Proven RScript 4.10f failure is a forward reference from a
                # dialog Top to a later dynamic TVar. Older arrays declared
                # before the handler are used successfully by shipped scripts.
                if (
                    container.object_id is None
                    or tvar_ids.get(name, -1) <= container.object_id
                ):
                    continue
                if name in reported:
                    continue
                issues.append(
                    RuntimeIssue(
                        "error",
                        "rscript-dialog-persistent-array",
                        f"Диалоговый code object #{container.object_id} обращается вперёд к persistent-массиву {name} (TVar #{tvar_ids.get(name)}); RScript 4.10f способен зависнуть без диагностической ошибки. Перенесите TVar перед обработчиком, синхронизируйте нужное состояние в scalar TVar или выполняйте обход массива только в обычном Turn-коде",
                        path,
                        f"{container.location}:{line_number}",
                        line.strip(),
                    )
                )
                reported.add(name)
    return issues
