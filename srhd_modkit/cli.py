from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from .audit import AuditProfile, AuditReport, audit_collection, audit_mod
from .blockpar import BlockParDocument, load_blockpar
from .cli_arguments import build_parser
from .cli_assets import (
    _load_dat_source as _load_dat_source,
)
from .cli_assets import (
    cmd_collisions as cmd_collisions,
)
from .cli_assets import (
    cmd_compare as cmd_compare,
)
from .cli_assets import (
    cmd_compat as cmd_compat,
)
from .cli_assets import (
    cmd_convert as cmd_convert,
)
from .cli_assets import (
    cmd_dat_convert as cmd_dat_convert,
)
from .cli_assets import (
    cmd_dat_get as cmd_dat_get,
)
from .cli_assets import (
    cmd_dat_patch as cmd_dat_patch,
)
from .cli_assets import (
    cmd_dat_set as cmd_dat_set,
)
from .cli_assets import (
    cmd_dat_tree as cmd_dat_tree,
)
from .cli_assets import (
    cmd_dat_validate as cmd_dat_validate,
)
from .cli_assets import (
    cmd_doctor_processes as cmd_doctor_processes,
)
from .cli_assets import (
    cmd_duplicates as cmd_duplicates,
)
from .cli_assets import (
    cmd_lang_build as cmd_lang_build,
)
from .cli_assets import (
    cmd_lang_coverage as cmd_lang_coverage,
)
from .cli_assets import (
    cmd_lang_diff as cmd_lang_diff,
)
from .cli_assets import (
    cmd_lang_extract as cmd_lang_extract,
)
from .cli_assets import (
    cmd_lang_remap as cmd_lang_remap,
)
from .cli_assets import (
    cmd_manifest as cmd_manifest,
)
from .cli_assets import (
    cmd_open_editor as cmd_open_editor,
)
from .cli_assets import (
    cmd_pack as cmd_pack,
)
from .cli_assets import (
    cmd_schema_list as cmd_schema_list,
)
from .cli_assets import (
    cmd_schema_show as cmd_schema_show,
)
from .cli_assets import (
    cmd_schema_validate as cmd_schema_validate,
)
from .cli_assets import (
    cmd_stage as cmd_stage,
)
from .cli_assets import (
    cmd_tools as cmd_tools,
)
from .cli_native import (
    cmd_native_init as cmd_native_init,
)
from .cli_native import (
    cmd_native_inspect as cmd_native_inspect,
)
from .cli_native import (
    cmd_native_log as cmd_native_log,
)
from .cli_native import (
    cmd_native_validate as cmd_native_validate,
)
from .cli_output import human_size, print_json
from .cli_output import parse_size as parse_size
from .cli_project import (
    cmd_project_build as cmd_project_build,
)
from .cli_project import (
    cmd_project_clean as cmd_project_clean,
)
from .cli_project import (
    cmd_project_deploy as cmd_project_deploy,
)
from .cli_project import (
    cmd_project_doctor as cmd_project_doctor,
)
from .cli_project import (
    cmd_project_init as cmd_project_init,
)
from .cli_project import (
    cmd_project_plan as cmd_project_plan,
)
from .cli_project import (
    cmd_project_publish as cmd_project_publish,
)
from .cli_project import (
    cmd_project_validate as cmd_project_validate,
)
from .cli_project import (
    cmd_release_upgrade_check as cmd_release_upgrade_check,
)
from .cli_resources import (
    cmd_exe_identify as cmd_exe_identify,
)
from .cli_resources import (
    cmd_exe_port as cmd_exe_port,
)
from .cli_resources import (
    cmd_exe_probe as cmd_exe_probe,
)
from .cli_resources import (
    cmd_exe_scan as cmd_exe_scan,
)
from .cli_resources import (
    cmd_exe_sig as cmd_exe_sig,
)
from .cli_resources import (
    cmd_exe_symbol as cmd_exe_symbol,
)
from .cli_resources import (
    cmd_formats as cmd_formats,
)
from .cli_resources import (
    cmd_quest_build as cmd_quest_build,
)
from .cli_resources import (
    cmd_quest_export_json as cmd_quest_export_json,
)
from .cli_resources import (
    cmd_quest_info as cmd_quest_info,
)
from .cli_resources import (
    cmd_quest_roundtrip as cmd_quest_roundtrip,
)
from .cli_resources import (
    cmd_quest_validate as cmd_quest_validate,
)
from .cli_resources import (
    cmd_resource_build_gai as cmd_resource_build_gai,
)
from .cli_resources import (
    cmd_resource_build_pkg as cmd_resource_build_pkg,
)
from .cli_resources import (
    cmd_resource_extract as cmd_resource_extract,
)
from .cli_resources import (
    cmd_resource_info as cmd_resource_info,
)
from .cli_resources import (
    cmd_resource_list as cmd_resource_list,
)
from .cli_resources import (
    cmd_resource_verify as cmd_resource_verify,
)
from .cli_script_edit import (
    cmd_script_add_link as cmd_script_add_link,
)
from .cli_script_edit import (
    cmd_script_clone_object as cmd_script_clone_object,
)
from .cli_script_edit import (
    cmd_script_delete_link as cmd_script_delete_link,
)
from .cli_script_edit import (
    cmd_script_delete_object as cmd_script_delete_object,
)
from .cli_script_edit import (
    cmd_script_get as cmd_script_get,
)
from .cli_script_edit import (
    cmd_script_info as cmd_script_info,
)
from .cli_script_edit import (
    cmd_script_list_links as cmd_script_list_links,
)
from .cli_script_edit import (
    cmd_script_register as cmd_script_register,
)
from .cli_script_edit import (
    cmd_script_search as cmd_script_search,
)
from .cli_script_edit import (
    cmd_script_set_code as cmd_script_set_code,
)
from .cli_script_edit import (
    cmd_script_set_events as cmd_script_set_events,
)
from .cli_script_edit import (
    cmd_script_set_field as cmd_script_set_field,
)
from .cli_script_edit import (
    cmd_script_validate as cmd_script_validate,
)
from .diagnostics import runtime_issue_rows
from .discovery import discover_mods, load_mod
from .files import iter_files, sha256_file
from .game_text import (
    GameTextIssue,
    lint_blockpar_display_text,
    lint_game_text,
    lint_key_value_display_text,
    lint_rson_display_text,
)
from .modcfg import parse_modcfg, validate_modcfg
from .module_info import find_module_info, parse_module_info
from .release import (
    ReleaseBlockedError,
    build_release,
    cleanup_deployments,
    deploy_mod,
    inspect_deployments,
    plan_deploy,
    rollback_deployment,
)
from .runtime_lint import (
    RuntimeIssue,
    compare_storage_schemas,
    has_onstart_script_run,
    lint_custom_faction_resources,
    lint_imported_functions,
    lint_literal_ct_keys,
    lint_main_runtime,
    lint_module_runtime,
    lint_quest_item_images,
    lint_rson_runtime,
    script_launch_mode,
)
from .scr_format import scr_structure_issues
from .script_artifacts import (
    ScriptArtifactIssue,
    lint_script_cache,
    lint_script_dialog_language,
)
from .scripts import inspect_scr, load_rson
from .textio import DecodedText, read_text
from .toolchain import (
    RsmBuildFailure,
    ScriptBuildFailure,
    Toolchain,
    inspect_rscript_lang_fragment,
    is_empty_rscript_lang_dat,
)
from .validation import validate_collection


def _load_target(path: str | Path):
    path = Path(path).resolve()
    if find_module_info(path):
        return [load_mod(path)]
    return discover_mods(path)


def cmd_scan(args: argparse.Namespace) -> int:
    mods = discover_mods(args.root, max_depth=args.max_depth)
    if args.json:
        print_json({"root": str(Path(args.root).resolve()), "count": len(mods), "mods": [mod.as_dict() for mod in mods]})
        return 0
    print(f"Найдено модов: {len(mods)}")
    print("РАЗМЕР\tФАЙЛЫ\tКОДИРОВКА\tИМЯ\tПУТЬ")
    for mod in mods:
        print(f"{human_size(mod.total_size)}\t{mod.file_count}\t{mod.module.encoding}\t{mod.name}\t{mod.relative_path}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    path = Path(args.mod).resolve()
    info_path = find_module_info(path)
    if info_path is None:
        raise FileNotFoundError(f"ModuleInfo.txt не найден: {path}")
    info = parse_module_info(info_path)
    if args.json:
        print_json(info.as_dict())
        return 0
    print(f"Имя: {info.name}")
    print(f"Автор: {info.author or '—'}")
    print(f"Раздел: {info.section or '—'}")
    print(f"Приоритет: {info.priority if info.priority is not None else '—'}")
    print(f"Языки: {', '.join(info.languages) or '—'}")
    print(f"Зависимости: {', '.join(info.dependencies) or '—'}")
    print(f"Конфликты: {', '.join(info.conflicts) or '—'}")
    print(f"Кодировка: {info.encoding}")
    print(f"Файл: {info.path}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    mods = _load_target(args.root)
    issues = validate_collection(mods)
    if args.json:
        print_json({"mods": len(mods), "issues": [issue.as_dict() for issue in issues]})
    else:
        print(f"Проверено модов: {len(mods)}")
        if not issues:
            print("Проблем не найдено.")
        for issue in issues:
            location = f" [{issue.path}]" if issue.path else ""
            print(f"{issue.severity.upper():7} {issue.code}: {issue.message}{location}")
        totals = {level: sum(issue.severity == level for issue in issues) for level in ("error", "warning", "info")}
        print(f"Итог: ошибок {totals['error']}, предупреждений {totals['warning']}, сведений {totals['info']}.")
    return 2 if any(issue.severity == "error" for issue in issues) else 0


def _print_audit_report(report: AuditReport, *, verbose: bool = False) -> None:
    value = report.as_dict()
    print(f"Цель: {report.target}")
    print(f"Профиль: {report.profile.value}; полное покрытие: {'да' if report.coverage_complete else 'НЕТ'}")
    for check in report.checks:
        print(f"{check.status.upper():11} {check.name}: файлов {len(check.checked_files)}, проблем {len(check.issues)}")
    if report.children:
        print(f"Модов в коллекции: {len(report.children)}")
    groups = {}
    for index, issue in enumerate(report.issues):
        # Lang.txt and its compiled Lang.dat represent the same language table.
        path = issue.path
        if path and issue.code == "game-text-limited-font-glyph" and Path(path).name.casefold() in ("lang.dat", "lang.txt"):
            path = str(Path(path).with_suffix(""))

        key = index if verbose or issue.severity != "warning" else (
            issue.mod, issue.validator, path, issue.code, issue.message, issue.suppressed, issue.suppression
        )
        groups.setdefault(key, []).append(issue)
    for rows in groups.values():
        issue = rows[0]
        marker = " [ПОДАВЛЕНО]" if issue.suppressed else ""
        location = f" [{issue.path}" if issue.path else ""
        if issue.location:
            location += f": {issue.location}"
        if location:
            location += "]"
        if len({r.path for r in rows}) > 1:
            location = f" [{Path(issue.path).parent} / Lang.txt + Lang.dat]"
        if len(rows) > 1:
            marker += f" [случаев {len(rows)}, все места в --verbose или --json]"
        print(f"{issue.severity.upper():7} {issue.code}: {issue.message}{marker}{location}")
        if issue.evidence:
            print(f"         {issue.evidence}")
    summary = value["summary"]
    print(
        f"Итог: ошибок {summary['error']}, предупреждений {summary['warning']}, "
        f"сведений {summary['info']}, подавлено {summary['suppressed']}."
    )


def cmd_audit(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve()
    if find_module_info(target):
        report = audit_mod(
            target,
            profile=args.profile,
            tools_root=args.tools_root,
            install_subpath=args.prefix,
            source_root=args.sources,
            allow=args.allow,
        )
    else:
        if getattr(args, "prefix", None) is not None:
            raise ValueError("--prefix применим только к одному моду; для audit коллекции укажите путь установки каждому моду отдельно")
        report = audit_collection(
            target,
            profile=args.profile,
            tools_root=args.tools_root,
            allow=args.allow,
        )
    if args.json:
        print_json(report.as_dict())
    else:
        _print_audit_report(report, verbose=getattr(args, "verbose", False))
    if report.operational_failure:
        return 3
    if report.blocking_issues(warnings_as_errors=args.warnings_as_errors) or (
        args.require_complete and not report.coverage_complete
    ):
        return 2
    return 0


def cmd_release_check(args: argparse.Namespace) -> int:
    install_subpath = args.prefix if args.prefix is not None else Path(args.mod).resolve().name
    report = audit_mod(
        args.mod,
        profile=AuditProfile.RELEASE,
        tools_root=args.tools_root,
        install_subpath=install_subpath,
        source_root=args.sources,
        allow=args.allow,
    )
    if args.json:
        print_json(report.as_dict())
    else:
        _print_audit_report(report, verbose=getattr(args, "verbose", False))
    if report.operational_failure:
        return 3
    if report.blocking_issues(warnings_as_errors=args.warnings_as_errors) or (
        args.require_complete and not report.coverage_complete
    ):
        return 2
    return 0


def cmd_release_build(args: argparse.Namespace) -> int:
    try:
        result = build_release(
            args.mod,
            args.output,
            prefix=args.prefix,
            exclude=args.exclude,
            tools_root=args.tools_root,
            source_root=args.sources,
            allow=args.allow,
            warnings_as_errors=args.warnings_as_errors,
            overwrite=args.overwrite,
            strip_sources=args.strip_sources,
            require_complete=args.require_complete,
        )
    except ReleaseBlockedError as exc:
        if args.json:
            print_json({"schema": "srhd-modkit-release-v1", "blocked": True, "audit": exc.report.as_dict()})
        else:
            print(str(exc))
            _print_audit_report(exc.report)
        return 3 if exc.report.operational_failure else 2
    if args.json:
        print_json(result.as_dict())
    else:
        print(f"Релиз: {result.output}")
        print(f"Файлов: {result.file_count}; размер: {human_size(result.archive_size)}")
        print(f"SHA-256: {result.sha256}")
        print(f"Манифест: {result.manifest_path}")
        print(f"Аудит: {result.audit_path}")
        print(f"Архив повторно проверен: {'да' if result.verified else 'НЕТ'}")
    return 0


def _print_deploy_plan(plan: Any) -> None:
    print(f"Цель: {plan.destination}")
    print(
        f"Добавится: {len(plan.added)}; изменится: {len(plan.changed)}; "
        f"удалится: {len(plan.removed)}; без изменений: {len(plan.identical)}"
    )
    print(f"Исключено из сборки: {len(plan.excluded)}")
    for label, values in (
        ("ДОБАВИТЬ", plan.added),
        ("ИЗМЕНИТЬ", plan.changed),
        ("СОХРАНИТЬ", plan.preserved),
        ("УДАЛИТЬ", plan.removed),
        ("ИСКЛЮЧИТЬ", plan.excluded),
    ):
        for value in values:
            print(f"{label:10} {value}")
    if plan.report.issues:
        _print_audit_report(plan.report)


def cmd_release_plan(args: argparse.Namespace) -> int:
    plan = plan_deploy(
        args.mod,
        args.destination_root,
        prefix=args.prefix,
        exclude=args.exclude,
        strip_sources=not args.include_sources,
        tools_root=args.tools_root,
        source_root=args.sources,
        allow=args.allow,
        warnings_as_errors=args.warnings_as_errors,
        require_complete=args.require_complete,
    )
    if args.json:
        print_json(plan.as_dict())
    else:
        _print_deploy_plan(plan)
    if plan.report.operational_failure:
        return 3
    return 2 if plan.blocked else 0


def cmd_release_deploy(args: argparse.Namespace) -> int:
    if args.dry_run:
        return cmd_release_plan(args)
    try:
        result = deploy_mod(
            args.mod,
            args.destination_root,
            prefix=args.prefix,
            exclude=args.exclude,
            strip_sources=not args.include_sources,
            tools_root=args.tools_root,
            source_root=args.sources,
            allow=args.allow,
            warnings_as_errors=args.warnings_as_errors,
            overwrite=args.overwrite,
            require_complete=args.require_complete,
        )
    except ReleaseBlockedError as exc:
        if args.json:
            print_json({"schema": "srhd-modkit-deploy-v1", "blocked": True, "audit": exc.report.as_dict()})
        else:
            print(str(exc))
            _print_audit_report(exc.report)
        return 3 if exc.report.operational_failure else 2
    if args.json:
        print_json(result.as_dict())
    else:
        print(f"Развёрнутый мод: {result.destination}")
        print(f"Файлов: {result.file_count}; размер: {human_size(result.total_size)}")
        print(f"Исходники исключены: {'да' if result.strip_sources else 'нет'}")
        print(f"Устаревших файлов удалено: {result.stale_files_removed}")
        for path in result.preserved:
            print(f"Сохранены настройки  {path}")
        print(f"Папка повторно проверена: {'да' if result.verified else 'НЕТ'}")
        print("ModCFG.txt не изменялся")
    return 0


def cmd_release_rollback(args: argparse.Namespace) -> int:
    result = rollback_deployment(args.target)
    if args.json:
        print_json(result)
    else:
        print(f"Восстановлено: {result['target']}")
        if result.get("displaced_current"):
            print(f"Сменённая копия сохранена: {result['displaced_current']}")
        print(f"Для удаления транзакции используйте cleanup-transactions: {result['transaction']}")
    return 0


def cmd_release_cleanup_transactions(args: argparse.Namespace) -> int:
    result = cleanup_deployments(args.root, apply=args.apply, force=args.force)
    if args.json:
        print_json(result)
    else:
        action = "Удалено" if args.apply else "Будет удалено с --apply"
        print(f"{action}: {len(result['removed']) if args.apply else len(result['planned'])}")
        for path in result["removed"] if args.apply else result["planned"]:
            print(path)
        for item in result["refused"]:
            print(f"СОХРАНЕНО {item['path']}: {item['reason']}")
    return 0 if not result["refused"] else 2


def cmd_doctor_deployments(args: argparse.Namespace) -> int:
    result = inspect_deployments(args.root)
    if args.json:
        print_json(result)
    else:
        print(
            f"Транзакций: {result['summary']['transactions']}; "
            f"доступно восстановление: {result['summary']['recoverable']}; "
            f"lock-файлов: {result['summary']['locks']}"
        )
        for item in result["transactions"]:
            print(
                f"{item['state']:18} {item['path']} "
                f"backup={'да' if item['backup_exists'] else 'нет'}"
            )
    return 0


def cmd_modcfg(args: argparse.Namespace) -> int:
    config = parse_modcfg(args.config)
    issues = validate_modcfg(config, args.mods_root) if args.mods_root else []
    if args.json:
        value = config.as_dict()
        value["issues"] = [issue.as_dict() for issue in issues]
        print_json(value)
    else:
        print(f"Кодировка: {config.encoding}")
        print(f"Включено записей: {len(config.enabled)}")
        for item in config.enabled:
            print(f"  {item}")
        for issue in issues:
            print(f"{issue.severity.upper():7} {issue.code}: {issue.message}")
    return 2 if any(issue.severity == "error" for issue in issues) else 0


def _source_config_files(root: Path, filename: str) -> list[Path]:
    """Find Source/Sources + CFG/Config inputs without casing/layout assumptions."""

    result: list[Path] = []
    expected = filename.casefold()
    for path in iter_files(root):
        if path.name.casefold() != expected:
            continue
        parts = [part.casefold() for part in path.relative_to(root).parts[:-1]]
        try:
            source_index = next(
                index for index, part in enumerate(parts) if part in {"source", "sources"}
            )
        except StopIteration:
            continue
        if any(part in {"cfg", "config"} for part in parts[source_index + 1 :]):
            result.append(path)
    return sorted(result, key=lambda path: path.relative_to(root).as_posix().casefold())


def _runtime_lint_target(
    target: str | Path,
    *,
    tools_root: str | Path | None = None,
    main_path: str | Path | None = None,
    module_info_path: str | Path | None = None,
) -> dict[str, Any]:
    target = Path(target).resolve()
    chain = Toolchain(tools_root)
    issues: list[RuntimeIssue] = []
    checked_rson: list[str] = []
    checked_main: list[str] = []
    checked_language: list[str] = []
    checked_cache: list[str] = []
    rson_projects = []
    onstart_script_run = False

    if target.is_file():
        if target.suffix.casefold() != ".rson":
            raise ValueError("Файловая цель lint-runtime должна быть RSON")
        rson_files = [target]
        root = target.parent
    elif target.is_dir():
        root = target
        rson_files = sorted(
            (path for path in iter_files(root) if path.suffix.casefold() == ".rson"),
            key=lambda path: str(path).casefold(),
        )
    else:
        raise FileNotFoundError(target)
    mod_root = _find_mod_root(target) or root

    for path in rson_files:
        try:
            project = load_rson(path)
            structural = [
                item
                for item in project.validate(rscript_profile=chain._rscript_cli_profile())
                if item.severity == "error"
            ]
            if structural:
                issues.append(
                    RuntimeIssue(
                        "error",
                        "runtime-rson-structural",
                        f"Смысловой анализ невозможен: {structural[0].message}",
                        str(path),
                        structural[0].location,
                    )
                )
            else:
                rson_projects.append(project)
                issues.extend(
                    lint_rson_runtime(
                        project,
                        check_custom_factions=False,
                        native_root=mod_root,
                    )
                )
            checked_rson.append(str(path))
        except Exception as exc:
            issues.append(RuntimeIssue("error", "runtime-rson-load", str(exc), str(path)))

    main_candidates: list[Path] = []
    if main_path:
        main_candidates.append(Path(main_path).resolve())
    elif target.is_dir():
        for candidate in [root / "CFG" / "Main.dat", *_source_config_files(root, "Main.txt")]:
            if candidate.is_file():
                main_candidates.append(candidate.resolve())

    main_documents: list[BlockParDocument] = []
    main_artifacts: list[tuple[Path, BlockParDocument]] = []
    main_runtime_seen: set[tuple[str, str | None]] = set()
    with tempfile.TemporaryDirectory(prefix="srhd-runtime-lint-") as name:
        temp = Path(name)
        for index, path in enumerate(main_candidates):
            try:
                workspace = temp / str(index)
                workspace.mkdir(parents=True, exist_ok=True)
                document, _ = _load_dat_source(path, chain, workspace)
                for issue in lint_main_runtime(document, path):
                    key = (issue.code, issue.evidence)
                    if key in main_runtime_seen:
                        continue
                    main_runtime_seen.add(key)
                    issues.append(issue)
                main_documents.append(document)
                main_artifacts.append((path, document))
                onstart_script_run = onstart_script_run or has_onstart_script_run(document)
                checked_main.append(str(path))
            except Exception as exc:
                issues.append(RuntimeIssue("error", "runtime-main-load", str(exc), str(path)))

    issues.extend(
        lint_custom_faction_resources(
            rson_projects,
            main_documents if main_documents else None,
        )
    )
    imported_functions = lint_imported_functions(
        mod_root,
        rson_projects,
        main_artifacts[:1] if main_artifacts else None,
    )
    issues.extend(imported_functions.issues)

    info_path: Path | None
    if module_info_path:
        info_path = Path(module_info_path).resolve()
    elif mod_root:
        info_path = find_module_info(mod_root)
    else:
        info_path = None
    module_info = None
    if info_path:
        try:
            module_info = parse_module_info(info_path)
            issues.extend(lint_module_runtime(module_info))
        except Exception as exc:
            issues.append(RuntimeIssue("error", "runtime-module-load", str(exc), str(info_path)))

    language_documents: dict[str, list[tuple[Path, BlockParDocument]]] = {}
    if target.is_dir() and module_info is not None and rson_projects:
        with tempfile.TemporaryDirectory(prefix="srhd-runtime-lang-") as name:
            temp = Path(name)
            for language in module_info.languages:
                candidates = [
                    *_source_config_files(root, f"Lang_{language}.txt"),
                    root / "CFG" / language / "Lang.dat",
                ]
                for index, language_path in enumerate(candidates):
                    if not language_path.is_file():
                        continue
                    try:
                        workspace = temp / language.casefold() / str(index)
                        workspace.mkdir(parents=True, exist_ok=True)
                        document, _source = _load_dat_source(language_path, chain, workspace)
                        language_documents.setdefault(language.casefold(), []).append(
                            (language_path, document)
                        )
                        checked_language.append(str(language_path.resolve()))
                    except Exception as exc:
                        issues.append(
                            RuntimeIssue(
                                "error",
                                "runtime-lang-load",
                                str(exc),
                                str(language_path.resolve()),
                            )
                        )
        issues.extend(lint_literal_ct_keys(rson_projects, language_documents))

    cache_documents: list[tuple[Path, BlockParDocument]] = []
    if target.is_dir() and rson_projects:
        with tempfile.TemporaryDirectory(prefix="srhd-runtime-cache-") as name:
            temp = Path(name)
            candidates = [
                *_source_config_files(root, "CacheData.txt"),
                root / "CFG" / "CacheData.txt",
                root / "CFG" / "CacheData.dat",
            ]
            for index, cache_path in enumerate(candidates):
                if not cache_path.is_file():
                    continue
                try:
                    workspace = temp / str(index)
                    workspace.mkdir(parents=True, exist_ok=True)
                    document, _source = _load_dat_source(cache_path, chain, workspace)
                    cache_documents.append((cache_path, document))
                    checked_cache.append(str(cache_path.resolve()))
                except Exception as exc:
                    issues.append(
                        RuntimeIssue(
                            "error",
                            "runtime-cachedata-load",
                            str(exc),
                            str(cache_path.resolve()),
                        )
                    )
        issues.extend(
            lint_quest_item_images(
                root,
                rson_projects,
                cache_documents,
                language_documents,
            )
        )

    # Runtime lint runs before Main.dat is loaded so it can also operate on a
    # standalone RSON.  Once an explicit Main.dat is available, remove only the
    # startup-UI diagnostics for scripts registered as world/dialog templates;
    # unknown launch paths remain conservative.
    if main_documents:
        world_script_paths = {
            str(project.path)
            for project in rson_projects
            if project.path is not None
            and any(
                script_launch_mode(document, project.name) == "world"
                for document in main_documents
            )
        }
        if world_script_paths:
            readiness_codes = {
                "runtime-turn-direct-world-access",
                "runtime-turn-before-ui",
                "runtime-ui-readiness-source-missing",
            }
            issues = [
                issue
                for issue in issues
                if not (
                    issue.code in readiness_codes
                    and issue.path in world_script_paths
                )
            ]

    onstart_risks = {
        "runtime-turn-direct-world-access",
        "runtime-turn-before-ui",
        "runtime-ui-readiness-source-missing",
    }
    if onstart_script_run and any(issue.code in onstart_risks for issue in issues):
        issues.append(
            RuntimeIssue(
                "error",
                "runtime-onstart-unguarded-world",
                "Мод запускается из OnStart, а его пошаговая цепочка достигает Player/мира без доказанного барьера t_OnEnteringForm",
                str(target),
            )
        )

    return {
        "target": str(target),
        "rson": checked_rson,
        "main": checked_main,
        "language": checked_language,
        "cachedata": checked_cache,
        "module_info": str(info_path) if info_path else None,
        "imported_functions": imported_functions.as_dict(),
        "issues": [issue.as_dict() for issue in issues],
    }


def cmd_script_lint_runtime(args: argparse.Namespace) -> int:
    result = _runtime_lint_target(
        args.target,
        tools_root=args.tools_root,
        main_path=args.main,
        module_info_path=args.module_info,
    )
    target = Path(args.target).resolve()
    if target.is_dir():
        artifact_result = _script_artifact_lint_target(
            target,
            tools_root=args.tools_root,
        )
        language_codes = {
            "script-dialog-lang-dat-invalid",
            "script-dialog-lang-dat-missing",
            "script-dialog-lang-runtime-dat-missing",
            "script-dialog-lang-node-missing",
            "script-dialog-lang-key-missing",
            "script-dialog-lang-value-empty",
            "script-dialog-lang-value-code-stub",
            "script-generated-lang-fragment-invalid",
            "script-generated-lang-unpublished",
        }
        language_issues = [
            issue
            for issue in artifact_result["issues"]
            if issue["code"] in language_codes
        ]
        result["artifact_language"] = artifact_result["language"]
        result["issues"].extend(language_issues)
    issues = result["issues"]
    if args.json:
        print_json(result)
    elif not issues:
        print("Опасных runtime-шаблонов не найдено.")
    else:
        for issue in issues:
            suffix = f" [{issue['path']}" if issue.get("path") else ""
            if issue.get("location"):
                suffix += f": {issue['location']}"
            if suffix:
                suffix += "]"
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}{suffix}")
            if issue.get("evidence"):
                print(f"         {issue['evidence']}")
    has_errors = any(issue["severity"] == "error" for issue in issues)
    has_warnings = any(issue["severity"] == "warning" for issue in issues)
    return 2 if has_errors or (args.strict and has_warnings) else 0


def cmd_script_compare_storage(args: argparse.Namespace) -> int:
    left = load_rson(args.left)
    right = load_rson(args.right)
    result = compare_storage_schemas(left, right)
    if args.json:
        print_json(result)
    else:
        print(f"Схема: {result['status']}; покрытие: {result['coverage']}")
        if result["added_arrays"]:
            print(f"Добавлены массивы: {', '.join(result['added_arrays'])}")
        if result["removed_arrays"]:
            print(f"Удалены массивы: {', '.join(result['removed_arrays'])}")
        for change in result["changed_arrays"]:
            print(
                f"Размер {change['name']}: {change['old_sizes']} -> {change['new_sizes']}"
            )
        for issue in result["issues"]:
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}")
    return 2 if result["issues"] else 0


def _find_mod_root(path: str | Path) -> Path | None:
    """Return the nearest parent that looks like a complete SRHD mod."""
    current = Path(path).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / "ModuleInfo.txt").is_file():
            return candidate
    return None


def _script_registrations(document: BlockParDocument) -> dict[str, list[str]]:
    registrations: dict[str, list[str]] = {}
    try:
        node = document.find_node("Data/Script")
    except KeyError:
        return registrations
    for parameter in node.parameters:
        registrations.setdefault(parameter.key.casefold(), []).append(parameter.value)
    return registrations


def _script_artifact_lint_target(
    root: str | Path,
    *,
    tools_root: str | Path | None = None,
    scripts: Sequence[str | Path] | None = None,
    registrations: dict[str, list[str]] | None = None,
    check_dialog_language: bool = True,
    install_subpath: str | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    chain = Toolchain(tools_root)
    issues: list[ScriptArtifactIssue] = []
    checked_cache: list[str] = []
    checked_language: list[str] = []
    script_root = root / "DATA" / "Script"
    actual_scripts = sorted(script_root.glob("*.scr")) if script_root.is_dir() else []
    combined_scripts = [*actual_scripts, *(scripts or ())]
    local_scripts = list({Path(path).name.casefold(): Path(path) for path in combined_scripts}.values())

    with tempfile.TemporaryDirectory(prefix="srhd-script-artifacts-") as name:
        temp = Path(name)
        if registrations is None:
            registrations = {}
            main_candidates = [
                root / "CFG" / "Main.dat",
                *_source_config_files(root, "Main.txt"),
            ]
            for index, path in enumerate(main_candidates):
                if not path.is_file():
                    continue
                try:
                    workspace = temp / f"main-{index}"
                    workspace.mkdir()
                    document, _ = _load_dat_source(path, chain, workspace)
                    registrations = _script_registrations(document)
                    break
                except Exception as exc:
                    issues.append(
                        ScriptArtifactIssue("error", "artifact-main-load", str(exc), str(path.resolve()))
                    )

        cache_documents: list[tuple[Path, BlockParDocument]] = []
        cache_candidates = [
            *_source_config_files(root, "CacheData.txt"),
            root / "CFG" / "CacheData.txt",
            root / "CFG" / "CacheData.dat",
        ]
        for index, path in enumerate(cache_candidates):
            if not path.is_file():
                continue
            try:
                workspace = temp / f"cache-{index}"
                workspace.mkdir()
                document, _ = _load_dat_source(path, chain, workspace)
                cache_documents.append((path.resolve(), document))
                checked_cache.append(str(path.resolve()))
            except Exception as exc:
                issues.append(
                    ScriptArtifactIssue("error", "cachedata-load", str(exc), str(path.resolve()))
                )
        issues.extend(
            lint_script_cache(
                root,
                local_scripts,
                registrations,
                cache_documents,
                install_subpath=install_subpath,
            )
        )

        if check_dialog_language:
            rson_projects = []
            for path in sorted(
                (item for item in iter_files(root) if item.suffix.casefold() == ".rson"),
                key=lambda item: str(item).casefold(),
            ):
                try:
                    project = load_rson(path)
                    if not any(issue.severity == "error" for issue in project.validate()):
                        rson_projects.append(project)
                except Exception:
                    # The structural/runtime pass owns RSON parse diagnostics.
                    continue

            packaged_languages: list[tuple[Path, BlockParDocument | None]] = []
            language_candidates = [root / "DATA" / "Script" / "Lang.dat"]
            cfg_root = root / "CFG"
            if cfg_root.is_dir():
                language_candidates.extend(sorted(cfg_root.glob("*/Lang.dat")))
            for index, path in enumerate(language_candidates):
                if not path.is_file():
                    continue
                try:
                    document: BlockParDocument | None
                    if is_empty_rscript_lang_dat(path):
                        document = None
                    else:
                        workspace = temp / f"script-lang-{index}"
                        workspace.mkdir()
                        document, _ = _load_dat_source(path, chain, workspace)
                    packaged_languages.append((path.resolve(), document))
                    checked_language.append(str(path.resolve()))
                except Exception as exc:
                    packaged_languages.append((path.resolve(), None))
                    issues.append(
                        ScriptArtifactIssue(
                            "error",
                            "script-dialog-lang-dat-invalid",
                            str(exc),
                            str(path.resolve()),
                        )
                    )

            fragments: dict[str, tuple[Path, tuple[tuple[str, str], ...]]] = {}
            for project in rson_projects:
                if project.path is None:
                    continue
                fragment_path = project.path.with_name(f"{project.name}.lang.txt")
                if not fragment_path.is_file():
                    continue
                try:
                    fragment = inspect_rscript_lang_fragment(fragment_path)
                    fragments[project.name] = (fragment_path, fragment.entries)
                    checked_language.append(str(fragment_path.resolve()))
                except Exception as exc:
                    issues.append(
                        ScriptArtifactIssue(
                            "error",
                            "script-generated-lang-fragment-invalid",
                            str(exc),
                            str(fragment_path.resolve()),
                        )
                    )
            issues.extend(
                lint_script_dialog_language(
                    rson_projects,
                    packaged_languages,
                    fragments,
                    checked_scripts=[path.stem for path in local_scripts],
                    binary_scripts=[
                        inspect_scr(path)
                        for path in local_scripts
                        if path.is_file()
                    ],
                )
            )

    return {
        "mod": str(root),
        "scripts": [str(Path(path).resolve()) for path in local_scripts],
        "registrations": registrations,
        "cachedata": checked_cache,
        "language": checked_language,
        "issues": [issue.as_dict() for issue in issues],
    }


def _game_text_lint_target(
    root: str | Path,
    *,
    tools_root: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    chain = Toolchain(tools_root)
    issues: list[GameTextIssue] = []
    checked: list[str] = []

    module_info = root / "ModuleInfo.txt"
    if module_info.is_file():
        try:
            decoded = read_text(module_info)
            issues.extend(
                lint_game_text(
                    decoded,
                    module_info,
                    allowed_encodings={"cp1251", "utf-16-le", "utf-16-be"},
                    check_display_compatibility=False,
                )
            )
            issues.extend(
                lint_key_value_display_text(decoded.text, module_info)
            )
            checked.append(str(module_info.resolve()))
        except Exception as exc:
            issues.append(GameTextIssue("error", "game-text-load", str(exc), str(module_info.resolve())))

    source_cfg_roots = tuple(
        dict.fromkeys(
            root.joinpath(*path.relative_to(root).parts[:2])
            for path in iter_files(root)
            if len(path.relative_to(root).parts) >= 3
            and path.relative_to(root).parts[0].casefold() in {"source", "sources"}
            and path.relative_to(root).parts[1].casefold() in {"cfg", "config"}
        )
    )
    for source_cfg in source_cfg_roots:
        for path in sorted(
            (item for item in iter_files(source_cfg) if item.suffix.casefold() == ".txt"),
            key=lambda item: str(item).casefold(),
        ):
            try:
                decoded = read_text(path)
                russian_target = "rus" in {part.casefold() for part in path.relative_to(source_cfg).parts[:-1]}
                russian_target = russian_target or "_rus" in path.stem.casefold()
                issues.extend(
                    lint_game_text(
                        decoded,
                        path,
                        require_cp1251_representable=russian_target,
                        check_display_compatibility=False,
                    )
                )
                issues.extend(
                    lint_key_value_display_text(decoded.text, path)
                )
                checked.append(str(path.resolve()))
            except Exception as exc:
                issues.append(GameTextIssue("error", "game-text-load", str(exc), str(path.resolve())))

    for path in sorted(
        (item for item in iter_files(root) if item.suffix.casefold() == ".rson"),
        key=lambda item: str(item).casefold(),
    ):
        try:
            issues.extend(
                lint_game_text(
                    read_text(path),
                    path,
                    check_display_compatibility=False,
                )
            )
            issues.extend(lint_rson_display_text(load_rson(path).data, path))
            checked.append(str(path.resolve()))
        except Exception as exc:
            issues.append(GameTextIssue("error", "game-text-load", str(exc), str(path.resolve())))

    rus_cfg = root / "CFG" / "Rus"
    if rus_cfg.is_dir():
        with tempfile.TemporaryDirectory(prefix="srhd-game-text-") as name:
            temp = Path(name)
            for index, path in enumerate(iter_files(rus_cfg)):
                if path.suffix.casefold() not in {".txt", ".dat"}:
                    continue
                try:
                    if path.suffix.casefold() == ".dat":
                        workspace = temp / str(index)
                        workspace.mkdir()
                        document, _ = _load_dat_source(path, chain, workspace)
                        decoded = DecodedText(
                            document.to_text(include_raw=False),
                            document.encoding,
                            document.had_bom,
                        )
                    else:
                        decoded = read_text(path)
                    issues.extend(
                        lint_game_text(
                            decoded,
                            path,
                            require_cp1251=path.suffix.casefold() != ".dat",
                            require_cp1251_representable=path.suffix.casefold() == ".dat",
                            check_display_compatibility=False,
                        )
                    )
                    if path.suffix.casefold() == ".dat":
                        issues.extend(
                            lint_blockpar_display_text(document, path)
                        )
                    else:
                        issues.extend(
                            lint_key_value_display_text(decoded.text, path)
                        )
                    checked.append(str(path.resolve()))
                except Exception as exc:
                    issues.append(GameTextIssue("error", "game-text-load", str(exc), str(path.resolve())))

    return {
        "mod": str(root),
        "checked": checked,
        "issues": [issue.as_dict() for issue in issues],
    }


def cmd_script_build(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    mod_root = _find_mod_root(source)
    allow = tuple(getattr(args, "allow", ()))
    preflight: dict[str, Any] | None = None
    artifact_preflight: dict[str, Any] | None = None
    text_preflight: dict[str, Any] | None = None

    def stop_before_compiler(code: str, message: str) -> None:
        report: dict[str, Any] = {
            "schema": "srhd-modkit-script-build-v1",
            "status": "failed",
            "source": str(source),
            "source_sha256": sha256_file(source) if source.is_file() else None,
            "preflight_passed": False,
            "compiler_started": False,
            "compiler_output_created": False,
            "language_output_created": False,
            "published_outputs": False,
            "failure": {"code": code, "message": message},
        }
        if preflight is not None:
            report["runtime_preflight"] = preflight
        if artifact_preflight is not None:
            report["artifact_preflight"] = artifact_preflight
        if text_preflight is not None:
            report["text_preflight"] = text_preflight
        raise ScriptBuildFailure(message, report)

    if mod_root is not None:
        preflight = _runtime_lint_target(mod_root, tools_root=args.tools_root)
        preflight["issues"] = runtime_issue_rows(preflight["issues"], mod_root, allow)
        runtime_errors = [issue for issue in preflight["issues"] if issue["severity"] == "error" and not issue.get("suppressed")]
        if runtime_errors:
            first = runtime_errors[0]
            stop_before_compiler(
                "script-build-runtime-preflight-failed",
                "Сборка остановлена runtime-lint всего мода "
                f"({first['code']}): {first['message']}",
            )
        artifact_preflight = _script_artifact_lint_target(
            mod_root,
            tools_root=args.tools_root,
            scripts=[Path(args.scr).resolve()],
            check_dialog_language=False,
        )
        artifact_errors = [issue for issue in artifact_preflight["issues"] if issue["severity"] == "error"]
        if artifact_errors:
            first = artifact_errors[0]
            stop_before_compiler(
                "script-build-artifact-preflight-failed",
                "Сборка остановлена проверкой Main/CacheData/SCR "
                f"({first['code']}): {first['message']}",
            )
        text_preflight = _game_text_lint_target(mod_root, tools_root=args.tools_root)
        text_errors = [issue for issue in text_preflight["issues"] if issue["severity"] == "error"]
        if text_errors:
            first = text_errors[0]
            stop_before_compiler(
                "script-build-text-preflight-failed",
                "Сборка остановлена проверкой кодировки игрового текста "
                f"({first['code']}): {first['message']}",
            )
    try:
        result = Toolchain(args.tools_root).compile_rson(
            source,
            args.scr,
            args.lang,
            lang_dat_output=getattr(args, "lang_dat", None),
            lang_base=getattr(args, "lang_base", None),
            overwrite=args.overwrite,
            timeout=getattr(args, "timeout", None),
            check_custom_factions=preflight is None,
            allow=allow,
            allow_root=mod_root or source.parent,
        )
    except ScriptBuildFailure as exc:
        report = dict(exc.as_dict())
        report.setdefault("preflight_passed", True)
        if preflight is not None:
            report["runtime_preflight"] = preflight
        if artifact_preflight is not None:
            report["artifact_preflight"] = artifact_preflight
        if text_preflight is not None:
            report["text_preflight"] = text_preflight
        raise ScriptBuildFailure(str(exc), report) from exc
    except Exception as exc:
        report = {
            "schema": "srhd-modkit-script-build-v1",
            "status": "failed",
            "source": str(source),
            "source_sha256": sha256_file(source) if source.is_file() else None,
            "preflight_passed": True if preflight is not None else None,
            "compiler_started": None,
            "compiler_output_created": None,
            "language_output_created": None,
            "published_outputs": False,
            "failure": {
                "code": "script-build-operation-failed",
                "message": str(exc),
            },
        }
        if preflight is not None:
            report["runtime_preflight"] = preflight
        if artifact_preflight is not None:
            report["artifact_preflight"] = artifact_preflight
        if text_preflight is not None:
            report["text_preflight"] = text_preflight
        raise ScriptBuildFailure(str(exc), report) from exc
    if preflight is not None:
        result["runtime_preflight"] = preflight
        result["artifact_preflight"] = artifact_preflight
        result["text_preflight"] = text_preflight
    if args.json:
        print_json(result)
    else:
        print(f"SCR: {result['scr']} ({human_size(result['scr_size'])})")
        print(f"Lang: {result['lang']}")
        print(f"SHA-256 SCR: {result['scr_sha256']}")
        language = result.get("language", {})
        fragment = language.get("fragment", {})
        if fragment:
            print(
                f"Языковой фрагмент RScript: {fragment.get('status')}; "
                f"записей {fragment.get('entries')}"
            )
        game_dat = language.get("game_dat")
        if game_dat:
            print(
                f"Игровой Lang.dat: {game_dat.get('mode')} "
                f"({game_dat.get('path')})"
            )
        for warning in language.get("warnings", []):
            print(f"WARNING {warning['code']}: {warning['message']}")
        for issue in result.get("runtime_issues", []):
            if issue.get("suppressed"):
                print(f"SUPPRESSED {issue['code']}: {issue['message']}")
    return 0


def cmd_script_export_rsm(args: argparse.Namespace) -> int:
    result = Toolchain(args.tools_root).export_rsm(
        args.source,
        args.output,
        split=args.split,
        overwrite=args.overwrite,
        timeout=args.timeout,
    )
    if args.json:
        print_json(result)
    else:
        print(f"RSM экспортирован: {result['destination']}")
        print(f"ScriptName: {result['script_name']}")
        print(f"Модулей: {len(result['modules'])}")
        print(f"RScript: {result['compiler']['version']}")
    return 0


def cmd_script_validate_rsm(args: argparse.Namespace) -> int:
    result = Toolchain(args.tools_root).validate_rsm(
        args.source,
        lang_base=args.lang_base,
        timeout=args.timeout,
        deep_roundtrip=args.deep_roundtrip,
    )
    if args.json:
        print_json(result)
    else:
        print(f"RSM: {result.get('status')}; ScriptName={result.get('script_name')}")
        print(f"Модулей: {len(result.get('modules', []))}")
        print(f"Замечаний: {len(result.get('issues', []))}")
        for issue in result.get("issues", []):
            print(f"  {issue['severity'].upper()} {issue['code']}: {issue['message']}")
    return 0 if result.get("verified") else 2


def cmd_script_build_rsm(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    mod_root = _find_mod_root(source)
    artifact_preflight: dict[str, Any] | None = None
    text_preflight: dict[str, Any] | None = None
    if mod_root is not None:
        artifact_preflight = _script_artifact_lint_target(
            mod_root,
            tools_root=args.tools_root,
            scripts=[Path(args.scr).resolve()],
            check_dialog_language=False,
        )
        artifact_errors = [
            issue for issue in artifact_preflight["issues"] if issue["severity"] == "error"
        ]
        if artifact_errors:
            first = artifact_errors[0]
            raise RsmBuildFailure(
                first["message"],
                {
                    "schema": "srhd-modkit-rsm-build-v1",
                    "status": "failed",
                    "verified": False,
                    "source": str(source),
                    "compiler_output_created": False,
                    "published_outputs": False,
                    "failure": {
                        "code": "rsm-build-artifact-preflight-failed",
                        "message": first["message"],
                    },
                    "artifact_preflight": artifact_preflight,
                },
            )
        text_preflight = _game_text_lint_target(mod_root, tools_root=args.tools_root)
        text_errors = [issue for issue in text_preflight["issues"] if issue["severity"] == "error"]
        if text_errors:
            first = text_errors[0]
            raise RsmBuildFailure(
                first["message"],
                {
                    "schema": "srhd-modkit-rsm-build-v1",
                    "status": "failed",
                    "verified": False,
                    "source": str(source),
                    "compiler_output_created": False,
                    "published_outputs": False,
                    "failure": {
                        "code": "rsm-build-text-preflight-failed",
                        "message": first["message"],
                    },
                    "text_preflight": text_preflight,
                },
            )
    try:
        result = Toolchain(args.tools_root).build_rsm(
            source,
            args.scr,
            lang_txt_output=args.lang_txt,
            lang_dat_output=args.lang_dat,
            lang_base=args.lang_base,
            overwrite=args.overwrite,
            timeout=args.timeout,
            deep_roundtrip=args.deep_roundtrip,
        )
    except RsmBuildFailure as exc:
        report = dict(exc.as_dict())
        if artifact_preflight is not None:
            report["artifact_preflight"] = artifact_preflight
        if text_preflight is not None:
            report["text_preflight"] = text_preflight
        raise RsmBuildFailure(str(exc), report) from exc
    if artifact_preflight is not None:
        result["artifact_preflight"] = artifact_preflight
        result["text_preflight"] = text_preflight
    if args.json:
        print_json(result)
    else:
        print(f"SCR: {result['scr']} ({human_size(result['scr_size'])})")
        print(f"SHA-256: {result['scr_sha256']}")
        print(f"Runtime-замечаний: {len(result['runtime_issues'])}")
        if result["language"].get("txt"):
            print(f"Lang.txt: {result['language']['txt']}")
        if result["language"].get("dat"):
            print(f"Lang.dat: {result['language']['dat']}")
    return 0


def cmd_script_convert(args: argparse.Namespace) -> int:
    result = Toolchain(args.tools_root).convert_script_project(
        args.source,
        args.output,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Результат: {result['destination']}")
        print(f"SHA-256: {result['sha256']}")
    return 0


def cmd_script_decompile(args: argparse.Namespace) -> int:
    result = Toolchain(args.tools_root).decompile_scr(
        args.source,
        args.output,
        lang_dat=args.lang_dat,
        overwrite=args.overwrite,
        decompile_timeout=args.decompile_timeout,
        roundtrip_timeout=args.roundtrip_timeout,
        keep_unverified=args.keep_unverified,
        deep_roundtrip=args.deep_roundtrip,
        fallback_without_lang=args.fallback_without_lang,
    )
    if args.json:
        print_json(result)
    elif result["verified"]:
        print(f"RSON восстановлен: {result['destination']}")
        print(f"Объектов: {result['objects']}")
        print("Проверочный цикл SCR -> RSON -> SCR: пройден")
        print(f"SHA-256 RSON: {result['destination_sha256']}")
        for warning in result.get("language_warnings", []):
            print(f"WARNING {warning['code']}: {warning['message']}")
        if result.get("lang_import", {}).get("fallback_used"):
            print("Lang.dat не импортирован: выполнен явно разрешённый fallback без диалогов")
    else:
        print(f"RSON не опубликован: {result['error']['message']}")
        for phase in result["phases"]:
            print(f"  {phase['status'].upper():7} {phase['name']} ({phase['seconds']:.3f} с)")
        if result.get("unverified_path"):
            print(f"Непроверенная копия сохранена явно: {result['unverified_path']}")
    if result["verified"]:
        return 0
    return 1 if result.get("operational_failure") else 2


def cmd_script_compare_scr(args: argparse.Namespace) -> int:
    result = Toolchain(args.tools_root).compare_scr(
        args.left,
        args.right,
        left_lang_dat=args.left_lang_dat,
        right_lang_dat=args.right_lang_dat,
        decompile_timeout=args.decompile_timeout,
        roundtrip_timeout=args.roundtrip_timeout,
        deep_roundtrip=args.deep_roundtrip,
        fallback_without_lang=args.fallback_without_lang,
        max_diff_lines=args.max_diff_lines,
    )
    if args.json:
        print_json(result)
    elif not result["verified"]:
        print("Сравнение неполное: хотя бы один SCR не прошёл проверочный round-trip.")
    else:
        comparison = result["comparison"]
        print(f"Структурные метаданные совпадают: {'да' if comparison['metadata_match'] else 'нет'}")
        print(f"Изменённых блоков кода: {len(comparison['changed_blocks'])}")
        runtime = comparison["runtime_issues"]
        print(f"Runtime-замечания: +{len(runtime['added'])}, -{len(runtime['resolved'])}, ={len(runtime['unchanged'])}")
        update_issues = comparison["update_issues"]
        print(f"Риски обновления сохранений: {len(update_issues)}")
        for issue in update_issues:
            print(f"  {issue['severity'].upper()} {issue['code']}: {issue['message']}")
    if result["verified"]:
        return 0
    return 1 if result.get("operational_failure") else 2


def cmd_script_inspect_scr(args: argparse.Namespace) -> int:
    result = inspect_scr(args.source)
    if args.json:
        print_json(result)
    else:
        print(f"SCR: {result['name']}; версия {result['version']}; размер {human_size(result['size'])}")
        print(f"Версия SCR поддерживается ModKit/RScript: {'да' if result['supported_version'] else 'НЕТ'}")
        print(f"Найдено UTF-16 строк: {result['utf16_strings']}")
        for signature in result["event_signatures"]:
            print(f"События: {signature}")
        for line in result["code_samples"][:10]:
            print(f"  {line}")
    return 0 if result["supported_version"] else 2


def cmd_script_audit_mod(args: argparse.Namespace) -> int:
    root = Path(args.mod).resolve()
    chain = Toolchain(args.tools_root)
    issues: list[dict[str, Any]] = []
    scripts = sorted((root / "DATA" / "Script").glob("*.scr")) if (root / "DATA" / "Script").is_dir() else []
    scr_info = []
    for path in scripts:
        try:
            info = inspect_scr(path)
            scr_info.append(info)
            if not info["supported_version"]:
                issues.append({"severity": "error", "code": "scr-version", "message": f"{path.name}: версия SCR {info['version']} не поддерживается"})
            for severity, code, message in scr_structure_issues(info["structure"]):
                issues.append({"severity": severity, "code": code, "message": f"{path.name}: {message}"})
        except Exception as exc:
            issues.append({"severity": "error", "code": "scr-invalid", "message": f"{path.name}: {exc}"})

    main_dat = root / "CFG" / "Main.dat"
    registrations: dict[str, list[str]] = {}
    if scripts and not main_dat.is_file():
        issues.append({"severity": "error", "code": "main-dat-missing", "message": "Есть SCR, но отсутствует CFG/Main.dat с регистрацией Data/Script"})
    elif main_dat.is_file():
        with tempfile.TemporaryDirectory(prefix="srhd-script-audit-") as name:
            exported = Path(name) / "Main.txt"
            try:
                chain.convert_dat(main_dat, exported)
                document = load_blockpar(exported)
                try:
                    script_node = document.find_node("Data/Script")
                    for param in script_node.parameters:
                        registrations.setdefault(param.key.casefold(), []).append(param.value)
                except KeyError:
                    if scripts:
                        issues.append({"severity": "error", "code": "script-section-missing", "message": "В CFG/Main.dat отсутствует блок Data/Script"})
            except Exception as exc:
                issues.append({"severity": "error", "code": "main-dat-invalid", "message": str(exc)})
    for path in scripts:
        values = registrations.get(path.stem.casefold(), [])
        expected = f"script.{path.stem}".casefold()
        if main_dat.is_file() and not any(
            re.search(
                rf"(?<![A-Za-z0-9_.]){re.escape(expected)}(?![A-Za-z0-9_.])",
                value.casefold(),
            )
            is not None
            for value in values
        ):
            issues.append({"severity": "error", "code": "scr-unregistered", "message": f"{path.name} не зарегистрирован как {path.stem}=...,Script.{path.stem}"})

    rson_files = sorted(
        (item for item in iter_files(root) if item.suffix.casefold() == ".rson"),
        key=lambda item: str(item).casefold(),
    )
    valid_rsons: list[str] = []
    valid_script_names: set[str] = set()
    for path in rson_files:
        try:
            project = load_rson(path)
            project_issues = project.validate(rscript_profile=chain._rscript_cli_profile())
            if project_issues:
                issues.append({"severity": "error", "code": "rson-invalid", "message": f"{path.relative_to(root)}: {project_issues[0].message}"})
            else:
                valid_rsons.append(str(path))
                if project.name.strip():
                    valid_script_names.add(project.name.casefold())
        except Exception as exc:
            issues.append({"severity": "error", "code": "rson-json", "message": f"{path.relative_to(root)}: {exc}"})
    for script in scripts:
        if script.stem.casefold() not in valid_script_names:
            issues.append(
                {
                    "severity": "warning",
                    "code": "rson-source-missing",
                    "message": (
                        f"Для {script.name} не найден валидный RSON с тем же ScriptName; "
                        "восстановите его отдельной командой script decompile"
                    ),
                }
            )
    misplaced = root / "DATA" / "Main.dat"
    if misplaced.is_file():
        issues.append({"severity": "error", "code": "main-dat-misplaced", "message": "DATA/Main.dat расположен неверно; конфигурационный Main.dat должен находиться в CFG/Main.dat"})

    runtime_lint = _runtime_lint_target(root, tools_root=args.tools_root)
    issues.extend(runtime_lint["issues"])
    artifact_lint = _script_artifact_lint_target(
        root,
        tools_root=args.tools_root,
        scripts=scripts,
        registrations=registrations,
        install_subpath=getattr(args, "prefix", None),
    )
    issues.extend(artifact_lint["issues"])
    text_lint = _game_text_lint_target(root, tools_root=args.tools_root)
    issues.extend(text_lint["issues"])

    result = {
        "mod": str(root),
        "scripts": scr_info,
        "rson_projects": valid_rsons,
        "registrations": registrations,
        "runtime_lint": {
            "rson": runtime_lint["rson"],
            "main": runtime_lint["main"],
            "cachedata": runtime_lint["cachedata"],
            "module_info": runtime_lint["module_info"],
        },
        "artifact_lint": {
            "cachedata": artifact_lint["cachedata"],
            "language": artifact_lint["language"],
        },
        "text_lint": {
            "checked": text_lint["checked"],
        },
        "issues": issues,
    }
    if args.json:
        print_json(result)
    else:
        print(f"SCR: {len(scr_info)}; корректных RSON: {len(valid_rsons)}; регистраций: {len(registrations)}")
        if not issues:
            print("Проблем в скриптовой части не найдено.")
        for issue in issues:
            suffix = f" [{issue['path']}" if issue.get("path") else ""
            if issue.get("location"):
                suffix += f": {issue['location']}"
            if suffix:
                suffix += "]"
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}{suffix}")
            if issue.get("evidence"):
                print(f"         {issue['evidence']}")
    return 2 if any(item["severity"] == "error" for item in issues) else 0


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("Операция прервана.", file=sys.stderr)
        return 130
    except Exception as exc:
        if getattr(args, "json", False):
            if callable(getattr(exc, "as_dict", None)):
                print_json(exc.as_dict())
            else:
                print_json(
                    {
                        "schema": "srhd-modkit-error-v1",
                        "status": "failed",
                        "error": {
                            "type": type(exc).__name__,
                            "message": str(exc),
                            "path": str(getattr(exc, "filename", "") or "") or None,
                        },
                    }
                )
            return 1
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
