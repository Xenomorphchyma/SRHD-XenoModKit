from __future__ import annotations

import argparse
from pathlib import Path

from .cli_output import print_json
from .native_loader import (
    initialize_native_mod,
    inspect_native_dll,
    validate_native_mod,
)


def cmd_native_log(args: argparse.Namespace) -> int:
    from .native_settings import settings_log
    result = settings_log(args.log, args.session)
    if args.json:
        print_json(result)
    else:
        print(f"XenoNativeLoader {result['version']} / {result['session']}")
        if not result["plugins"]:
            print("Нет данных settings_policy. Откройте настройки модов в игре с загрузчиком 0.8.4.")
        for plugin, groups in result["plugins"].items():
            print(plugin)
            print("  Без перезапуска: " + (", ".join(groups["live"]) or "—"))
            print("  С перезапуском: " + (", ".join(groups["restart"]) or "—"))
            if groups.get("new_game_only"):
                print("  Только для новой игры: " + ", ".join(groups["new_game_only"]))
        for event in result["events"]:
            print(event)
    return 0


def cmd_native_inspect(args: argparse.Namespace) -> int:
    result = inspect_native_dll(args.dll).as_dict()
    if args.json:
        print_json(result)
    else:
        print(f"DLL: {result['path']}")
        print(f"SettingsV1: {result['settings_export']}  XENO_DEFAULT_INI: {result['embedded_defaults']}  XENO_MANIFEST_INI: {result['embedded_manifest']}")
        print(f"Архитектура: {result['architecture']} {result['pe_kind']}")
        print(f"Экспорты: {', '.join(result['exports']) or '—'}")
    return 0


def cmd_native_validate(args: argparse.Namespace) -> int:
    report = validate_native_mod(args.mod)
    result = report.as_dict()
    if args.json:
        print_json(result)
    else:
        print(
            f"Native plugins: {result['summary']['plugins']}; "
            f"ошибок: {result['summary']['errors']}; предупреждений: {result['summary']['warnings']}"
        )
        for plugin in result["plugins"]:
            if plugin["pe"]:
                print(f"{Path(plugin['dll']).name}  SettingsV1={plugin['pe']['settings_export']}  "
                      f"XENO_DEFAULT_INI={plugin['pe']['embedded_defaults']}")
                if plugin["pe"]["embedded_manifest"]:
                    print("  Встроенный манифест XENO_MANIFEST_INI")
                scoped = [row["name"] for row in plugin["settings"] if row.get("new_game_only_hint")]
                if scoped:
                    print("  Только для новой игры (по исходникам): " + ", ".join(scoped))
        if result["plugins"]:
            print(f"Минимальная версия загрузчика  {result['loader']['minimum_version']}")
        for issue in result["issues"]:
            print(f"{issue['severity'].upper()} {issue['code']}: {issue['message']}  {issue['path']}")
    return 0 if report.valid else 1


def cmd_native_init(args: argparse.Namespace) -> int:
    result = initialize_native_mod(
        args.mod,
        plugin_id=args.id,
        name=args.name,
        version=args.plugin_version,
        description=args.description,
        author=args.author,
        capability=args.capability,
        settings=args.settings,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Создан XenoNativeLoader plugin-проект: {result['root']}")
        for command in result["next"]:
            print(command)
    return 0
