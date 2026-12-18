from __future__ import annotations

import argparse

from . import __version__
from .cli_output import parse_size
from .rangers_exe import (
    HOOKS_SCHEMA,
)
from .resources import (
    PKG_GAME_CHUNK_SIZE,
)


def build_parser() -> argparse.ArgumentParser:
    from . import cli as commands

    parser = argparse.ArgumentParser(prog="srhd", description="Инструменты для модов Space Rangers HD")
    parser.add_argument("--version", action="version", version=f"SRHD ModKit {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    _inspection(sub, commands)
    _release(sub, commands)
    _project(sub, commands)
    _language(sub, commands)
    _native(sub, commands)
    _assets(sub, commands)
    _data(sub, commands)
    _script(sub, commands)
    return parser


def _inspection(sub, commands):
    scan = sub.add_parser("scan", help="Найти и описать моды")
    scan.add_argument("root")
    scan.add_argument("--max-depth", type=int)
    scan.add_argument("--json", action="store_true")
    scan.set_defaults(func=commands.cmd_scan)

    info = sub.add_parser("info", help="Прочитать ModuleInfo.txt")
    info.add_argument("mod")
    info.add_argument("--json", action="store_true")
    info.set_defaults(func=commands.cmd_info)

    validate = sub.add_parser("validate", help="Проверить мод или коллекцию")
    validate.add_argument("root")
    validate.add_argument("--json", action="store_true")
    validate.set_defaults(func=commands.cmd_validate)

    audit = sub.add_parser("audit", help="Универсально проверить мод или коллекцию")
    audit.add_argument("target")
    audit.add_argument("--profile", choices=("dev", "release"), default="dev")
    audit.add_argument(
        "--prefix",
        help="Точный путь мода внутри Mods, например Miscellaneous/ExpRC; без него "
        "путь установки из CacheData проверить нельзя и выдаётся предупреждение",
    )
    audit.add_argument(
        "--sources",
        help="Каталог с читаемыми исходниками мода (например src рядом с папкой мода); "
        "его RSON подключаются к проверке, чтобы SCR сверялся с исходником, а не "
        "проверялся только бинарно",
    )
    audit.add_argument("--allow", action="append", default=[], help="Подавить CODE или CODE:GLOB с записью в отчёт")
    audit.add_argument("--warnings-as-errors", action="store_true")
    audit.add_argument(
        "--require-complete",
        action="store_true",
        help="Завершаться с кодом 2, если аудит честно отметил неполное покрытие",
    )
    audit.add_argument("--tools-root")
    audit.add_argument("--json", action="store_true")
    audit.add_argument("--verbose", action="store_true", help="Вывести все повторяющиеся предупреждения")
    audit.set_defaults(func=commands.cmd_audit)


def _release(sub, commands):
    release = sub.add_parser("release", help="Проверить и собрать безопасный релиз")
    release_sub = release.add_subparsers(dest="release_command", required=True)

    release_check = release_sub.add_parser("check", help="Запустить полный релизный аудит")
    release_check.add_argument("mod")
    release_check.add_argument(
        "--prefix",
        help="Точный путь мода внутри Mods и ZIP, например OtherMods/MyMod",
    )
    release_check.add_argument("--sources", help="Каталог с внешними RSON-исходниками этого мода")
    release_check.add_argument("--allow", action="append", default=[])
    release_check.add_argument("--warnings-as-errors", action="store_true")
    release_check.add_argument("--require-complete", action="store_true")
    release_check.add_argument("--tools-root")
    release_check.add_argument("--json", action="store_true")
    release_check.add_argument("--verbose", action="store_true", help="Вывести все повторяющиеся предупреждения")
    release_check.set_defaults(func=commands.cmd_release_check)

    release_build = release_sub.add_parser("build", help="Собрать и повторно проверить ZIP-релиз")
    release_build.add_argument("mod")
    release_build.add_argument("output")
    release_build.add_argument(
        "--prefix",
        help="Точный путь мода внутри Mods и ZIP, например OtherMods/MyMod",
    )
    release_build.add_argument("--sources", help="Каталог с внешними RSON-исходниками этого мода")
    release_build.add_argument("--exclude", action="append", default=[])
    release_build.add_argument("--allow", action="append", default=[])
    release_build.add_argument("--warnings-as-errors", action="store_true")
    release_build.add_argument("--require-complete", action="store_true")
    release_build.add_argument("--overwrite", action="store_true")
    release_build.add_argument(
        "--strip-sources",
        action="store_true",
        help="Не включать SOURCE/SOURCES и известные RScript-исходники",
    )
    release_build.add_argument("--tools-root")
    release_build.add_argument("--json", action="store_true")
    release_build.set_defaults(func=commands.cmd_release_build)

    release_plan = release_sub.add_parser(
        "plan",
        help="Показать точный план развёртывания без изменения целевой папки",
    )
    release_plan.add_argument("mod", help="Корень готового мода с ModuleInfo.txt")
    release_plan.add_argument("destination_root", help="Папка Mods игры либо корень Builds")
    release_plan.add_argument(
        "--prefix",
        help="Точный путь внутри destination_root, например OtherMods/MyMod",
    )
    release_plan.add_argument("--sources", help="Каталог с внешними RSON-исходниками этого мода")
    release_plan.add_argument("--exclude", action="append", default=[])
    release_plan.add_argument("--allow", action="append", default=[])
    release_plan.add_argument("--warnings-as-errors", action="store_true")
    release_plan.add_argument("--require-complete", action="store_true")
    release_plan.add_argument(
        "--include-sources",
        action="store_true",
        help="Сохранить SOURCE/SOURCES и известные исходники",
    )
    release_plan.add_argument("--tools-root")
    release_plan.add_argument("--json", action="store_true")
    release_plan.set_defaults(func=commands.cmd_release_plan)

    release_deploy = release_sub.add_parser(
        "deploy",
        help="Проверить и развернуть игровую папку мода без слияния со старой",
    )
    release_deploy.add_argument("mod", help="Корень готового мода с ModuleInfo.txt")
    release_deploy.add_argument("destination_root", help="Папка Mods игры либо корень Builds")
    release_deploy.add_argument(
        "--prefix",
        help="Точный путь внутри destination_root, например OtherMods/MyMod",
    )
    release_deploy.add_argument("--sources", help="Каталог с внешними RSON-исходниками этого мода")
    release_deploy.add_argument("--exclude", action="append", default=[])
    release_deploy.add_argument("--allow", action="append", default=[])
    release_deploy.add_argument("--warnings-as-errors", action="store_true")
    release_deploy.add_argument("--require-complete", action="store_true")
    release_deploy.add_argument(
        "--include-sources",
        action="store_true",
        help="Сохранить SOURCE/SOURCES и известные RScript-исходники (по умолчанию исключаются)",
    )
    release_deploy.add_argument(
        "--overwrite",
        action="store_true",
        help="Полностью заменить существующую целевую папку после staging-проверки",
    )
    release_deploy.add_argument(
        "--dry-run",
        action="store_true",
        help="Только показать добавляемые, изменяемые, удаляемые и исключённые файлы",
    )
    release_deploy.add_argument("--tools-root")
    release_deploy.add_argument("--json", action="store_true")
    release_deploy.set_defaults(func=commands.cmd_release_deploy)

    release_rollback = release_sub.add_parser(
        "rollback",
        help="Восстановить сохранённую копию прерванного развёртывания",
    )
    release_rollback.add_argument("target", help="Точная целевая папка мода")
    release_rollback.add_argument("--json", action="store_true")
    release_rollback.set_defaults(func=commands.cmd_release_rollback)

    release_cleanup = release_sub.add_parser(
        "cleanup-transactions",
        help="Показать или явно удалить завершённые транзакции развёртывания",
    )
    release_cleanup.add_argument("root", help="Корень Builds, Mods или родитель целевого мода")
    release_cleanup.add_argument(
        "--apply",
        action="store_true",
        help="Фактически удалить безопасные завершённые транзакции",
    )
    release_cleanup.add_argument(
        "--force",
        action="store_true",
        help="С --apply удалить также транзакции с сохранённой резервной копией",
    )
    release_cleanup.add_argument("--json", action="store_true")
    release_cleanup.set_defaults(func=commands.cmd_release_cleanup_transactions)

    release_upgrade = release_sub.add_parser(
        "upgrade-check",
        help="Свести проверки совместимости обновления старой и новой версии мода",
    )
    release_upgrade.add_argument("old", help="Каталог старой версии мода")
    release_upgrade.add_argument("new", help="Каталог новой версии мода")
    release_upgrade.add_argument("--deep-scripts", action="store_true", help="Выполнить медленный SCR round-trip")
    release_upgrade.add_argument("--no-audit", action="store_true", help="Не запускать полный release-аудит обеих папок")
    release_upgrade.add_argument("--tools-root")
    release_upgrade.add_argument("--json", action="store_true")
    release_upgrade.set_defaults(func=commands.cmd_release_upgrade_check)


def _project(sub, commands):
    project = sub.add_parser("project", help="Собрать, проверить и выпустить мод по srhd-modkit.toml")
    project_sub = project.add_subparsers(dest="project_command", required=True)

    project_init = project_sub.add_parser("init", help="Создать консервативный черновик проекта из готового мода")
    project_init.add_argument("mod")
    project_init.add_argument("--output")
    project_init.add_argument("--name")
    project_init.add_argument("--prefix")
    project_init.add_argument("--overwrite", action="store_true")
    project_init.add_argument("--json", action="store_true")
    project_init.set_defaults(func=commands.cmd_project_init)

    project_validate = project_sub.add_parser("validate", help="Проверить конфигурацию проекта")
    project_validate.add_argument("project", nargs="?", default=".")
    project_validate.add_argument("--json", action="store_true")
    project_validate.set_defaults(func=commands.cmd_project_validate)

    project_plan = project_sub.add_parser("plan", help="Показать сборку, кэш и точный игровой состав без компиляции")
    project_plan.add_argument("project", nargs="?", default=".")
    project_plan.add_argument("--variant")
    project_plan.add_argument("--tools-root")
    project_plan.add_argument("--json", action="store_true")
    project_plan.set_defaults(func=commands.cmd_project_plan)

    project_doctor = project_sub.add_parser("doctor", help="Проверить инструменты, пути, кэш и служебные каталоги")
    project_doctor.add_argument("project", nargs="?", default=".")
    project_doctor.add_argument("--variant")
    project_doctor.add_argument("--tools-root")
    project_doctor.add_argument("--json", action="store_true")
    project_doctor.set_defaults(func=commands.cmd_project_doctor)

    project_clean = project_sub.add_parser("clean", help="Показать очистку; удалять только с явным --apply")
    project_clean.add_argument("project", nargs="?", default=".")
    project_clean.add_argument("--build", action="store_true", help="Также включить build_root")
    project_clean.add_argument("--cache", action="store_true", help="Также включить cache_root")
    project_clean.add_argument("--apply", action="store_true", help="Выполнить показанное удаление")
    project_clean.add_argument("--json", action="store_true")
    project_clean.set_defaults(func=commands.cmd_project_clean)

    project_build = project_sub.add_parser("build", help="Собрать проверенную игровую папку варианта")
    project_build.add_argument("project", nargs="?", default=".")
    project_build.add_argument("--variant")
    project_build.add_argument("--no-cache", action="store_true")
    project_build.add_argument("--allow", action="append", default=[])
    project_build.add_argument("--warnings-as-errors", action="store_true")
    project_build.add_argument("--tools-root")
    project_build.add_argument("--json", action="store_true")
    project_build.set_defaults(func=commands.cmd_project_build)

    project_deploy = project_sub.add_parser("deploy", help="Собрать и развернуть выбранный вариант")
    project_deploy.add_argument("project", nargs="?", default=".")
    project_deploy.add_argument("--variant")
    project_deploy.add_argument("--target", help="Имя цели из [targets]; иначе default_target")
    project_deploy.add_argument("--dry-run", action="store_true")
    project_deploy.add_argument("--no-cache", action="store_true")
    project_deploy.add_argument("--allow", action="append", default=[])
    project_deploy.add_argument("--warnings-as-errors", action="store_true")
    project_deploy.add_argument("--tools-root")
    project_deploy.add_argument("--json", action="store_true")
    project_deploy.set_defaults(func=commands.cmd_project_deploy)

    project_publish = project_sub.add_parser(
        "publish",
        help="Из одной проверенной сборки создать ZIP, отчёты и игровые папки",
    )
    project_publish.add_argument("project", nargs="?", default=".")
    project_publish.add_argument("--variant")
    project_publish.add_argument("--output", help="Путь ZIP; иначе используется [publish].output")
    project_publish.add_argument("--target", action="append", default=[], help="Цель из [targets]; можно повторять")
    project_publish.add_argument("--no-cache", action="store_true")
    project_publish.add_argument("--allow", action="append", default=[])
    project_publish.add_argument("--warnings-as-errors", action="store_true")
    project_publish.add_argument("--tools-root")
    project_publish.add_argument("--json", action="store_true")
    project_publish.set_defaults(func=commands.cmd_project_publish)


def _language(sub, commands):
    lang = sub.add_parser("lang", help="Извлечь, собрать и сверить игровые языковые DAT")
    lang_sub = lang.add_subparsers(dest="lang_command", required=True)

    lang_extract = lang_sub.add_parser("extract", help="Преобразовать Lang.dat в Lang.txt")
    lang_extract.add_argument("source")
    lang_extract.add_argument("output")
    lang_extract.add_argument("--overwrite", action="store_true")
    lang_extract.add_argument("--tools-root")
    lang_extract.add_argument("--json", action="store_true")
    lang_extract.set_defaults(func=commands.cmd_lang_extract)

    lang_build = lang_sub.add_parser("build", help="Собрать и семантически проверить Lang.dat")
    lang_build.add_argument("source")
    lang_build.add_argument("output")
    lang_build.add_argument("--overwrite", action="store_true")
    lang_build.add_argument("--tools-root")
    lang_build.add_argument("--json", action="store_true")
    lang_build.set_defaults(func=commands.cmd_lang_build)

    lang_diff = lang_sub.add_parser("diff", help="Сравнить ключи и значения двух Lang DAT/TXT")
    lang_diff.add_argument("left")
    lang_diff.add_argument("right")
    lang_diff.add_argument("--tools-root")
    lang_diff.add_argument("--json", action="store_true")
    lang_diff.set_defaults(func=commands.cmd_lang_diff)

    lang_coverage = lang_sub.add_parser("coverage", help="Проверить языки ModuleInfo, ключи, пустые значения и code stubs")
    lang_coverage.add_argument("mod")
    lang_coverage.add_argument("--base", help="Базовый язык из ModuleInfo, например Rus")
    lang_coverage.add_argument("--tools-root")
    lang_coverage.add_argument("--json", action="store_true")
    lang_coverage.set_defaults(func=commands.cmd_lang_coverage)

    lang_remap = lang_sub.add_parser(
        "remap",
        help="Перенести языки на новую нумерацию ключей Script.<имя>.<n> по текстам языка-эталона",
        description=(
            "Пересборка скрипта перенумеровывает ключи Script.<имя>.<n>, которыми "
            "CFG/<язык>/Lang.dat переопределяет тексты диалогов: Lang от прежнего SCR "
            "перестаёт их переопределять, и игра показывает текст, вшитый в сам SCR. "
            "Команда переносит языки на новую нумерацию, сопоставляя ключи по текстам "
            "языка-эталона: --truth — эталон в старой нумерации, --onto — он же в новой "
            "(Lang.dat/TXT или фрагмент number=value, который пишет script build --lang), "
            "--language — языки, которые надо согласовать с эталоном."
        ),
        epilog=(
            "Пример:\n"
            "  srhd.py lang remap --truth CFG/Rus/Lang.dat --onto rebuilt.fragment.txt --script Mod_MyMod --language CFG/Eng/Lang.dat --out-dir remapped --json\n"
            "Эталоном может быть любой язык: англоязычный мод подаёт в --truth английский (и его "
            "фрагмент), а русский и остальные идут в --language. Дубли текстов разводятся по "
            "порядку ключей; ключ без пары остаётся на месте и попадает в отчёт."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    lang_remap.add_argument(
        "--truth", required=True, help="Язык-эталон в старой нумерации (Lang.dat или Lang.txt)"
    )
    lang_remap.add_argument(
        "--onto",
        required=True,
        help="Тот же язык в новой нумерации: Lang.dat/TXT или фрагмент RScript (number=value)",
    )
    lang_remap.add_argument(
        "--script", help="Имя скрипта; обязательно, когда --onto — фрагмент RScript"
    )
    lang_remap.add_argument(
        "--placeholder-tokens",
        help="Слова-заполнители через запятую (planet,star,name), равнозначные <0>/<1> при сопоставлении",
    )
    lang_remap.add_argument(
        "--language",
        action="append",
        default=[],
        help="Согласуемый язык в старой нумерации; повторяйте для каждого языка",
    )
    lang_remap.add_argument("--out-dir", required=True, help="Куда положить перенесённые языки")
    lang_remap.add_argument("--overwrite", action="store_true")
    lang_remap.add_argument("--tools-root")
    lang_remap.add_argument("--json", action="store_true")
    lang_remap.set_defaults(func=commands.cmd_lang_remap)

    schema = sub.add_parser("schema", help="Показать и проверить машинные JSON Schema ModKit")
    schema_sub = schema.add_subparsers(dest="schema_command", required=True)
    schema_list = schema_sub.add_parser("list", help="Перечислить поставляемые схемы")
    schema_list.add_argument("--json", action="store_true")
    schema_list.set_defaults(func=commands.cmd_schema_list)
    schema_show = schema_sub.add_parser("show", help="Вывести JSON Schema")
    schema_show.add_argument("name")
    schema_show.set_defaults(func=commands.cmd_schema_show)
    schema_validate = schema_sub.add_parser("validate", help="Проверить JSON-отчёт по его полю schema")
    schema_validate.add_argument("document")
    schema_validate.add_argument("--name", help="Явно выбрать схему вместо поля schema")
    schema_validate.add_argument("--json", action="store_true")
    schema_validate.set_defaults(func=commands.cmd_schema_validate)


def _native(sub, commands):
    native = sub.add_parser(
        "native",
        help="Создать и проверить Host API V1 плагины XenoNativeLoader 0.6.5+ (проверено 0.8.0) без исполнения DLL",
    )
    native_sub = native.add_subparsers(dest="native_command", required=True)
    native_init = native_sub.add_parser(
        "init",
        help="Создать минимальный x86 plugin-проект и srhd-modkit.toml",
    )
    native_init.add_argument("mod", help="Новая корневая папка мода")
    native_init.add_argument("--id", required=True, help="Уникальный ABI id и базовое имя DLL")
    native_init.add_argument("--name", help="Name в ModuleInfo; по умолчанию равен id")
    native_init.add_argument("--plugin-version", default="0.1.0")
    native_init.add_argument("--description", default="Space Rangers HD native plugin")
    native_init.add_argument("--author", default="Xenomorphchyma")
    native_init.add_argument(
        "--capability",
        choices=("none", "galaxy-generator"),
        default="none",
    )
    native_init.add_argument("--settings", "--live-settings", action="store_true",
                             help="Добавить SettingsV1 и встроенный INI для XenoNativeLoader 0.8.4")
    native_init.add_argument("--overwrite", action="store_true")
    native_init.add_argument("--json", action="store_true")
    native_init.set_defaults(func=commands.cmd_native_init)

    native_log = native_sub.add_parser("log", help="Режим применения настроек по XenoNative.log")
    native_log.add_argument("log")
    native_log.add_argument("--session", help="ID сессии, по умолчанию последняя")
    native_log.add_argument("--json", action="store_true")
    native_log.set_defaults(func=commands.cmd_native_log)

    native_inspect = native_sub.add_parser(
        "inspect",
        help="Статически показать PE32/x86 и exports DLL, не загружая её",
    )
    native_inspect.add_argument("dll")
    native_inspect.add_argument("--json", action="store_true")
    native_inspect.set_defaults(func=commands.cmd_native_inspect)

    native_validate = native_sub.add_parser(
        "validate",
        help="Проверить automatic/manifest discovery и ABI всех plugin-DLL мода",
    )
    native_validate.add_argument("mod")
    native_validate.add_argument("--json", action="store_true")
    native_validate.set_defaults(func=commands.cmd_native_validate)

    exe = sub.add_parser(
        "exe",
        help="Различать сборки Rangers.exe, проверять сигнатуры хуков и переносить их на новый EXE",
    )
    exe_sub = exe.add_subparsers(dest="exe_command", required=True)
    exe_identify = exe_sub.add_parser(
        "identify", help="Определить сборку и профиль кода ($O- legacy / $O+ optimized)"
    )
    exe_identify.add_argument("exe", nargs="+", help="EXE или папка с EXE")
    exe_identify.add_argument("--json", action="store_true")
    exe_identify.set_defaults(func=commands.cmd_exe_identify)

    exe_scan = exe_sub.add_parser("scan", help="Найти байтовую сигнатуру в исполняемом коде")
    exe_scan.add_argument("exe", nargs="+", help="EXE или папка с EXE")
    exe_scan.add_argument(
        "--pattern", required=True, help='"8B 45 ?? 89", "8B45??89" или C-список "{0x8B, -1}"'
    )
    exe_scan.add_argument("--limit", type=int, default=50)
    exe_scan.add_argument("--json", action="store_true")
    exe_scan.set_defaults(func=commands.cmd_exe_scan)

    def add_site(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--va", help="Адрес места хука, например 0x0079CBFF")
        parser.add_argument("--name", help="Имя функции из --symbols вместо --va")
        parser.add_argument("--offset", type=lambda v: int(v, 0), default=0, help="Смещение от начала функции")
        parser.add_argument(
            "--symbols",
            help="Карта функций именно этого EXE (формат native_ranges.json проекта SpaceRangersHD_decomp)",
        )

    exe_sig = exe_sub.add_parser(
        "sig", help="Построить кратчайшую уникальную сигнатуру с маской адресов из .reloc"
    )
    exe_sig.add_argument("exe")
    add_site(exe_sig)
    exe_sig.add_argument("--min-length", type=int, default=12)
    exe_sig.add_argument("--max-length", type=int, default=160)
    exe_sig.add_argument("--json", action="store_true")
    exe_sig.set_defaults(func=commands.cmd_exe_sig)

    exe_probe = exe_sub.add_parser(
        "probe", help="Проверить сигнатуры плагина (из исходника или манифеста) на нескольких EXE"
    )
    exe_probe.add_argument("exe", nargs="+", help="EXE или папка с EXE")
    exe_probe.add_argument(
        "--source", action="append", help="C/C++-исходник с массивами сигнатур (-1 или маска \"xx?x\")"
    )
    exe_probe.add_argument("--hooks", action="append", help=f"JSON-манифест {HOOKS_SCHEMA}")
    exe_probe.add_argument(
        "--all-arrays", action="store_true", help="Брать все байтовые массивы, а не только *Pattern/*Signature"
    )
    exe_probe.add_argument("--min-length", type=int, default=8)
    exe_probe.add_argument("--json", action="store_true")
    exe_probe.set_defaults(func=commands.cmd_exe_probe)

    exe_port = exe_sub.add_parser(
        "port", help="Найти место хука из одной сборки в другой (тот же профиль — точно, иначе кандидаты)"
    )
    exe_port.add_argument("old", help="EXE, для которого адрес известен")
    exe_port.add_argument("new", nargs="+", help="Новый EXE или папка с EXE")
    add_site(exe_port)
    exe_port.add_argument("--json", action="store_true")
    exe_port.set_defaults(func=commands.cmd_exe_port)

    exe_symbol = exe_sub.add_parser("symbol", help="Найти функцию по имени или адресу в карте функций")
    exe_symbol.add_argument("symbols", help="native_ranges.json или совместимая карта")
    exe_symbol.add_argument("query", help="Часть имени (TScript.LoadFromBuffer) или адрес 0x...")
    exe_symbol.add_argument("--json", action="store_true")
    exe_symbol.set_defaults(func=commands.cmd_exe_symbol)


def _assets(sub, commands):
    compare = sub.add_parser("compare", help="Точно сравнить две папки")
    compare.add_argument("left")
    compare.add_argument("right")
    compare.add_argument("--json", action="store_true")
    compare.set_defaults(func=commands.cmd_compare)

    manifest = sub.add_parser("manifest", help="Построить SHA-256-манифест")
    manifest.add_argument("root")
    manifest.add_argument("--output", "-o")
    manifest.add_argument("--exclude", action="append", default=[])
    manifest.set_defaults(func=commands.cmd_manifest)

    duplicates = sub.add_parser("duplicates", help="Найти точные дубли")
    duplicates.add_argument("root")
    duplicates.add_argument("--min-size", type=parse_size, default=1)
    duplicates.add_argument("--json", action="store_true")
    duplicates.set_defaults(func=commands.cmd_duplicates)

    collisions = sub.add_parser("collisions", help="Найти одинаковые относительные пути в модах")
    collisions.add_argument("root")
    collisions.add_argument("--data-only", action="store_true")
    collisions.add_argument("--hash", action="store_true", help="Проверить, одинаково ли содержимое")
    collisions.add_argument("--json", action="store_true")
    collisions.set_defaults(func=commands.cmd_collisions)

    compat = sub.add_parser("compat", help="Проверить совместимость активного набора модов")
    compat.add_argument("config", help="Путь к Mods/ModCFG.txt")
    compat.add_argument("--mods-root", required=True)
    compat.add_argument("--tools-root")
    compat.add_argument("--json", action="store_true")
    compat.set_defaults(func=commands.cmd_compat)

    pack = sub.add_parser("pack", help="Собрать воспроизводимый ZIP-релиз")
    pack.add_argument("mod")
    pack.add_argument("output")
    pack.add_argument("--prefix")
    pack.add_argument("--exclude", action="append", default=[])
    pack.add_argument("--json", action="store_true")
    pack.set_defaults(func=commands.cmd_pack)

    modcfg = sub.add_parser("modcfg", help="Прочитать и проверить ModCFG.txt без изменений")
    modcfg.add_argument("config")
    modcfg.add_argument("--mods-root")
    modcfg.add_argument("--json", action="store_true")
    modcfg.set_defaults(func=commands.cmd_modcfg)

    formats = sub.add_parser("formats", help="Распознать форматы и проверить сигнатуры")
    formats.add_argument("path")
    formats.add_argument("--hash", action="store_true", help="Добавить SHA-256 для одиночного файла")
    formats.add_argument("--json", action="store_true")
    formats.set_defaults(func=commands.cmd_formats)

    quest = sub.add_parser("quest", help="Нативная headless-работа с текстовыми квестами QM/QMM")
    quest_sub = quest.add_subparsers(dest="quest_command", required=True)

    quest_info = quest_sub.add_parser("info", help="Показать структуру и ресурсы квеста")
    quest_info.add_argument("source")
    quest_info.add_argument("--json", action="store_true")
    quest_info.set_defaults(func=commands.cmd_quest_info)

    quest_validate = quest_sub.add_parser("validate", help="Проверить граф, формулы и параметры квеста")
    quest_validate.add_argument("source")
    quest_validate.add_argument("--json", action="store_true")
    quest_validate.set_defaults(func=commands.cmd_quest_validate)

    quest_roundtrip = quest_sub.add_parser("roundtrip", help="Доказать семантический QM/QMM -> QMM цикл")
    quest_roundtrip.add_argument("source")
    quest_roundtrip.add_argument("--json", action="store_true")
    quest_roundtrip.set_defaults(func=commands.cmd_quest_roundtrip)

    quest_export = quest_sub.add_parser("export-json", help="Экспортировать редактируемую модель квеста в JSON")
    quest_export.add_argument("source")
    quest_export.add_argument("output")
    quest_export.add_argument("--overwrite", action="store_true")
    quest_export.add_argument("--json", action="store_true")
    quest_export.set_defaults(func=commands.cmd_quest_export_json)

    quest_build = quest_sub.add_parser("build", help="Собрать и повторно проверить QMM из JSON")
    quest_build.add_argument("source", help="JSON схемы srhd-modkit-quest-v1")
    quest_build.add_argument("output")
    quest_build.add_argument("--overwrite", action="store_true")
    quest_build.add_argument("--json", action="store_true")
    quest_build.set_defaults(func=commands.cmd_quest_build)

    resource = sub.add_parser("resource", help="Headless-анализ GI, GAI, HAI и PKG")
    resource_sub = resource.add_subparsers(dest="resource_command", required=True)

    resource_info = resource_sub.add_parser("info", help="Проверить заголовок и показать сводку ресурса")
    resource_info.add_argument("source")
    resource_info.add_argument("--json", action="store_true")
    resource_info.set_defaults(func=commands.cmd_resource_info)

    resource_list = resource_sub.add_parser("list", help="Показать слои GI, кадры GAI/HAI или файлы PKG")
    resource_list.add_argument("source")
    resource_list.add_argument("--json", action="store_true")
    resource_list.set_defaults(func=commands.cmd_resource_list)

    resource_verify = resource_sub.add_parser("verify", help="Глубоко проверить поддерживаемый ресурс")
    resource_verify.add_argument("source")
    resource_verify.add_argument("--json", action="store_true")
    resource_verify.set_defaults(func=commands.cmd_resource_verify)

    resource_extract = resource_sub.add_parser("extract", help="Извлечь GI-кадры GAI или содержимое PKG")
    resource_extract.add_argument("source")
    resource_extract.add_argument("output")
    resource_extract.add_argument("--overwrite", action="store_true")
    resource_extract.add_argument("--json", action="store_true")
    resource_extract.set_defaults(func=commands.cmd_resource_extract)

    resource_build_gai = resource_sub.add_parser("build-gai", help="Собрать GAI из GI-кадров и проверить результат")
    resource_build_gai.add_argument("frames", nargs="+", help="GI-файлы или каталоги с GI")
    resource_build_gai.add_argument("--output", "-o", required=True)
    resource_build_gai.add_argument("--template", help="Исходный GAI для сохранения подтверждённых полей")
    resource_build_gai.add_argument("--width", type=int)
    resource_build_gai.add_argument("--height", type=int)
    resource_build_gai.add_argument("--overwrite", action="store_true")
    resource_build_gai.add_argument("--json", action="store_true")
    resource_build_gai.set_defaults(func=commands.cmd_resource_build_gai)

    resource_build_pkg = resource_sub.add_parser("build-pkg", help="Собрать каталог в детерминированный PKG")
    resource_build_pkg.add_argument("source")
    resource_build_pkg.add_argument("output")
    resource_build_pkg.add_argument("--folder", dest="folders", action="append", help="Компонент пути внутри PKG; ключ повторяется")
    resource_build_pkg.add_argument("--template", help="Исходный PKG для сохранения корневого заголовка/пути")
    resource_build_pkg.add_argument(
        "--chunk-size",
        type=parse_size,
        default=PKG_GAME_CHUNK_SIZE,
        help="Размер несжатого ZL02-блока, не более 64 КиБ (штатный формат игры)",
    )
    resource_build_pkg.add_argument("--overwrite", action="store_true")
    resource_build_pkg.add_argument("--json", action="store_true")
    resource_build_pkg.set_defaults(func=commands.cmd_resource_build_pkg)

    tools = sub.add_parser("tools", help="Проверить доступность внешних кодеков и редакторов")
    tools.add_argument("--tools-root")
    tools.add_argument("--json", action="store_true")
    tools.set_defaults(func=commands.cmd_tools)

    doctor = sub.add_parser("doctor", help="Диагностировать служебные процессы ModKit")
    doctor_sub = doctor.add_subparsers(dest="doctor_command", required=True)
    doctor_processes = doctor_sub.add_parser("processes", help="Найти скрытые редакторы на desktop SRHDModKit_*")
    doctor_processes.add_argument(
        "--terminate",
        action="store_true",
        help="Завершить только известные RScript/rsmc/BlockParEditor/ResEditor на служебных desktop",
    )
    doctor_processes.add_argument("--json", action="store_true")
    doctor_processes.set_defaults(func=commands.cmd_doctor_processes)

    doctor_deployments = doctor_sub.add_parser(
        "deployments",
        help="Найти прерванные транзакции и доступные резервные копии",
    )
    doctor_deployments.add_argument("root", help="Корень Builds, Mods или родитель целевого мода")
    doctor_deployments.add_argument("--json", action="store_true")
    doctor_deployments.set_defaults(func=commands.cmd_doctor_deployments)

    convert = sub.add_parser("convert", help="Безопасно преобразовать GI <-> PNG")
    convert.add_argument("direction", choices=("gi-png", "png-gi"))
    convert.add_argument("inputs", nargs="+")
    convert.add_argument("--output", "-o", required=True)
    convert.add_argument(
        "--mode",
        choices=("0_32", "0_16", "2"),
        default="0_32",
        help="Режим GI; для DATA/ItemsUseless рекомендуется 2",
    )
    convert.add_argument("--overwrite", action="store_true")
    convert.add_argument("--tools-root")
    convert.add_argument("--json", action="store_true")
    convert.set_defaults(func=commands.cmd_convert)

    editor = sub.add_parser("open", help="Открыть бинарный ресурс штатным редактором")
    editor.add_argument("file")
    editor.add_argument("--allow-gui", action="store_true", help="Ручное подтверждение; также требуется SRHD_MODKIT_ALLOW_GUI=1")
    editor.add_argument("--tools-root")
    editor.add_argument("--json", action="store_true")
    editor.set_defaults(func=commands.cmd_open_editor)

    stage = sub.add_parser("stage", help="Создать проверенную побайтовую копию всего дерева мода")
    stage.add_argument("source")
    stage.add_argument("destination")
    stage.add_argument("--json", action="store_true")
    stage.set_defaults(func=commands.cmd_stage)


def _data(sub, commands):
    dat = sub.add_parser("dat", help="Headless-работа с деревом BlockPar DAT")
    dat_sub = dat.add_subparsers(dest="dat_command", required=True)

    for name, help_text in (("decode", "Расшифровать DAT в TXT"), ("encode", "Собрать DAT из TXT")):
        item = dat_sub.add_parser(name, help=help_text)
        item.add_argument("source")
        item.add_argument("output")
        item.add_argument("--overwrite", action="store_true")
        item.add_argument("--no-verify", action="store_true")
        item.add_argument("--tools-root")
        item.add_argument("--json", action="store_true")
        item.set_defaults(func=commands.cmd_dat_convert)

    dat_tree = dat_sub.add_parser("tree", help="Показать дерево узлов DAT/TXT")
    dat_tree.add_argument("source")
    dat_tree.add_argument("--include-raw", action="store_true")
    dat_tree.add_argument("--tools-root")
    dat_tree.add_argument("--json", action="store_true")
    dat_tree.set_defaults(func=commands.cmd_dat_tree)

    dat_get = dat_sub.add_parser("get", help="Прочитать узел или параметр без GUI")
    dat_get.add_argument("source")
    dat_get.add_argument("node", help="Путь вида Data/SE/Ship; повторы: Name[2]")
    dat_get.add_argument("--key")
    dat_get.add_argument("--case-sensitive", action="store_true")
    dat_get.add_argument("--include-raw", action="store_true")
    dat_get.add_argument("--tools-root")
    dat_get.add_argument("--json", action="store_true")
    dat_get.set_defaults(func=commands.cmd_dat_get)

    dat_set = dat_sub.add_parser("set", help="Изменить параметр и проверить пересобранный DAT")
    dat_set.add_argument("source")
    dat_set.add_argument("output")
    dat_set.add_argument("--node", required=True)
    dat_set.add_argument("--key", required=True)
    dat_set.add_argument("--value", required=True)
    dat_set.add_argument("--create", action="store_true")
    dat_set.add_argument("--all", action="store_true", help="Изменить все одноимённые параметры узла")
    dat_set.add_argument("--overwrite", action="store_true")
    dat_set.add_argument("--tools-root")
    dat_set.add_argument("--json", action="store_true")
    dat_set.set_defaults(func=commands.cmd_dat_set)

    dat_patch = dat_sub.add_parser("patch", help="Применить набор JSON-изменений без GUI")
    dat_patch.add_argument("source")
    dat_patch.add_argument("output")
    dat_patch.add_argument("patch", help="UTF-8 JSON-файл с массивом operations")
    dat_patch.add_argument("--overwrite", action="store_true")
    dat_patch.add_argument("--tools-root")
    dat_patch.add_argument("--json", action="store_true")
    dat_patch.set_defaults(func=commands.cmd_dat_patch)

    dat_validate = dat_sub.add_parser("validate", help="Расшифровать и проверить структуру DAT/TXT")
    dat_validate.add_argument("source")
    dat_validate.add_argument("--tools-root")
    dat_validate.add_argument("--json", action="store_true")
    dat_validate.set_defaults(func=commands.cmd_dat_validate)


def _script(sub, commands):
    script = sub.add_parser("script", help="Headless-анализ, декомпиляция и сборка RSON/SCR")
    script_sub = script.add_subparsers(dest="script_command", required=True)

    script_info = script_sub.add_parser("info", help="Показать устройство RSON-проекта")
    script_info.add_argument("source")
    script_info.add_argument("--json", action="store_true")
    script_info.set_defaults(func=commands.cmd_script_info)

    script_validate = script_sub.add_parser("validate", help="Проверить объекты, ссылки и код RSON")
    script_validate.add_argument("source")
    script_validate.add_argument("--tools-root", help="Каталог SRHD ModKit с RScript 4.10f/4.15f")
    script_validate.add_argument("--json", action="store_true")
    script_validate.set_defaults(func=commands.cmd_script_validate)

    script_search = script_sub.add_parser("search", help="Искать текст во всех блоках кода")
    script_search.add_argument("source")
    script_search.add_argument("query")
    script_search.add_argument("--case-sensitive", action="store_true")
    script_search.add_argument("--json", action="store_true")
    script_search.set_defaults(func=commands.cmd_script_search)

    script_get = script_sub.add_parser("get", help="Получить объект скрипта по номеру #")
    script_get.add_argument("source")
    script_get.add_argument("id", type=int)
    script_get.add_argument("--json", action="store_true")
    script_get.set_defaults(func=commands.cmd_script_get)

    script_links = script_sub.add_parser("list-links", help="Показать связи и их индексы")
    script_links.add_argument("source")
    script_links.add_argument("--json", action="store_true")
    script_links.set_defaults(func=commands.cmd_script_list_links)

    script_code = script_sub.add_parser("set-code", help="Заменить Code/ActCode/LinkCode/OnActCode без GUI")
    script_code.add_argument("source")
    script_code.add_argument("output")
    script_code.add_argument("--id", required=True, type=int)
    script_code.add_argument("--field", choices=("Code", "ActCode", "LinkCode", "OnActCode"), default="Code")
    script_code.add_argument("--code-file", required=True)
    script_code.add_argument("--encoding", default="utf-8")
    script_code.add_argument("--overwrite", action="store_true")
    script_code.add_argument("--json", action="store_true")
    script_code.set_defaults(func=commands.cmd_script_set_code)

    script_field = script_sub.add_parser("set-field", help="Изменить JSON-поле объекта RSON без GUI")
    script_field.add_argument("source")
    script_field.add_argument("output")
    script_field.add_argument("--id", required=True, type=int)
    script_field.add_argument("--field", required=True)
    script_field.add_argument("--value", required=True, help="JSON-значение: 10, true, null или '\"текст\"'")
    script_field.add_argument("--overwrite", action="store_true")
    script_field.add_argument("--json", action="store_true")
    script_field.set_defaults(func=commands.cmd_script_set_field)

    script_events = script_sub.add_parser(
        "set-events",
        help="Задать события TState в OnActCode без GUI, сохранив код обработчика",
    )
    script_events.add_argument("source")
    script_events.add_argument("output")
    script_events.add_argument("--id", required=True, type=int)
    event_mode = script_events.add_mutually_exclusive_group(required=True)
    event_mode.add_argument("--event", dest="events", action="append", help="Имя t_On...; ключ можно повторять")
    event_mode.add_argument("--clear", action="store_true", help="Удалить сигнатуру событий, сохранив обработчик")
    script_events.add_argument("--overwrite", action="store_true")
    script_events.add_argument("--json", action="store_true")
    script_events.set_defaults(func=commands.cmd_script_set_events, events=[])

    script_clone = script_sub.add_parser("clone-object", help="Клонировать реальный объект в той же группе RSON")
    script_clone.add_argument("source")
    script_clone.add_argument("output")
    script_clone.add_argument("--id", required=True, type=int)
    script_clone.add_argument("--name", help="Новое имя; иначе к исходному добавляется Copy")
    script_clone.add_argument("--overwrite", action="store_true")
    script_clone.add_argument("--json", action="store_true")
    script_clone.set_defaults(func=commands.cmd_script_clone_object)

    script_add_link = script_sub.add_parser("add-link", help="Добавить проверенную связь TGraphLink")
    script_add_link.add_argument("source")
    script_add_link.add_argument("output")
    script_add_link.add_argument("--begin", required=True, type=int)
    script_add_link.add_argument("--end", required=True, type=int)
    script_add_link.add_argument("--nom", type=int, default=0)
    script_add_link.add_argument("--no-arrow", action="store_true")
    script_add_link.add_argument("--overwrite", action="store_true")
    script_add_link.add_argument("--json", action="store_true")
    script_add_link.set_defaults(func=commands.cmd_script_add_link)

    script_delete_link = script_sub.add_parser("delete-link", help="Удалить связь по индексу из script info/list")
    script_delete_link.add_argument("source")
    script_delete_link.add_argument("output")
    script_delete_link.add_argument("--index", required=True, type=int)
    script_delete_link.add_argument("--overwrite", action="store_true")
    script_delete_link.add_argument("--json", action="store_true")
    script_delete_link.set_defaults(func=commands.cmd_script_delete_link)

    script_delete_object = script_sub.add_parser("delete-object", help="Удалить объект с защитой ссылок графа")
    script_delete_object.add_argument("source")
    script_delete_object.add_argument("output")
    script_delete_object.add_argument("--id", required=True, type=int)
    script_delete_object.add_argument(
        "--detach-references",
        action="store_true",
        help="Удалить его связи и поставить Parent=-1 дочерним объектам",
    )
    script_delete_object.add_argument(
        "--allow-dialog-renumber",
        action="store_true",
        help="Разрешить изменение AMsg.Num/DMsg.Num; после этого обязательно пересоберите или перенесите Lang.dat",
    )
    script_delete_object.add_argument("--overwrite", action="store_true")
    script_delete_object.add_argument("--json", action="store_true")
    script_delete_object.set_defaults(func=commands.cmd_script_delete_object)

    script_runtime = script_sub.add_parser(
        "lint-runtime",
        help="Найти опасный контекст ScriptRun, ранний доступ к миру, рекурсию и бесконечные циклы",
    )
    script_runtime.add_argument("target", help="Каталог мода или отдельный RSON")
    script_runtime.add_argument("--main", help="Main.dat/Main.txt для отдельного RSON")
    script_runtime.add_argument("--module-info", help="ModuleInfo.txt для отдельного RSON")
    script_runtime.add_argument("--strict", action="store_true", help="Считать предупреждения ошибкой запуска")
    script_runtime.add_argument("--tools-root")
    script_runtime.add_argument("--json", action="store_true")
    script_runtime.set_defaults(func=commands.cmd_script_lint_runtime)

    script_storage = script_sub.add_parser(
        "compare-storage",
        help="Сравнить persistent-массивы двух версий RSON и найти несовместимость сохранений",
    )
    script_storage.add_argument("left", help="Предыдущая версия RSON")
    script_storage.add_argument("right", help="Новая версия RSON")
    script_storage.add_argument("--json", action="store_true")
    script_storage.set_defaults(func=commands.cmd_script_compare_storage)

    script_register = script_sub.add_parser("register", help="Зарегистрировать SCR в CFG/Main.dat без GUI")
    script_register.add_argument("main_dat")
    script_register.add_argument("output")
    script_register.add_argument("--name", required=True, help="Имя без .scr, например Mod_MyScript")
    script_register.add_argument("--flag", choices=("0", "1"), default="1")
    script_register.add_argument("--startup-key", help="Ключ в BV/OnStart/0DayScripts")
    script_register.add_argument("--startup-code", help="Полный ScriptRun(...); библиотека его не угадывает")
    script_register.add_argument("--overwrite", action="store_true")
    script_register.add_argument("--tools-root")
    script_register.add_argument("--json", action="store_true")
    script_register.set_defaults(func=commands.cmd_script_register)

    script_build = script_sub.add_parser("build", help="Скомпилировать RSON в SCR через CLI RScript")
    script_build.add_argument("source")
    script_build.add_argument("--scr", required=True)
    script_build.add_argument(
        "--lang",
        required=True,
        help=(
            "Выход RScript: UTF-16 TXT-фрагмент number=value. Если указан .dat, "
            "ModKit безопасно соберёт игровой Lang.dat вместо публикации сырого фрагмента"
        ),
    )
    script_build.add_argument(
        "--lang-dat",
        help="Дополнительно собрать проверенный игровой Lang.dat из языкового фрагмента",
    )
    script_build.add_argument(
        "--lang-base",
        help=(
            "Проверенный существующий Lang.dat/TXT для слияния или побайтового "
            "сохранения, если RSON восстановлен без текста диалогов"
        ),
    )
    script_build.add_argument("--overwrite", action="store_true")
    script_build.add_argument(
        "--timeout",
        type=float,
        help="Общий лимит RScript; по умолчанию от 600 с и 60 с без прогресса с адаптацией для крупных проектов, 0 отключает оба",
    )
    script_build.add_argument("--tools-root")
    script_build.add_argument("--allow", action="append", default=[], help="Точечное исключение runtime CODE или CODE:GLOB, сохраняемое в отчёте")
    script_build.add_argument("--json", action="store_true")
    script_build.set_defaults(func=commands.cmd_script_build)

    script_export_rsm = script_sub.add_parser(
        "export-rsm",
        help="Экспортировать RSON в модульный текстовый RSM через RScript 4.15f",
    )
    script_export_rsm.add_argument("source")
    script_export_rsm.add_argument("output")
    script_export_rsm.add_argument(
        "--split",
        action="store_true",
        help="Опубликовать каталог main/vars/world/places/states/dialogs/code",
    )
    script_export_rsm.add_argument("--overwrite", action="store_true")
    script_export_rsm.add_argument("--timeout", type=float)
    script_export_rsm.add_argument("--tools-root")
    script_export_rsm.add_argument("--json", action="store_true")
    script_export_rsm.set_defaults(func=commands.cmd_script_export_rsm)

    script_validate_rsm = script_sub.add_parser(
        "validate-rsm",
        help="Проверить импорты RSM, собрать временный SCR и выполнить runtime/language-аудит",
    )
    script_validate_rsm.add_argument("source")
    script_validate_rsm.add_argument(
        "--lang-base",
        help="Существующий Lang.txt/Lang.dat с узлом Script/<ScriptName> для проверки диалогов",
    )
    script_validate_rsm.add_argument("--timeout", type=float)
    script_validate_rsm.add_argument("--deep-roundtrip", action="store_true")
    script_validate_rsm.add_argument("--tools-root")
    script_validate_rsm.add_argument("--json", action="store_true")
    script_validate_rsm.set_defaults(func=commands.cmd_script_validate_rsm)

    script_build_rsm = script_sub.add_parser(
        "build-rsm",
        help="Собрать RSM в SCR через rsmc и опубликовать только после полного аудита",
    )
    script_build_rsm.add_argument("source")
    script_build_rsm.add_argument("--scr", required=True)
    script_build_rsm.add_argument("--lang-txt", help="Опциональный полный Lang.txt для слияния")
    script_build_rsm.add_argument("--lang-dat", help="Опциональный игровой Lang.dat для слияния")
    script_build_rsm.add_argument(
        "--lang-base",
        help="База Lang.txt/Lang.dat; без неё ModKit заранее создаёт минимальный Script/<ScriptName>",
    )
    script_build_rsm.add_argument("--overwrite", action="store_true")
    script_build_rsm.add_argument("--timeout", type=float)
    script_build_rsm.add_argument("--deep-roundtrip", action="store_true")
    script_build_rsm.add_argument("--tools-root")
    script_build_rsm.add_argument("--json", action="store_true")
    script_build_rsm.set_defaults(func=commands.cmd_script_build_rsm)

    script_convert = script_sub.add_parser("convert", help="Преобразовать проект RSON <-> SVR без GUI")
    script_convert.add_argument("source")
    script_convert.add_argument("output")
    script_convert.add_argument("--overwrite", action="store_true")
    script_convert.add_argument("--tools-root")
    script_convert.add_argument("--json", action="store_true")
    script_convert.set_defaults(func=commands.cmd_script_convert)

    script_decompile = script_sub.add_parser(
        "decompile",
        help="Восстановить проверенный RSON из SCR без видимого GUI",
    )
    script_decompile.add_argument("source")
    script_decompile.add_argument("output")
    script_decompile.add_argument("--lang-dat", help="Необязательный Lang.dat для восстановления диалогов")
    script_decompile.add_argument(
        "--decompile-timeout",
        type=float,
        help="Общий лимит восстановления; по умолчанию от 600 с и 60 с без прогресса с адаптацией для крупных проектов, 0 отключает оба",
    )
    script_decompile.add_argument(
        "--roundtrip-timeout",
        type=float,
        help="Общий лимит контрольной сборки; по умолчанию от 600 с и 60 с без прогресса с адаптацией для крупных проектов, 0 отключает оба",
    )
    script_decompile.add_argument(
        "--keep-unverified",
        help="Явный отдельный .rson для сохранения результата, не прошедшего round-trip",
    )
    script_decompile.add_argument(
        "--deep-roundtrip",
        action="store_true",
        help="Дополнительно проверить SCR -> RSON -> SCR -> RSON (медленнее)",
    )
    script_decompile.add_argument(
        "--fallback-without-lang",
        action="store_true",
        help="Если необязательный импорт Lang.dat завершился ошибкой, явно повторить восстановление без диалогов и честно отметить fallback в JSON",
    )
    script_decompile.add_argument("--overwrite", action="store_true")
    script_decompile.add_argument("--tools-root")
    script_decompile.add_argument("--json", action="store_true")
    script_decompile.set_defaults(func=commands.cmd_script_decompile)

    script_compare = script_sub.add_parser(
        "compare-scr",
        help="Восстановить и сравнить два SCR без сохранения файлов мода",
    )
    script_compare.add_argument("left")
    script_compare.add_argument("right")
    script_compare.add_argument("--left-lang-dat")
    script_compare.add_argument("--right-lang-dat")
    script_compare.add_argument(
        "--fallback-without-lang",
        action="store_true",
        help="Явно продолжить сравнение без импорта диалогов, если Lang.dat вызвал сбой RScript",
    )
    script_compare.add_argument("--decompile-timeout", type=float)
    script_compare.add_argument("--roundtrip-timeout", type=float)
    script_compare.add_argument("--deep-roundtrip", action="store_true")
    script_compare.add_argument("--max-diff-lines", type=int, default=200)
    script_compare.add_argument("--tools-root")
    script_compare.add_argument("--json", action="store_true")
    script_compare.set_defaults(func=commands.cmd_script_compare_scr)

    script_scr = script_sub.add_parser("inspect-scr", help="Проверить заголовок и строки скомпилированного SCR")
    script_scr.add_argument("source")
    script_scr.add_argument("--json", action="store_true")
    script_scr.set_defaults(func=commands.cmd_script_inspect_scr)

    script_audit = script_sub.add_parser("audit-mod", help="Проверить SCR, RSON и регистрацию в Main.dat")
    script_audit.add_argument("mod")
    script_audit.add_argument(
        "--prefix",
        help="Точный путь мода внутри Mods, например XenoMods/XenoDomRangers; без него "
        "путь из CacheData проверяется только по имени папки мода",
    )
    script_audit.add_argument("--tools-root")
    script_audit.add_argument("--json", action="store_true")
    script_audit.set_defaults(func=commands.cmd_script_audit_mod)
