from __future__ import annotations

import re
from typing import Mapping, Sequence

from .lint_core import (
    CodeContainer,
    FunctionBlock,
    RuntimeIssue,
    _call_arguments,
    _constant_int,
    _iter_code_containers,
    _iter_parsed_calls,
    _leading_if_condition,
    _line_call_sites,
    _literal_string,
    _mask_non_code,
    _range_has_unconditional_exit,
    _reachable_object_ids,
    _runtime_analysis_blocks,
    _runtime_object_graph,
    _simple_identifier,
    _statement_body_range,
)
from .scripts import RsonProject


def _constant_ether_id(expression: str) -> str | None:
    literal = _literal_string(expression)
    if literal is not None:
        return f"str:{literal.casefold()}"
    number = _constant_int(expression)
    return f"int:{number}" if number is not None else None


def _lint_ether_semantics(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    for block in _runtime_analysis_blocks(project, functions).values():
        text = block.text
        events: list[tuple[int, str, list[str]]] = []
        for call in ("Ether", "EtherDelete"):
            events.extend(
                (position, call, arguments)
                for position, arguments, _end in _iter_parsed_calls(text, call)
            )
        shown: set[str] = set()
        deleted: set[str] = set()
        reported: set[str] = set()
        for position, call, arguments in sorted(events):
            line_number = text.count("\n", 0, position) + block.start_line
            if call == "Ether" and len(arguments) >= 2:
                message_type = _constant_int(arguments[0])
                ether_id = _constant_ether_id(arguments[1])
                if message_type == 8:
                    issues.append(
                        RuntimeIssue(
                            "info",
                            "runtime-ether-message-type",
                            "Ether type 8 — это mp_ShipMinus (значок поломки/гаечный ключ), а не общий сигнал; для общего сообщения обычно используется mp_Galaxy/0",
                            path,
                            f"{block.location} line {line_number}",
                            block.lines[max(0, line_number - block.start_line)].strip(),
                        )
                    )
                if ether_id is not None and ether_id in deleted and ether_id not in reported:
                    issues.append(
                        RuntimeIssue(
                            "warning",
                            "runtime-ether-id-reuse-after-delete",
                            "EtherDelete скрывает уведомление, но не освобождает его уникальный ID; повторный Ether с тем же константным ID будет молча проигнорирован. Используйте новый монотонный ID",
                            path,
                            f"{block.location} line {line_number}",
                            block.lines[max(0, line_number - block.start_line)].strip(),
                        )
                    )
                    reported.add(ether_id)
                if ether_id is not None:
                    shown.add(ether_id)
            elif call == "EtherDelete" and arguments:
                ether_id = _constant_ether_id(arguments[0])
                if ether_id is not None and ether_id in shown:
                    deleted.add(ether_id)
    return issues


def _lint_warrior_home_release(
    project: RsonProject,
    functions: dict[str, FunctionBlock],
) -> list[RuntimeIssue]:
    path = str(project.path) if project.path else None
    issues: list[RuntimeIssue] = []
    purchase = re.compile(
        r"(?:\b(?:int|dword|unknown)\s+)?\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*BuyWarrior\s*\(([^)]*)\)",
        re.IGNORECASE,
    )
    for block in _runtime_analysis_blocks(project, functions).values():
        bought: dict[str, tuple[str, int]] = {}
        home_changed: set[str] = set()
        for offset, line in enumerate(block.lines, start=0):
            masked = _mask_non_code(line)
            for match in purchase.finditer(masked):
                bought[match.group(1).casefold()] = (match.group(2).strip(), offset)
            for _position, arguments in _call_arguments(masked, "ShipStatistic"):
                if len(arguments) >= 2 and _constant_int(arguments[1]) == 10:
                    if (ship := _simple_identifier(arguments[0])) is not None:
                        home_changed.add(ship)
            for call in ("ShipOut", "ShipFreeFlight"):
                for _position, arguments in _call_arguments(masked, call):
                    if not arguments or (ship := _simple_identifier(arguments[0])) not in bought:
                        continue
                    if ship in home_changed:
                        continue
                    home, _bought_offset = bought[ship]
                    issues.append(
                        RuntimeIssue(
                            "info",
                            "runtime-warrior-home-unchanged",
                            f"Корабль {ship}, созданный BuyWarrior({home}), освобождается через {call} без ShipStatistic({ship}, 10, new_planet); его ванильная FHomePlanet останется исходной. Это допустимо, если поведение намеренно",
                            path,
                            f"{block.location} line {block.start_line + offset}",
                            line.strip(),
                        )
                    )
                    bought.pop(ship, None)
    return issues


def _compact_expression(value: str) -> str:
    return re.sub(r"\s+", "", _mask_non_code(value)).casefold()


def _condition_proves_player(condition: str, *, equal: bool) -> bool:
    folded = _compact_expression(condition)
    if equal:
        return folded in {
            "curship==player()",
            "player()==curship",
            "isplayer(curship)",
        }
    if "||" in folded:
        return False
    return (
        "curship!=player()" in folded
        or "player()!=curship" in folded
        or folded == "!isplayer(curship)"
    )


def _player_is_excluded_before(
    lines: tuple[str, ...],
    line_index: int,
) -> bool:
    """Prove that a CurShip mutation cannot execute for Player()."""

    current = _leading_if_condition(lines[line_index])
    if current is not None and _condition_proves_player(current[0], equal=False):
        return True

    for header in range(0, line_index + 1):
        parsed = _leading_if_condition(lines[header])
        if parsed is None:
            continue
        condition, close = parsed
        body = _statement_body_range(lines, header)
        if _condition_proves_player(condition, equal=False):
            if header == line_index and _mask_non_code(lines[header])[close + 1 :].strip():
                return True
            if body is not None and body[0] <= line_index <= body[1]:
                return True
        if not _condition_proves_player(condition, equal=True):
            continue
        same_line_tail = _mask_non_code(lines[header])[close + 1 :]
        same_line_exit = bool(
            re.search(r"\b(?:exit|return)\s*;", same_line_tail, re.IGNORECASE)
        )
        if same_line_exit and header < line_index:
            return True
        if body is not None and body[1] < line_index and _range_has_unconditional_exit(
            lines, body[0], body[1]
        ):
            return True
    return False
_CURSHIP_MUTATOR_MIN_ARGS = {
    "shipowner": 2,
    "shipstanding": 2,
    "shipcustomfaction": 2,
    "notargettoship": 2,
    "shipsetbad": 2,
    "chameleon": 2,
    "setname": 2,
    "shipjointoscript": 2,
    "shipout": 1,
    "shipfreeflight": 1,
}


def _is_curship_mutator(call: str, arguments: Sequence[str]) -> bool:
    if not arguments or _simple_identifier(arguments[0]) != "curship":
        return False
    minimum = _CURSHIP_MUTATOR_MIN_ARGS.get(call)
    if minimum is not None:
        return len(arguments) >= minimum
    return call.startswith("order")


def _state_runtime_containers(
    project: RsonProject,
    state_id: int,
    outgoing: Mapping[int, set[int]],
) -> tuple[CodeContainer, ...]:
    reachable = _reachable_object_ids((state_id,), outgoing)
    return tuple(
        container
        for container in _iter_code_containers(project)
        if container.object_id in reachable
    )


def _lint_shared_state_mutates_player(project: RsonProject) -> list[RuntimeIssue]:
    """Find shared player/NPC TState paths that mutate unqualified CurShip."""

    path = str(project.path) if project.path else None
    objects, outgoing = _runtime_object_graph(project)
    player_groups = {
        object_id
        for object_id, item in objects.items()
        if str(item.get("Type", "")).casefold() == "tgroup"
        and item.get("AddPlayer") is True
    }
    npc_groups = {
        object_id
        for object_id, item in objects.items()
        if str(item.get("Type", "")).casefold() == "tgroup"
        and item.get("AddPlayer") is not True
    }
    if not player_groups or not npc_groups:
        return []
    state_ids = {
        object_id
        for object_id, item in objects.items()
        if str(item.get("Type", "")).casefold() == "tstate"
    }
    player_states = _reachable_object_ids(player_groups, outgoing) & state_ids
    npc_states = _reachable_object_ids(npc_groups, outgoing) & state_ids

    issues: list[RuntimeIssue] = []
    for state_id in sorted(player_states & npc_states):
        mutations: list[tuple[CodeContainer, int, str, str]] = []
        for container in _state_runtime_containers(project, state_id, outgoing):
            for line_index, line in enumerate(container.lines):
                for _position, call, arguments in _line_call_sites(_mask_non_code(line)):
                    if not _is_curship_mutator(call, arguments):
                        continue
                    if _player_is_excluded_before(container.lines, line_index):
                        continue
                    mutations.append((container, line_index, call, line.strip()))
        if not mutations:
            continue
        container, line_index, _call, evidence = mutations[0]
        state_name = str(objects[state_id].get("Name", f"#{state_id}"))
        calls = ", ".join(sorted({call for _container, _line, call, _evidence in mutations}))
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-shared-state-mutates-player",
                f"TState {state_name} достижим и от AddPlayer=true, и от NPC-группы, "
                f"но его runtime-ветка изменяет неразделённый CurShip через {calls}. "
                "Для RuntimePlayer это сам игрок: добавьте доминирующий "
                "CurShip == Player() exit либо выполняйте мутации только внутри "
                "CurShip != Player()",
                path,
                f"{container.location}:{line_index + 1}",
                evidence,
            )
        )
    return issues


def _shipbad_condition_proves_change(condition: str, new_value: str) -> bool:
    folded = _compact_expression(condition)
    if "||" in folded:
        return False
    new = _compact_expression(new_value)
    bad = r"shipgetbad\(curship\)"
    if re.search(rf"{bad}!={re.escape(new)}(?:\b|$)", folded):
        return True
    if new == "0":
        return bool(
            re.fullmatch(bad, folded)
            or re.search(rf"{bad}(?:!=|>)0(?:\b|$)", folded)
            or re.search(rf"0(?:!=|<){bad}", folded)
        )
    return bool(
        re.fullmatch(rf"!{bad}", folded)
        or re.search(rf"{bad}==0(?:\b|$)", folded)
        or re.search(rf"0=={bad}", folded)
    )


def _shipbad_write_is_change_guarded(
    lines: tuple[str, ...],
    line_index: int,
    new_value: str,
) -> bool:
    current = _leading_if_condition(lines[line_index])
    if current is not None and _shipbad_condition_proves_change(current[0], new_value):
        return True
    for header in range(0, line_index):
        parsed = _leading_if_condition(lines[header])
        if parsed is None or not _shipbad_condition_proves_change(parsed[0], new_value):
            continue
        body = _statement_body_range(lines, header)
        if body is not None and body[0] <= line_index <= body[1]:
            return True
    return False


def _lint_state_unconditional_shipbad_write(project: RsonProject) -> list[RuntimeIssue]:
    """Warn about target writes that may retrigger the same recurring state."""

    path = str(project.path) if project.path else None
    objects, outgoing = _runtime_object_graph(project)
    state_ids = {
        object_id
        for object_id, item in objects.items()
        if str(item.get("Type", "")).casefold() == "tstate"
    }
    issues: list[RuntimeIssue] = []
    reported: set[tuple[int, int | None, int]] = set()
    for state_id in sorted(state_ids):
        containers = _state_runtime_containers(project, state_id, outgoing)
        state_text = _mask_non_code(
            "\n".join(line for container in containers for line in container.lines)
        ).casefold()
        amplified = "starships(" in state_text or "relationtoranger(" in state_text
        for container in containers:
            for line_index, line in enumerate(container.lines):
                for _position, call, arguments in _line_call_sites(_mask_non_code(line)):
                    if (
                        call != "shipsetbad"
                        or len(arguments) < 2
                        or _simple_identifier(arguments[0]) != "curship"
                        or _shipbad_write_is_change_guarded(
                            container.lines, line_index, arguments[1]
                        )
                    ):
                        continue
                    key = (state_id, container.object_id, line_index)
                    if key in reported:
                        continue
                    reported.add(key)
                    state_name = str(objects[state_id].get("Name", f"#{state_id}"))
                    amplification = (
                        " В этой же ветке есть обход StarShips/отношений, поэтому "
                        "повторный вход дополнительно умножает стоимость."
                        if amplified
                        else ""
                    )
                    issues.append(
                        RuntimeIssue(
                            "warning",
                            "runtime-state-unconditional-shipbad-write",
                            f"TState {state_name} записывает ShipSetBad(CurShip, ...) "
                            "без доказательства, что цель действительно меняется. "
                            "Код состояния может исполняться несколько раз за ход, "
                            "а запись цели способна назначить новый проход AI; "
                            "сначала сравните ShipGetBad(CurShip) с новым значением."
                            + amplification,
                            path,
                            f"{container.location}:{line_index + 1}",
                            line.strip(),
                        )
                    )
    return issues
