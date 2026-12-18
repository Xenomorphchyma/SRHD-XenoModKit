from __future__ import annotations

import re
from pathlib import Path
from typing import Sequence

from .blockpar import BlockParDocument
from .lint_arrays import (
    _lint_array_initialization_paths,
    _lint_duplicate_local_declarations,
    _lint_fixed_array_contracts,
    _lint_persistent_array_dimension_drift,
    _lint_rscript_arrays,
)
from .lint_core import (
    ASSIGN_ONE_RE as ASSIGN_ONE_RE,
)
from .lint_core import (
    ASSIGN_TURN_RE as ASSIGN_TURN_RE,
)
from .lint_core import (
    ASSIGN_ZERO_RE as ASSIGN_ZERO_RE,
)
from .lint_core import (
    CALL_RE as CALL_RE,
)
from .lint_core import (
    CONTROL_CALLS as CONTROL_CALLS,
)
from .lint_core import (
    FUNCTION_HEADER_RE as FUNCTION_HEADER_RE,
)
from .lint_core import (
    FUNCTION_RE as FUNCTION_RE,
)
from .lint_core import (
    IDENTIFIER_RE as IDENTIFIER_RE,
)
from .lint_core import (
    STARTUP_BOOTSTRAP_CALLS as STARTUP_BOOTSTRAP_CALLS,
)
from .lint_core import (
    VARIABLE_ASSIGN_RE as VARIABLE_ASSIGN_RE,
)
from .lint_core import (
    VARIABLE_DECL_RE as VARIABLE_DECL_RE,
)
from .lint_core import (
    WORLD_CALLS as WORLD_CALLS,
)
from .lint_core import (
    CodeContainer as CodeContainer,
)
from .lint_core import (
    CustomFactionUse as CustomFactionUse,
)
from .lint_core import (
    FunctionBlock as FunctionBlock,
)
from .lint_core import (
    ImportedFunctionReference as ImportedFunctionReference,
)
from .lint_core import (
    ImportedFunctionReport as ImportedFunctionReport,
)
from .lint_core import (
    LiteralCTReference as LiteralCTReference,
)
from .lint_core import (
    RuntimeIssue as RuntimeIssue,
)
from .lint_core import (
    _call_graph,
    _calls,
    _dialog_scoped_turn_objects,
    _extract_functions,
    _has_exit_guard,
    _has_turn_grace,
    _iter_code_containers,
    _lint_cross_block_calls,
    _lint_unavailable_engine_calls,
    _mask_non_code,
    _reachable,
)
from .lint_core import (
    literal_custom_faction_uses as literal_custom_faction_uses,
)
from .lint_dialogs import (
    _global_initialization_lines,
    _lint_dialog_handler_dtext_overwrite,
    _lint_dialog_message_eager_expressions,
    _lint_dialog_persistent_arrays,
    _lint_unregistered_tvar_assignments,
)
from .lint_flow import (
    _first_top_level_risky_line,
    _graph_guarded_turn_entries,
    _lint_delayed_dialog_injection,
    _lint_dialog_semantics,
    _proven_bounded_self_recursion,
)
from .lint_handles import (
    _lint_apostrophes_in_line_comments,
    _lint_nullable_handle_dereferences,
    _lint_object_api_behind_boolean_guard,
    _lint_unresolved_user_functions,
    _nonnull_predicate_summaries,
)
from .lint_imports import (
    lint_imported_functions as lint_imported_functions,
)
from .lint_metadata import (
    compare_storage_schemas as compare_storage_schemas,
)
from .lint_metadata import (
    dialog_semantic_map as dialog_semantic_map,
)
from .lint_metadata import (
    has_onstart_script_run as has_onstart_script_run,
)
from .lint_metadata import (
    lint_literal_ct_keys as lint_literal_ct_keys,
)
from .lint_metadata import (
    lint_main_runtime as lint_main_runtime,
)
from .lint_metadata import (
    lint_module_runtime as lint_module_runtime,
)
from .lint_metadata import (
    literal_ct_references as literal_ct_references,
)
from .lint_metadata import (
    script_launch_mode as script_launch_mode,
)
from .lint_ownership import (
    _lint_nested_localization_wrappers,
    _lint_shipowner_class_discriminator_mismatch,
)
from .lint_persistence import (
    _lint_persistent_array_migrations,
    _lint_persistent_item_handles,
    _lint_persistent_world_object_handles,
    _ship_effect_summaries,
)
from .lint_reentry import (
    _lint_orphan_turn_duplicates,
    _lint_synchronous_runtime_reentry,
)
from .lint_registry import (
    _lint_batch_ship_spawn_reentry,
    _lint_fresh_ship_script_data_cross_transition,
)
from .lint_resources import (
    lint_custom_faction_resources as lint_custom_faction_resources,
)
from .lint_resources import (
    lint_quest_item_images as lint_quest_item_images,
)
from .lint_scripts import (
    _lint_id_to_ship_guards,
    _lint_linked_empty_runtime_code,
    _lint_rndobject_anchor_types,
    _lint_runtime_cross_block_variables,
    _lint_shipjoin_guarded_by_script_membership,
    _lint_suppressed_shipjoin_state,
)
from .lint_ships import (
    _lint_cleanup_without_turn_gate,
    _lint_group_shipout_iteration,
    _lint_landed_shipout_after_mutation,
    _lint_order_rewrite_before_hyperspace_guard,
    _lint_post_group_mutation_dereference,
    _lint_shipgetbad_opaque_dereferences,
    _lint_shipistakeoff_on_starships_member,
    _lint_shipstar_on_unplaced_ship,
    _lint_stale_shipgetbad_follow,
)
from .lint_state import (
    _lint_ether_semantics,
    _lint_shared_state_mutates_player,
    _lint_state_unconditional_shipbad_write,
    _lint_warrior_home_release,
)
from .lint_transit import (
    _lint_repeated_detached_item_free,
    _lint_shippicksitem_forced_transfer,
    _lint_transitional_ship_data_access,
)
from .lint_turns import (
    _find_recursion_cycles,
    _first_risky_line,
    _lint_hot_world_complexity,
    _risky_functions,
    _runtime_loop_depths,
)
from .native_loader import (
    NativeScriptFunctionInfo,
    discover_native_script_functions,
)
from .rscript_api import RSCRIPT_RUNTIME_CALLS
from .scripts import RsonProject


def lint_rson_runtime(
    project: RsonProject,
    *,
    main_documents: Sequence[BlockParDocument] | None = None,
    check_custom_factions: bool = True,
    native_root: str | Path | None = None,
    launch_mode: str | None = None,
) -> list[RuntimeIssue]:
    path = str(project.path) if project.path else None
    functions, issues = _extract_functions(project)
    native_functions: dict[str, NativeScriptFunctionInfo] = {}
    if native_root is not None:
        wanted = {
            call
            for container in _iter_code_containers(project)
            for call in _calls("\n".join(container.lines))
            if call.casefold() not in RSCRIPT_RUNTIME_CALLS
        }
        native_functions, native_discovery_issues = discover_native_script_functions(
            native_root,
            wanted=wanted,
        )
        issues.extend(
            RuntimeIssue(
                item.severity,
                item.code,
                item.message,
                item.path,
                evidence="native-loader-script-api",
            )
            for item in native_discovery_issues
        )
        called = {call.casefold() for call in wanted}
        for folded, info in native_functions.items():
            if folded not in called or info.verified:
                continue
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-native-loader-function-unverified",
                    f"Вызов {info.name} найден в DLL {info.dll.name if info.dll else info.source}, но его регистрация в RScript подтверждается только встроенным именем. Это не штатный API: выпуск зависит от включённого XenoNativeLoader и успешной инициализации плагина",
                    path,
                    evidence=info.source,
                )
            )
    nonnull_predicates = _nonnull_predicate_summaries(functions)
    issues.extend(_lint_apostrophes_in_line_comments(project))
    issues.extend(_lint_unregistered_tvar_assignments(project, functions))
    issues.extend(_lint_cross_block_calls(project, functions))
    issues.extend(_lint_unavailable_engine_calls(project, functions))
    issues.extend(_lint_unresolved_user_functions(project, functions, native_functions))
    issues.extend(
        _lint_object_api_behind_boolean_guard(project, functions, nonnull_predicates)
    )
    issues.extend(
        _lint_nullable_handle_dereferences(project, functions, nonnull_predicates)
    )
    issues.extend(_lint_duplicate_local_declarations(project))
    issues.extend(_lint_nested_localization_wrappers(project))
    if check_custom_factions:
        issues.extend(lint_custom_faction_resources((project,), main_documents))
    issues.extend(_lint_rscript_arrays(project))
    issues.extend(_lint_array_initialization_paths(project))
    issues.extend(_lint_fixed_array_contracts(project))
    issues.extend(_lint_persistent_array_dimension_drift(project))
    issues.extend(_lint_dialog_message_eager_expressions(project))
    issues.extend(_lint_dialog_handler_dtext_overwrite(project))
    issues.extend(_lint_dialog_persistent_arrays(project))
    issues.extend(_lint_persistent_array_migrations(project))
    issues.extend(_lint_dialog_semantics(project))
    issues.extend(_lint_delayed_dialog_injection(project))
    issues.extend(_lint_rndobject_anchor_types(project, functions))
    issues.extend(_lint_id_to_ship_guards(project, functions))
    issues.extend(_lint_suppressed_shipjoin_state(project, functions))
    issues.extend(_lint_shipjoin_guarded_by_script_membership(project, functions))
    issues.extend(_lint_shipowner_class_discriminator_mismatch(project, functions))
    issues.extend(_lint_runtime_cross_block_variables(project))
    issues.extend(_lint_linked_empty_runtime_code(project))
    issues.extend(_lint_persistent_item_handles(project, functions))
    issues.extend(_lint_persistent_world_object_handles(project, functions))
    issues.extend(_lint_shipstar_on_unplaced_ship(project, functions))
    issues.extend(_lint_shipistakeoff_on_starships_member(project, functions))
    issues.extend(_lint_shipgetbad_opaque_dereferences(project, functions))
    ship_effects = _ship_effect_summaries(functions)
    issues.extend(_lint_repeated_detached_item_free(project, functions))
    issues.extend(_lint_shippicksitem_forced_transfer(project, functions))
    issues.extend(_lint_order_rewrite_before_hyperspace_guard(project, functions))
    issues.extend(_lint_transitional_ship_data_access(project, functions))
    issues.extend(_lint_post_group_mutation_dereference(project, functions, ship_effects))
    issues.extend(_lint_cleanup_without_turn_gate(project, functions, ship_effects))
    issues.extend(_lint_stale_shipgetbad_follow(project, functions))
    issues.extend(_lint_landed_shipout_after_mutation(project, functions, ship_effects))
    issues.extend(_lint_group_shipout_iteration(project, functions, ship_effects))
    issues.extend(_lint_ether_semantics(project, functions))
    issues.extend(_lint_warrior_home_release(project, functions))
    issues.extend(_lint_shared_state_mutates_player(project))
    issues.extend(_lint_state_unconditional_shipbad_write(project))
    issues.extend(_lint_batch_ship_spawn_reentry(project, functions))
    issues.extend(_lint_fresh_ship_script_data_cross_transition(project, functions))
    issues.extend(_lint_synchronous_runtime_reentry(project, functions))
    issues.extend(_lint_orphan_turn_duplicates(project))
    graph = _call_graph(functions)
    risky = _risky_functions(functions, graph)

    global_initialization = _global_initialization_lines(project)
    initialization_text = "\n".join(line for _object_id, _line_number, line in global_initialization)
    initialized_zero = {
        match.group(1).casefold()
        for match in ASSIGN_ZERO_RE.finditer(_mask_non_code(initialization_text))
    }

    entering_handlers: set[str] = set()
    entering_inline: list[str] = []
    for item in project.iter_objects():
        if item.get("Type") != "TState" or "t_OnEnteringForm" not in project.state_events(item.get("#")):
            continue
        code = item.get("OnActCode", "")
        if isinstance(code, str):
            handler = re.sub(r"^\s*\[[^\n]*\|\]\s*", "", code)
            entering_inline.append(handler)
            entering_handlers.update(call.casefold() for call in _calls(handler) if call.casefold() in functions)
    entering_reachable = _reachable(entering_handlers, graph)
    entering_text = "\n".join(entering_inline + [functions[name].body_text for name in sorted(entering_reachable)])
    ready_vars = initialized_zero & {
        match.group(1).casefold() for match in ASSIGN_ONE_RE.finditer(_mask_non_code(entering_text))
    }
    ready_turn_vars = initialized_zero & {
        match.group(1).casefold() for match in ASSIGN_TURN_RE.finditer(_mask_non_code(entering_text))
    }

    graph_guarded_turn_entries = _graph_guarded_turn_entries(project, ready_vars, ready_turn_vars)
    dialog_scoped_turns = _dialog_scoped_turn_objects(project)

    for variable in sorted(ready_vars):
        assignment = re.compile(rf"\b{re.escape(variable)}\s*=\s*1\s*;", re.IGNORECASE)
        for name in sorted(entering_reachable):
            block = functions[name]
            setter_line = next(
                (index for index, line in enumerate(block.lines[1:], start=1) if assignment.search(_mask_non_code(line))),
                None,
            )
            if setter_line is None:
                continue
            first_risk = _first_risky_line(block, risky)
            if first_risk is None or first_risk <= setter_line:
                continue
            armed_prefix = _mask_non_code("\n".join(block.lines[setter_line:first_risk])).casefold()
            if not re.search(r"\bexit\b", armed_prefix):
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-first-ui-event-work",
                        f"Обработчик {block.name} открывает флаг {variable}, но не завершает первый UI-вызов до доступа к миру",
                        path,
                        block.location,
                        block.lines[first_risk].strip(),
                    )
                )

    turn_starts: set[str] = set()
    turn_function_guard_starts: set[str] = set()
    inline_direct_world = False
    for item in project.iter_objects():
        if str(item.get("Code.Type", "")).casefold() != "turn":
            continue
        object_id = item.get("#") if isinstance(item.get("#"), int) else None
        if object_id in dialog_scoped_turns:
            continue
        lines = item.get("Code")
        if not isinstance(lines, list):
            continue
        text = "\n".join(lines)
        calls = {call.casefold() for call in _calls(text)}
        custom = calls & set(functions)
        turn_starts.update(custom)
        # A template/world-launched script is entered after the game UI exists;
        # startup-only readiness diagnostics would be false positives here.  Keep
        # the conservative behaviour for unknown/standalone projects and retain
        # all non-readiness runtime checks below.
        if launch_mode == "world":
            continue
        first_top_risk = _first_top_level_risky_line([str(line) for line in lines], risky)
        if first_top_risk is None:
            continue
        risk_index, reached = first_top_risk
        wrapped_lines = ("<turn>", *(str(line) for line in lines))
        before = risk_index + 1
        guarded_by = [variable for variable in ready_vars if _has_exit_guard(wrapped_lines, variable, before)]
        if object_id in graph_guarded_turn_entries:
            continue
        if guarded_by:
            if ready_turn_vars and not any(
                _has_turn_grace(wrapped_lines, variable, before) for variable in ready_turn_vars
            ):
                issues.append(
                    RuntimeIssue(
                        "warning",
                        "runtime-no-post-ui-turn-grace",
                        "Пошаговый Top защищён флагом UI, но не пропускает ход, на котором флаг был установлен",
                        path,
                        f"object #{item.get('#')} Code",
                    )
                )
            continue

        risky_custom = reached & risky
        turn_function_guard_starts.update(risky_custom)
        if reached & WORLD_CALLS:
            inline_direct_world = True
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-turn-direct-world-access",
                    "Пошаговый объект обращается к миру напрямую до доказанного раннего exit по флагу готовности UI",
                    path,
                    f"object #{item.get('#')} Code",
                    str(lines[risk_index]).strip(),
                )
            )

    for name in sorted(turn_function_guard_starts):
        if name not in risky:
            continue
        block = functions[name]
        first_risk = _first_risky_line(block, risky)
        if first_risk is None:
            continue
        guarded_by = [variable for variable in ready_vars if _has_exit_guard(block.lines, variable, first_risk)]
        if not guarded_by:
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-turn-before-ui",
                    f"Пошаговая функция {block.name} достигает Player/Shop/Galaxy до раннего exit, связанного с t_OnEnteringForm",
                    path,
                    block.location,
                    block.lines[first_risk].strip(),
                )
            )
        elif ready_turn_vars and not any(
            _has_turn_grace(block.lines, variable, first_risk) for variable in ready_turn_vars
        ):
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-no-post-ui-turn-grace",
                    f"{block.name} защищена флагом UI, но не пропускает ход, на котором флаг был установлен",
                    path,
                    block.location,
                )
            )

    runtime_starts = turn_starts | entering_handlers
    for cycle in _find_recursion_cycles(graph, runtime_starts):
        if len(cycle) == 1 and _proven_bounded_self_recursion(functions[cycle[0]]):
            continue
        label = " -> ".join(functions[name].name for name in cycle) + f" -> {functions[cycle[0]].name}"
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-recursion-cycle",
                f"Из runtime-точки достижим цикл вызовов: {label}",
                path,
                functions[cycle[0]].location,
            )
        )

    reachable_runtime = _reachable(runtime_starts, graph)
    issues.extend(
        _lint_hot_world_complexity(
            project,
            functions,
        )
    )
    loop_depths = _runtime_loop_depths(turn_starts, graph, functions)
    for name, (depth, local_depth, evidence) in sorted(loop_depths.items()):
        if depth < 2 or local_depth < 1 or name not in risky or evidence is None:
            continue
        block = functions[name]
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-nested-world-loop",
                f"Пошаговая цепочка достигает {block.name} с суммарной вложенностью циклов {depth}; обработку мира нужно дробить по явному бюджету на ход",
                path,
                block.location,
                evidence,
            )
        )

    literal_loop = re.compile(r"\b(?:while\s*\(\s*(?:1|true)\s*\)|for\s*\(\s*;\s*;\s*\))", re.IGNORECASE)
    for name in sorted(reachable_runtime):
        block = functions[name]
        match = literal_loop.search(_mask_non_code(block.body_text))
        if match:
            severity = "warning" if re.search(r"\b(?:break|exit)\b", _mask_non_code(block.body_text)) else "error"
            issues.append(
                RuntimeIssue(
                    severity,
                    "runtime-unbounded-loop",
                    f"В достижимой функции {block.name} найден цикл без статической верхней границы",
                    path,
                    block.location,
                    match.group(0),
                )
            )

    # Code.Type=Init is executed by RScript after GRun and is also used as a
    # shared function/initialization section.  Treating it as pre-world global
    # code produced false blockers for valid player-bound helper scripts.
    # Only the actual Global/legacy Top phase participates in this check.
    startup_global_lines = _global_initialization_lines(project, include_init=False)
    for object_id, line_number, line in startup_global_lines:
        calls = {value.casefold() for value in _calls(line)}
        direct_risk = calls & WORLD_CALLS
        custom_risk = calls & risky
        bootstrap_only = bool(direct_risk) and not custom_risk and (
            calls - CONTROL_CALLS <= STARTUP_BOOTSTRAP_CALLS
        )
        if (direct_risk or custom_risk) and not bootstrap_only:
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-startup-world-access",
                    "Global-код обращается к игровому миру до GRun или вызывает "
                    "достижимый world-helper. Это допустимо для лёгкой проверки "
                    "условия запуска, но тяжёлую работу и изменение мира лучше "
                    "перенести в Init либо защищённый runtime-обработчик",
                    path,
                    f"object #{object_id} Code:{line_number}",
                    line.strip(),
                )
            )

    # A proven CurTurn()>0 graph gate is a complete generation barrier and does
    # not need a separate t_OnEnteringForm source.  Only entry chains that still
    # require their own function guard participate in the missing-source check.
    has_risky_turn_work = inline_direct_world or bool(turn_function_guard_starts)
    if has_risky_turn_work and not entering_inline:
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-ui-readiness-source-missing",
                "Есть опасная пошаговая работа, но нет обработчика t_OnEnteringForm, который может открыть защитный флаг",
                path,
            )
        )
    return issues
