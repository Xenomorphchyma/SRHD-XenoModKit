from __future__ import annotations

import argparse

from .cli_output import human_size, print_json
from .project import build_project, deploy_project, load_project, publish_project
from .project_ops import clean_project, doctor_project, initialize_project, plan_project
from .upgrade import check_upgrade


def cmd_project_validate(args: argparse.Namespace) -> int:
    project = load_project(args.project)
    if args.json:
        print_json(project.as_dict())
    else:
        print(f"Проект: {project.name}")
        print(f"Конфигурация: {project.path}")
        print(f"Корень мода: {project.mod_root}")
        print(f"Варианты: {', '.join(project.as_dict()['variants']) or 'default'}")
        print(f"Артефакты: {len(project.artifacts)}; цели: {len(project.targets)}")
    return 0


def cmd_project_init(args: argparse.Namespace) -> int:
    result = initialize_project(
        args.mod,
        output=args.output,
        name=args.name,
        prefix=args.prefix,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Создан черновик: {result['output']}")
        print(f"Найдено артефактов: {result['summary']['artifacts']}")
        for issue in result["issues"]:
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}")
    return 0


def cmd_project_plan(args: argparse.Namespace) -> int:
    result = plan_project(args.project, variant=args.variant, tools_root=args.tools_root)
    if args.json:
        print_json(result)
    else:
        print(f"Проект: {result['project']}; вариант: {result['variant']}")
        print(f"Build: {result['destinations']['build']}")
        if result["destinations"].get("release"):
            print(f"ZIP: {result['destinations']['release']}")
        for target in result["destinations"]["targets"]:
            if target["status"] == "configured":
                print(f"Цель {target['name']}: {target['destination']}")
            else:
                print(f"Цель {target['name']}: не настроена ({target['reason']})")
        for artifact in result["artifacts"]:
            reasons = ", ".join(artifact.get("reasons", []))
            print(
                f"{'CACHE' if artifact.get('cache') == 'hit' else 'BUILD':5} "
                f"{artifact['id']} ({artifact['kind']}){': ' + reasons if reasons else ''}"
            )
        print("Игровой состав:")
        for path in result["files"]["game"]:
            print(f"  {path}")
        for path in result["files"]["embedded"]:
            print(f"Встроить в DLL  {path}")
        if result["files"]["excluded"]:
            print("Исключены из выпуска:")
            for path in result["files"]["excluded"]:
                print(f"  {path}")
        for issue in result["issues"]:
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}")
    return 2 if result["blocked"] else 0


def cmd_project_doctor(args: argparse.Namespace) -> int:
    result = doctor_project(args.project, variant=args.variant, tools_root=args.tools_root)
    if args.json:
        print_json(result)
    else:
        print(f"Проект исправен: {'да' if result['healthy'] else 'НЕТ'}")
        print(
            f"Кэш: {result['cache']['files']} файлов, "
            f"{human_size(result['cache']['bytes'])}; "
            f"оставшихся workspace: {len(result['workspaces'])}"
        )
        for issue in result["issues"]:
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}")
    return 0 if result["healthy"] else 2


def cmd_project_clean(args: argparse.Namespace) -> int:
    result = clean_project(
        args.project,
        apply=args.apply,
        build=args.build,
        cache=args.cache,
    )
    if args.json:
        print_json(result)
    else:
        action = "Удалено" if args.apply else "Найдено; для удаления добавьте --apply"
        print(
            f"{action}: {result['summary']['candidates']} каталогов, "
            f"{result['summary']['files']} файлов, {human_size(result['summary']['bytes'])}"
        )
        for item in result["removed"] if args.apply else result["planned"]:
            print(item if isinstance(item, str) else item["path"])
    return 0


def cmd_project_build(args: argparse.Namespace) -> int:
    result = build_project(
        args.project,
        variant=args.variant,
        use_cache=not args.no_cache,
        tools_root=args.tools_root,
        warnings_as_errors=args.warnings_as_errors,
        allow=args.allow,
    )
    if args.json:
        print_json(result.as_dict())
    else:
        print(f"Собрано: {result.output}")
        print(f"Вариант: {result.variant}; артефактов: {len(result.artifacts)}")
        print(f"Кэш: {result.cache_hits} попаданий, {result.cache_misses} новых сборок")
        maintenance = result.provenance.get("cache", {}).get("maintenance", {})
        if maintenance.get("removed_entries") or maintenance.get("stale_temporaries"):
            print(
                "Очистка кэша: "
                f"{maintenance.get('removed_entries', 0)} устаревших записей, "
                f"{human_size(int(maintenance.get('removed_bytes', 0)))} освобождено"
            )
        print(f"Provenance: {result.provenance_path}")
    return 0


def cmd_project_deploy(args: argparse.Namespace) -> int:
    result = deploy_project(
        args.project,
        variant=args.variant,
        target=args.target,
        dry_run=args.dry_run,
        use_cache=not args.no_cache,
        tools_root=args.tools_root,
        warnings_as_errors=args.warnings_as_errors,
        allow=args.allow,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Проект: {result['project']}; variant: {result['variant']}")
        if args.dry_run:
            plan = result["plan"]
            print(
                f"Dry-run: +{plan['summary']['added']} ~{plan['summary']['changed']} "
                f"-{plan['summary']['removed']}; цель {plan['destination']}"
            )
        else:
            print(f"Развёрнуто: {result['deploy']['destination']}")
        for path in result["plan"]["preserved"]:
            print(f"Сохранить настройки  {path}")
        for path in result["plan"]["removed"]:
            if path.casefold().endswith(".ini"):
                print(f"Удаление INI  {path}")
    return 0


def cmd_project_publish(args: argparse.Namespace) -> int:
    result = publish_project(
        args.project,
        variant=args.variant,
        output=args.output,
        targets=args.target if args.target else None,
        use_cache=not args.no_cache,
        tools_root=args.tools_root,
        warnings_as_errors=args.warnings_as_errors,
        allow=args.allow,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Архив: {result['release']['output']}")
        print(f"SHA-256: {result['release']['sha256']}")
        print(f"Развёрнуто целей: {len(result['deployments'])}")
        print(f"Отчёт: {result['report']}")
    return 0


def cmd_release_upgrade_check(args: argparse.Namespace) -> int:
    result = check_upgrade(
        args.old,
        args.new,
        tools_root=args.tools_root,
        deep_scripts=args.deep_scripts,
        audit=not args.no_audit,
    )
    if args.json:
        print_json(result)
    else:
        summary = result["summary"]
        print(
            f"Обновление: ошибок {summary['errors']}, предупреждений {summary['warnings']}; "
            f"файлов +{summary['added_files']} ~{summary['changed_files']} -{summary['removed_files']}"
        )
        for issue in result["issues"]:
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}")
    return 0 if result["compatible"] else 2
