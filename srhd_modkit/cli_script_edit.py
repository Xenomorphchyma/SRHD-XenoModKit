from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from .cli_assets import _load_dat_source
from .cli_output import print_json
from .files import sha256_file
from .game_text import (
    lint_rson_display_text,
)
from .runtime_lint import (
    lint_custom_faction_resources,
    lint_main_runtime,
)
from .scripts import load_rson
from .toolchain import (
    Toolchain,
)


def cmd_script_info(args: argparse.Namespace) -> int:
    project = load_rson(args.source)
    issues = project.validate()
    issues.extend(lint_rson_display_text(project.data, args.source))
    value = project.summary()
    value["issues"] = [issue.as_dict() for issue in issues]
    if args.json:
        print_json(value)
    else:
        print(f"Скрипт: {value['name']}")
        print(f"RSON: FileID={value['file_id']}, версия={value['file_version']}")
        print(f"Объектов: {value['objects']}; связей: {value['links']}; строк кода: {value['code_lines']}")
        print("Типы: " + ", ".join(f"{key}={count}" for key, count in value["types"].items()))
        for subscription in value["state_event_subscriptions"]:
            print(
                f"События TState #{subscription['object_id']} {subscription['name']}: "
                + ", ".join(subscription["events"])
            )
        for issue in issues:
            print(f"{issue.severity.upper():7} {issue.code}: {issue.message}")
    return 2 if any(issue.severity == "error" for issue in issues) else 0


def cmd_script_validate(args: argparse.Namespace) -> int:
    project = load_rson(args.source)
    profile = Toolchain(getattr(args, "tools_root", None))._rscript_cli_profile()
    issues = project.validate(rscript_profile=profile)
    if not any(issue.severity == "error" for issue in issues):
        issues.extend(lint_custom_faction_resources((project,)))
    issues.extend(lint_rson_display_text(project.data, args.source))
    if args.json:
        print_json(
            {
                "source": str(Path(args.source).resolve()),
                "valid": not any(issue.severity == "error" for issue in issues),
                "issues": [item.as_dict() for item in issues],
            }
        )
    elif not issues:
        print("RSON корректен: идентификаторы, родители, связи и массивы кода проверены.")
    else:
        for issue in issues:
            suffix = f" [{issue.location}]" if issue.location else ""
            print(f"{issue.severity.upper():7} {issue.code}: {issue.message}{suffix}")
    return 2 if any(issue.severity == "error" for issue in issues) else 0


def cmd_script_search(args: argparse.Namespace) -> int:
    results = load_rson(args.source).search_code(args.query, case_sensitive=args.case_sensitive)
    if args.json:
        print_json({"count": len(results), "results": results})
    else:
        print(f"Совпадений: {len(results)}")
        for item in results:
            print(f"#{item['object_id']} {item['type']} {item['field']}:{item['line']}\t{item['text']}")
    return 0


def cmd_script_get(args: argparse.Namespace) -> int:
    project = load_rson(args.source)
    item = project.object_by_id(args.id)
    if args.json:
        print_json(item)
    else:
        print_json(item)
    return 0


def cmd_script_list_links(args: argparse.Namespace) -> int:
    project = load_rson(args.source)
    links = project.data.get("Visual.Links", [])
    if not isinstance(links, list):
        raise ValueError("Visual.Links должен быть массивом")
    result = {"source": str(Path(args.source).resolve()), "count": len(links), "links": links}
    if args.json:
        print_json(result)
    else:
        print(f"Связей: {len(links)}")
        for index, link in enumerate(links):
            if isinstance(link, dict):
                print(
                    f"[{index}] #{link.get('Begin')} -> #{link.get('End')}; "
                    f"Nom={link.get('Nom')}; Arrow={link.get('Arrow')}"
                )
            else:
                print(f"[{index}] некорректная запись: {link!r}")
    return 0


def cmd_script_set_code(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    output = Path(args.output).resolve()
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"Результат уже существует: {output}")
    code_file = Path(args.code_file).resolve()
    decoded = code_file.read_text(encoding=args.encoding)
    lines = decoded.splitlines()
    project = load_rson(source)
    project.set_code(args.id, lines, field=args.field)
    issues = project.validate()
    if any(issue.severity == "error" for issue in issues):
        raise ValueError("После изменения RSON не прошёл проверку")
    project.save(output)
    result = {"output": str(output), "object_id": args.id, "field": args.field, "lines": len(lines), "sha256": sha256_file(output)}
    if args.json:
        print_json(result)
    else:
        print(f"Код записан: объект #{args.id}, поле {args.field}, строк {len(lines)}")
        print(f"RSON: {output}")
    return 0


def cmd_script_set_field(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    output = Path(args.output).resolve()
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"Результат уже существует: {output}")
    try:
        value = json.loads(args.value)
    except json.JSONDecodeError as exc:
        raise ValueError("--value должен быть корректным JSON: строку заключайте в двойные кавычки JSON") from exc
    project = load_rson(source)
    project.set_field(args.id, args.field, value)
    issues = project.validate()
    errors = [item for item in issues if item.severity == "error"]
    if errors:
        raise ValueError(f"После изменения RSON не прошёл проверку: {errors[0].message}")
    project.save(output)
    result = {
        "output": str(output),
        "object_id": args.id,
        "field": args.field,
        "value": value,
        "sha256": sha256_file(output),
    }
    if args.json:
        print_json(result)
    else:
        print(f"Поле записано: объект #{args.id}, {args.field}={json.dumps(value, ensure_ascii=False)}")
        print(f"RSON: {output}")
    return 0


def cmd_script_set_events(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    output = Path(args.output).resolve()
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"Результат уже существует: {output}")
    project = load_rson(source)
    events = [] if args.clear else args.events
    project.set_state_events(args.id, events)
    issues = project.validate()
    if any(issue.severity == "error" for issue in issues):
        raise ValueError("После изменения событий RSON не прошёл проверку")
    project.save(output)
    result = {
        "output": str(output),
        "object_id": args.id,
        "events": project.state_events(args.id),
        "sha256": sha256_file(output),
    }
    if args.json:
        print_json(result)
    else:
        label = ", ".join(result["events"]) if result["events"] else "очищены"
        print(f"События TState #{args.id}: {label}")
        print(f"RSON: {output}")
    return 0


def _rson_mutation(source: str, output: str, overwrite: bool):
    destination = Path(output).resolve()
    if destination.exists() and not overwrite:
        raise FileExistsError(f"Результат уже существует: {destination}")
    return load_rson(source), destination


def _save_valid_rson(project, output: Path) -> str:
    errors = [issue for issue in project.validate() if issue.severity == "error"]
    if errors:
        raise ValueError(f"После изменения RSON не прошёл проверку: {errors[0].message}")
    project.save(output)
    return sha256_file(output)


def cmd_script_clone_object(args: argparse.Namespace) -> int:
    project, output = _rson_mutation(args.source, args.output, args.overwrite)
    clone = project.clone_object(args.id, name=args.name)
    digest = _save_valid_rson(project, output)
    result = {"output": str(output), "source_object_id": args.id, "object": clone, "sha256": digest}
    if args.json:
        print_json(result)
    else:
        print(f"Объект #{args.id} клонирован как #{clone['#']} ({clone.get('Type')}, {clone.get('Name', '—')})")
        print(f"RSON: {output}")
    return 0


def cmd_script_add_link(args: argparse.Namespace) -> int:
    project, output = _rson_mutation(args.source, args.output, args.overwrite)
    link = project.add_link(args.begin, args.end, nom=args.nom, arrow=not args.no_arrow)
    digest = _save_valid_rson(project, output)
    result = {"output": str(output), "link": link, "sha256": digest}
    if args.json:
        print_json(result)
    else:
        print(f"Связь добавлена: #{args.begin} -> #{args.end}, Nom={args.nom}, Arrow={link['Arrow']}")
        print(f"RSON: {output}")
    return 0


def cmd_script_delete_link(args: argparse.Namespace) -> int:
    project, output = _rson_mutation(args.source, args.output, args.overwrite)
    link = project.delete_link(args.index)
    digest = _save_valid_rson(project, output)
    result = {"output": str(output), "index": args.index, "removed_link": link, "sha256": digest}
    if args.json:
        print_json(result)
    else:
        print(f"Связь [{args.index}] удалена: #{link.get('Begin')} -> #{link.get('End')}")
        print(f"RSON: {output}")
    return 0


def cmd_script_delete_object(args: argparse.Namespace) -> int:
    project, output = _rson_mutation(args.source, args.output, args.overwrite)
    removed = project.delete_object(
        args.id,
        detach_references=args.detach_references,
        allow_dialog_renumber=args.allow_dialog_renumber,
    )
    digest = _save_valid_rson(project, output)
    result = {"output": str(output), "object_id": args.id, **removed, "sha256": digest}
    if args.json:
        print_json(result)
    else:
        print(
            f"Объект #{args.id} удалён; связей удалено: {removed['removed_links']}; "
            f"детей отвязано: {len(removed['detached_children'])}; "
            f"перенумеровано объектов: {removed['renumbered']['objects']}"
        )
        print(f"RSON: {output}")
        if removed.get("dialog_language_remap_required"):
            print("Внимание: номера диалога изменены; перенесите Lang.dat через lang remap перед выпуском.")
    return 0


def cmd_script_register(args: argparse.Namespace) -> int:
    source = Path(args.main_dat).resolve()
    output = Path(args.output).resolve()
    if source.suffix.casefold() != ".dat" or output.suffix.casefold() != ".dat":
        raise ValueError("Регистрация выполняется из Main.dat в новый Main.dat")
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"Результат уже существует: {output}")
    if bool(args.startup_key) != bool(args.startup_code):
        raise ValueError("--startup-key и --startup-code указываются только вместе")
    chain = Toolchain(args.tools_root)
    with tempfile.TemporaryDirectory(prefix="srhd-script-register-") as name:
        temp = Path(name)
        document, _ = _load_dat_source(source, chain, temp)
        scripts = document.ensure_node("Data/Script")
        registration = f"{args.flag},Script.{args.name}"
        scripts.set_parameter(args.name, registration, create=True)
        if args.startup_key:
            startup = document.ensure_node("BV/OnStart/0DayScripts")
            startup.set_parameter(args.startup_key, args.startup_code, create=True)
        runtime_issues = lint_main_runtime(document, source)
        runtime_errors = [issue for issue in runtime_issues if issue.severity == "error"]
        if runtime_errors:
            first = runtime_errors[0]
            raise ValueError(f"Main.dat не прошёл runtime-lint ({first.code}): {first.message}")
        editable = temp / "Main.txt"
        document.save(editable, encoding="utf-8", bom=False)
        result = chain.convert_dat(editable, output, overwrite=args.overwrite, verify=True)
    result.update(
        {
            "script": args.name,
            "registration": registration,
            "startup_key": args.startup_key,
            "startup_code": args.startup_code,
            "runtime_warnings": [
                issue.as_dict() for issue in runtime_issues if issue.severity == "warning"
            ],
        }
    )
    if args.json:
        print_json(result)
    else:
        print(f"Зарегистрировано: {args.name}={registration}")
        if args.startup_key:
            print(f"Стартовый вызов: {args.startup_key}={args.startup_code}")
        print(f"Main.dat: {output}")
    return 0
