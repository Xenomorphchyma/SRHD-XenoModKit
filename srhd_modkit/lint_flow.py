from __future__ import annotations

import re
from typing import Any

from .lint_core import (
    ASSIGN_ONE_RE,
    FUNCTION_HEADER_RE,
    FUNCTION_RE,
    IDENTIFIER_RE,
    WORLD_CALLS,
    FunctionBlock,
    RuntimeIssue,
    _brace_block_end,
    _call_arguments,
    _calls,
    _constant_int,
    _has_exit_guard,
    _has_turn_grace,
    _iter_code_containers,
    _iter_parsed_calls,
    _line_call_sites,
    _literal_string,
    _mask_non_code,
    _shared_tvars,
    _simple_identifier,
)
from .scripts import RsonProject


def _proven_bounded_self_recursion(block: FunctionBlock) -> bool:
    """Prove a narrow one-step base-case normalization used by old mods."""

    header = FUNCTION_HEADER_RE.match(_mask_non_code(block.lines[0])) if block.lines else None
    if not header:
        return False
    parameters = [value.strip().casefold() for value in header.group(2).split(",")]
    if not parameters or any(not IDENTIFIER_RE.fullmatch(value) for value in parameters):
        return False
    body = _mask_non_code(block.body_text)
    calls = _call_arguments(body, block.name)
    if not calls:
        return False

    guard_re = re.compile(
        r"\bif\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\+\s*"
        r"([A-Za-z_][A-Za-z0-9_]*)\s*==\s*0(?:\.0+)?\s*\)\s*\{",
        re.IGNORECASE,
    )
    guard = guard_re.search(body)
    if not guard:
        return False
    guarded_parameters = (guard.group(1).casefold(), guard.group(2).casefold())
    if any(value not in parameters for value in guarded_parameters):
        return False
    open_brace = body.find("{", guard.start())
    depth = 0
    close_brace = -1
    for index in range(open_brace, len(body)):
        if body[index] == "{":
            depth += 1
        elif body[index] == "}":
            depth -= 1
            if depth == 0:
                close_brace = index
                break
    if close_brace < 0:
        return False

    numeric = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
    parameter_indexes = [parameters.index(value) for value in guarded_parameters]
    for position, arguments in calls:
        if not (open_brace < position < close_brace) or len(arguments) != len(parameters):
            return False
        selected = [arguments[index] for index in parameter_indexes]
        if not all(numeric.fullmatch(value) for value in selected):
            return False
        if sum(float(value) for value in selected) == 0:
            return False
    return True


def _first_top_level_risky_line(lines: list[str], risky: set[str]) -> tuple[int, set[str]] | None:
    """Return the first executable Turn line that reaches world work."""
    in_function = False
    function_opened = False
    depth = 0
    for index, line in enumerate(lines):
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
        calls = {value.casefold() for value in _calls(line)}
        reached = calls & (WORLD_CALLS | risky)
        if reached:
            return index, reached
    return None


def _inline_readiness_barrier(
    lines: list[str],
    ready_vars: set[str],
    ready_turn_vars: set[str],
    before: int | None = None,
) -> bool:
    wrapped = ("<turn>", *lines)
    limit = len(wrapped) if before is None else before + 1
    guarded = any(_has_exit_guard(wrapped, variable, limit) for variable in ready_vars)
    if not guarded:
        return False
    return not ready_turn_vars or any(
        _has_turn_grace(wrapped, variable, limit) for variable in ready_turn_vars
    )


def _positive_turn_gate(
    item: dict[str, Any],
    ready_vars: set[str],
    ready_turn_vars: set[str],
) -> bool:
    """Prove that the true (Nom=0) branch is outside generation turn zero."""
    if str(item.get("Type", "")).casefold() != "tif":
        return False
    lines = item.get("Code")
    if not isinstance(lines, list):
        return False
    folded = _mask_non_code("\n".join(str(line) for line in lines)).casefold()
    if "||" in folded:
        return False
    generation_barriers = (
        r"curturn\s*\(\s*\)\s*>\s*0\b",
        r"curturn\s*\(\s*\)\s*>=\s*1\b",
        r"\b0\s*<\s*curturn\s*\(\s*\)",
        r"\b1\s*<=\s*curturn\s*\(\s*\)",
    )
    if any(re.search(pattern, folded) for pattern in generation_barriers):
        return True
    ready_proven = False
    for variable in ready_vars:
        wanted = re.escape(variable)
        positive_patterns = (
            rf"\b{wanted}\b\s*(?:&&|\)|$)",
            rf"\b{wanted}\b\s*(?:!=|>)\s*0\b",
            rf"\b{wanted}\b\s*==\s*1\b",
            rf"\b0\s*(?:!=|<)\s*{wanted}\b",
            rf"\b1\s*==\s*{wanted}\b",
        )
        if not re.search(rf"!\s*{wanted}\b", folded) and any(
            re.search(pattern, folded) for pattern in positive_patterns
        ):
            ready_proven = True
            break
    if not ready_proven:
        return False
    if not ready_turn_vars:
        return True
    for variable in ready_turn_vars:
        wanted = re.escape(variable)
        comparisons = (
            rf"curturn\s*\(\s*\)\s*>\s*{wanted}\b",
            rf"\b{wanted}\s*<\s*curturn\s*\(\s*\)",
        )
        if any(re.search(pattern, folded) for pattern in comparisons):
            return True
    return False


def _graph_guarded_turn_entries(
    project: RsonProject,
    ready_vars: set[str],
    ready_turn_vars: set[str],
) -> set[int]:
    """Return Turn objects reached exclusively through a proven readiness gate.

    The analysis tracks both guarded and unguarded reachability.  A merge is
    considered guarded only when no root-to-object path can arrive without the
    barrier, so adding an alternative direct link cannot accidentally suppress
    a runtime warning.
    """
    objects = {
        item["#"]: item
        for item in project.iter_objects()
        if isinstance(item.get("#"), int)
        and str(item.get("Code.Type", "")).casefold() == "turn"
    }
    if not objects:
        return set()

    outgoing: dict[int, list[tuple[int, int]]] = {object_id: [] for object_id in objects}
    incoming: dict[int, set[int]] = {object_id: set() for object_id in objects}
    links = project.data.get("Visual.Links", [])
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            begin = link.get("Begin")
            end = link.get("End")
            if begin not in objects or end not in objects:
                continue
            nom = link.get("Nom", 0)
            if not isinstance(nom, int) or isinstance(nom, bool):
                continue
            outgoing[begin].append((end, nom))
            incoming[end].add(begin)

    roots = {object_id for object_id in objects if not incoming[object_id]}
    entry_states: dict[int, set[bool]] = {object_id: set() for object_id in objects}
    pending: list[tuple[int, bool]] = [(object_id, False) for object_id in roots]
    seen: set[tuple[int, bool]] = set()
    while pending:
        object_id, guarded_on_entry = pending.pop()
        state = (object_id, guarded_on_entry)
        if state in seen:
            continue
        seen.add(state)
        entry_states[object_id].add(guarded_on_entry)
        item = objects[object_id]
        lines = item.get("Code")
        inline_guard = isinstance(lines, list) and _inline_readiness_barrier(
            [str(line) for line in lines], ready_vars, ready_turn_vars
        )
        guarded_after = guarded_on_entry or inline_guard
        positive_gate = _positive_turn_gate(item, ready_vars, ready_turn_vars)
        for child, nom in outgoing[object_id]:
            edge_guarded = guarded_after or (positive_gate and nom == 0)
            pending.append((child, edge_guarded))

    return {
        object_id
        for object_id, states in entry_states.items()
        if states == {True}
    }


def _answer_is_blocked(answer: str, blocked: set[str]) -> bool:
    """True when an ``AddDialogBlock`` entry hides this injected answer.

    ``TfRuinsTalk.AddChoice`` looks the answer text up in ``ScriptDialogBlocks``
    (a substring match, the same as ``FindTextOffsetW``) and drops the choice
    entirely when the entry's mode is >= 2.  The dialog named by ``AddDialogInject``
    is only called when that answer is picked, so a hidden answer never reaches it.
    """
    candidates = {answer.casefold()}
    if "~" in answer:
        candidates.add(answer.split("~", 1)[1].casefold())
    return any(block in candidate for block in blocked for candidate in candidates)


def _call_is_unconditional(text: str, position: int) -> bool:
    """Conservatively prove a call is not nested in an obvious branch.

    A block collected from a conditional path must not globally suppress a missing
    jump-target diagnostic: the condition may be false when the injection runs.
    Unknown control-flow is therefore treated as *not proven*.
    """
    line_start = text.rfind("\n", 0, position) + 1
    current = text[line_start:position]
    if re.search(r"\b(?:if|else|for|while|switch|case)\b", current, re.IGNORECASE):
        return False
    previous = text[:line_start].splitlines()
    for candidate in reversed(previous):
        stripped = candidate.strip()
        if not stripped:
            continue
        if re.search(r"\b(?:if|else|for|while|switch|case)\b", stripped, re.IGNORECASE):
            return False
        return True
    return True


def _dialog_graph_contexts(
    project: RsonProject,
) -> tuple[dict[int, set[str]], dict[int, set[int]], dict[str, dict[str, Any]]]:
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

    dialogs = {
        str(item.get("Name", "")).strip().casefold(): item
        for item in objects.values()
        if item.get("Type") == "TDialog" and str(item.get("Name", "")).strip()
    }
    contexts: dict[int, set[str]] = {object_id: set() for object_id in objects}
    for folded_name, dialog in dialogs.items():
        start = dialog.get("#")
        pending = [start]
        seen: set[int] = set()
        while pending:
            current = pending.pop()
            if current in seen or current not in objects:
                continue
            seen.add(current)
            contexts[current].add(folded_name)
            pending.extend(outgoing.get(current, ()))
    return contexts, outgoing, dialogs


def _lint_dialog_semantics(project: RsonProject) -> list[RuntimeIssue]:
    path = str(project.path) if project.path else None
    contexts, outgoing, dialogs = _dialog_graph_contexts(project)
    objects = {
        item["#"]: item
        for item in project.iter_objects()
        if isinstance(item.get("#"), int)
    }
    dmsg_numbers = {
        value
        for item in objects.values()
        if item.get("Type") == "TDialogMsg"
        and (value := _constant_int(str(item.get("DMsg.Num", "")))) is not None
    }
    amsg_numbers = {
        value
        for item in objects.values()
        if item.get("Type") == "TDialogAnswer"
        and (value := _constant_int(str(item.get("AMsg.Num", "")))) is not None
    }
    issues: list[RuntimeIssue] = []
    station_injected: set[str] = set()

    for container in _iter_code_containers(project):
        text = "\n".join(container.lines)
        # Answers hidden by an unconditional AddDialogBlock(mode >= 2) are dropped
        # before they can be picked. Keep this set local to the same code container:
        # a conditional or unrelated handler must never suppress another warning.
        blocked_answers: set[str] = set()
        for position, block_arguments, _end in _iter_parsed_calls(text, "AddDialogBlock"):
            if not block_arguments or (blocker := _literal_string(block_arguments[0])) is None:
                continue
            mode = _constant_int(block_arguments[1]) if len(block_arguments) > 1 else None
            if blocker and mode is not None and mode >= 2 and _call_is_unconditional(text, position):
                blocked_answers.add(blocker.casefold())
        context_id = container.object_id if container.object_id is not None else -1
        source_dialogs = contexts.get(context_id, set())
        for call, known_numbers in (("DChange", dmsg_numbers), ("DAdd", amsg_numbers)):
            for position, arguments, _end in _iter_parsed_calls(text, call):
                if not arguments or (number := _constant_int(arguments[0])) is None:
                    continue
                if number in known_numbers:
                    continue
                line_number = text.count("\n", 0, position) + 1
                issues.append(
                    RuntimeIssue(
                        "error",
                        "dialog-transition-number-missing",
                        f"{call}({number}) не соответствует ни одному глобальному {'DMsg.Num' if call == 'DChange' else 'AMsg.Num'}; RScript не переписывает эту константу после уплотнения номеров",
                        path,
                        f"{container.location}:{line_number}",
                        container.lines[line_number - 1].strip(),
                    )
                )

        for call, answer_index in (("AddDialogInject", 2), ("InjectAnswer", 1)):
            for position, arguments, _end in _iter_parsed_calls(text, call):
                if not arguments or (target := _literal_string(arguments[0])) is None:
                    continue
                folded_target = target.casefold()
                line_number = text.count("\n", 0, position) + 1
                if not folded_target:
                    # Empty target is the documented callback/attached-code
                    # form of InjectAnswer, not a missing named TDialog.
                    continue
                if ":" in target:
                    # The `Script:Dialog` form is resolved through FindScriptTemplateIndex
                    # to another script's template, which this project cannot see.
                    issues.append(
                        RuntimeIssue(
                            "info",
                            "dialog-inject-cross-script-unverified",
                            f"{call} ссылается на диалог другого скрипта {target}; локальная проверка цели невозможна",
                            path,
                            f"{container.location}:{line_number}",
                            container.lines[line_number - 1].strip(),
                        )
                    )
                    continue
                answer = (
                    _literal_string(arguments[answer_index])
                    if len(arguments) > answer_index
                    else None
                )
                if answer and _answer_is_blocked(answer, blocked_answers):
                    continue
                if folded_target not in dialogs:
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "dialog-inject-target-missing",
                            f"{call} ссылается на отсутствующий TDialog {target}",
                            path,
                            f"{container.location}:{line_number}",
                            container.lines[line_number - 1].strip(),
                        )
                    )
                    continue
                target_id = dialogs[folded_target].get("#")
                if not outgoing.get(target_id, set()):
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "dialog-inject-target-without-handler",
                            f"Целевой TDialog {target} не имеет достижимого обработчика в Visual.Links/Parent",
                            path,
                            f"{container.location}:{line_number}",
                            container.lines[line_number - 1].strip(),
                        )
                    )
                if call == "InjectAnswer" and folded_target in source_dialogs:
                    issues.append(
                        RuntimeIssue(
                            "info",
                            "dialog-inject-self-target",
                            f"InjectAnswer из ветви {target} снова направляет кнопку в тот же TDialog; это допустимо для динамического списка, но третий аргумент является GAnswerData, а не номером другого ответа. Проверьте, что self-target намеренный и handler действительно обрабатывает переданные данные",
                            path,
                            f"{container.location}:{line_number}",
                            container.lines[line_number - 1].strip(),
                        )
                    )
                if call == "AddDialogInject" and container.code_type == "dialogbegin":
                    folded_text = _mask_non_code(text).casefold()
                    if any(
                        marker in folded_text
                        for marker in (
                            "getshipplanet(player())",
                            "storageitems(",
                            "storageitemlocation(",
                            "getshipruins(player())",
                        )
                    ):
                        station_injected.add(folded_target)

    if station_injected:
        for container in _iter_code_containers(project):
            context_id = container.object_id if container.object_id is not None else -1
            source_dialogs = contexts.get(context_id, set())
            if not source_dialogs.intersection(station_injected):
                continue
            text = "\n".join(container.lines)
            for position, arguments, _end in _iter_parsed_calls(text, "DAnswer"):
                if not arguments:
                    continue
                if not re.match(r"\s*['\"]fastexit~", arguments[0], re.IGNORECASE):
                    continue
                line_number = text.count("\n", 0, position) + 1
                issues.append(
                    RuntimeIssue(
                        "warning",
                        "dialog-fastexit-on-station",
                        "Диалог, регистрируемый для планеты/станции, использует fastexit; в этом контексте команда не закрывает ветку надёжно. Используйте restart",
                        path,
                        f"{container.location}:{line_number}",
                        container.lines[line_number - 1].strip(),
                    )
                )
    return issues


def _lint_delayed_dialog_injection(project: RsonProject) -> list[RuntimeIssue]:
    """Flag UI injection gated only by state initialized in a later handler.

    This is deliberately informational: a delayed story dialog can be
    intentional, but a debug/control panel commonly becomes unavailable on
    the first visit when its persistent gate is set only by Turn code.
    """

    path = str(project.path) if project.path else None
    persistent = _shared_tvars(project)
    assigned_one_in: dict[str, set[str]] = {name: set() for name in persistent}
    containers = list(_iter_code_containers(project))
    for container in containers:
        code_type = container.code_type or container.field.casefold()
        text = _mask_non_code("\n".join(container.lines))
        for match in ASSIGN_ONE_RE.finditer(text):
            variable = match.group(1).casefold()
            if variable in assigned_one_in:
                assigned_one_in[variable].add(code_type)

    issues: list[RuntimeIssue] = []
    for container in containers:
        if container.code_type != "dialogbegin":
            continue
        for line_index, line in enumerate(container.lines):
            masked = _mask_non_code(line)
            injections = [
                position
                for position, call, _arguments in _line_call_sites(masked)
                if call == "adddialoginject"
            ]
            if not injections:
                continue
            guarded_by: set[str] = set()
            for index in range(0, line_index + 1):
                control = re.match(
                    r"\s*if\s*\(([^()]*)\)\s*(.*)$",
                    _mask_non_code(container.lines[index]),
                    re.IGNORECASE,
                )
                if control is None:
                    continue
                variable = _simple_identifier(control.group(1))
                if variable not in persistent:
                    continue
                remainder = control.group(2).strip()
                if index == line_index:
                    if any(position > control.end(1) for position in injections):
                        guarded_by.add(variable)
                elif remainder.startswith("{") and _brace_block_end(container.lines, index) >= line_index:
                    guarded_by.add(variable)
                elif not remainder:
                    next_statement = next(
                        (
                            candidate
                            for candidate in range(index + 1, line_index + 1)
                            if _mask_non_code(container.lines[candidate]).strip()
                        ),
                        -1,
                    )
                    if next_statement >= 0 and _mask_non_code(
                        container.lines[next_statement]
                    ).lstrip().startswith("{"):
                        if _brace_block_end(container.lines, next_statement) >= line_index:
                            guarded_by.add(variable)
                    elif next_statement == line_index:
                        guarded_by.add(variable)

            for variable in sorted(guarded_by):
                assignment_types = assigned_one_in.get(variable, set())
                if "dialogbegin" in assignment_types or "turn" not in assignment_types:
                    continue
                issues.append(
                    RuntimeIssue(
                        "info",
                        "runtime-dialog-inject-delayed-persistent-gate",
                        f"AddDialogInject защищён persistent-флагом {variable}, который устанавливается только в Turn-коде. На первом открытии интерфейса инъекция может отсутствовать или появиться на ход позже; проверьте, что задержка намеренна, либо отделите доступность UI от поздней игровой инициализации",
                        path,
                        f"{container.location}:{line_index + 1}",
                        line.strip(),
                    )
                )
    return issues
