from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from .blockpar import BlockParDocument, BlockParNode, load_blockpar
from .cli_output import human_size, print_json
from .compat import analyze_modset
from .discovery import discover_mods
from .files import (
    build_manifest,
    compare_trees,
    find_collisions,
    find_duplicates,
    pack_mod,
    sha256_file,
    stage_tree,
)
from .formats import format_catalog
from .game_text import (
    lint_blockpar_display_text,
)
from .hidden_process import inspect_hidden_processes, terminate_hidden_processes
from .language import (
    build_language,
    diff_languages,
    extract_language,
    language_coverage,
    remap_languages,
)
from .schemas import list_schemas, load_schema, validate_schema_document
from .toolchain import (
    Toolchain,
    is_empty_rscript_lang_dat,
)


def cmd_lang_extract(args: argparse.Namespace) -> int:
    result = extract_language(
        args.source,
        args.output,
        tools_root=args.tools_root,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Язык извлечён: {args.output}")
    return 0


def cmd_lang_build(args: argparse.Namespace) -> int:
    result = build_language(
        args.source,
        args.output,
        tools_root=args.tools_root,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Lang.dat собран и проверен: {args.output}")
    return 0


def cmd_lang_diff(args: argparse.Namespace) -> int:
    result = diff_languages(args.left, args.right, tools_root=args.tools_root)
    if args.json:
        print_json(result)
    else:
        summary = result["summary"]
        print(
            f"Языковые ключи: +{summary['added']} -{summary['removed']} "
            f"~{summary['changed']} ={summary['unchanged']}"
        )
        for item in result["changed"]:
            print(f"ИЗМЕНЕНО {item['path']}")
    summary = result["summary"]
    return 1 if summary["added"] or summary["removed"] or summary["changed"] else 0


def cmd_lang_coverage(args: argparse.Namespace) -> int:
    result = language_coverage(args.mod, base=args.base, tools_root=args.tools_root)
    if args.json:
        print_json(result)
    else:
        print(
            f"Языков: {result['summary']['languages']}; ошибок {result['summary']['errors']}; "
            f"предупреждений {result['summary']['warnings']}"
        )
        for issue in result["issues"]:
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}")
    return 0 if result["valid"] else 2


def cmd_lang_remap(args: argparse.Namespace) -> int:
    """Move every --language onto the numbering the rebuilt script uses."""

    result = remap_languages(
        args.truth,
        args.onto,
        args.language,
        out_dir=args.out_dir,
        script=args.script,
        placeholder_tokens=[item for item in (args.placeholder_tokens or "").split(",") if item],
        tools_root=args.tools_root,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        if result.get("provisional"):
            print("Результат предварительный: сопоставление содержит неоднозначные или неполные ключи; в релиз его включать нельзя.")
        for item in result["scripts"]:
            print(f"Скрипт {item['script']}: сопоставлено ключей {item['mapped']}")
            if item["normalized"]:
                print(f"   из них по словам-заполнителям: {len(item['normalized'])}")
        for item in result["languages"]:
            print(
                f"{item['path']} -> {item['output']} "
                f"(перенесено {item['mapped']}, оставлено {item['kept']}, "
                f"отброшено {item['dropped']}, без пары {item['unmatched']})"
            )
    return 0 if result["valid"] else 1


def cmd_schema_list(args: argparse.Namespace) -> int:
    result = list_schemas()
    if args.json:
        print_json({"schemas": result})
    else:
        for item in result:
            print(f"{item['name']}\t{item['title']}")
    return 0


def cmd_schema_show(args: argparse.Namespace) -> int:
    print_json(load_schema(args.name))
    return 0


def cmd_schema_validate(args: argparse.Namespace) -> int:
    result = validate_schema_document(args.document, name=args.name)
    if args.json:
        print_json(result)
    else:
        print(f"JSON соответствует схеме: {'да' if result['valid'] else 'НЕТ'}")
        for error in result["errors"]:
            print(f"{error['path']}: {error['message']} ({error['code']})")
    return 0 if result["valid"] else 2


def cmd_compare(args: argparse.Namespace) -> int:
    result = compare_trees(args.left, args.right)
    if args.json:
        print_json(result)
        return 0
    summary = result["summary"]
    print(f"Одинаковых: {summary['identical']}; изменённых: {summary['changed']}; добавлено: {summary['added']}; удалено: {summary['removed']}")
    for label, title in (("changed", "ИЗМЕНЕНО"), ("added", "ДОБАВЛЕНО СПРАВА"), ("removed", "ТОЛЬКО СЛЕВА")):
        for path in result[label]:
            print(f"{title}\t{path}")
    return 1 if summary["changed"] or summary["added"] or summary["removed"] else 0


def cmd_manifest(args: argparse.Namespace) -> int:
    manifest = build_manifest(args.root, exclude=args.exclude)
    if args.output:
        output = Path(args.output).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Манифест записан: {output}")
        print(f"Файлов: {manifest['file_count']}; размер: {human_size(manifest['total_size'])}")
    else:
        print_json(manifest)
    return 0


def cmd_duplicates(args: argparse.Namespace) -> int:
    groups = find_duplicates(args.root, min_size=args.min_size)
    total = sum(group["recoverable"] for group in groups)
    if args.json:
        print_json({"groups": groups, "recoverable": total})
        return 0
    print(f"Групп дублей: {len(groups)}; потенциально освобождается: {human_size(total)}")
    for group in groups:
        print(f"\n{group['copies']} копии × {human_size(group['size'])}; лишнее {human_size(group['recoverable'])}")
        for path in group["paths"]:
            print(f"  {path}")
    return 0


def cmd_collisions(args: argparse.Namespace) -> int:
    mods = discover_mods(args.root)
    collisions = find_collisions(mods, data_only=args.data_only, hash_files=args.hash)
    if args.json:
        print_json({"mods": len(mods), "collisions": collisions})
        return 0
    print(f"Модов: {len(mods)}; пересекающихся путей: {len(collisions)}")
    for item in collisions:
        suffix = " — одинаковые" if item["identical"] is True else " — разные" if item["identical"] is False else ""
        print(f"{item['path']}: {', '.join(item['mods'])}{suffix}")
    return 0


def cmd_compat(args: argparse.Namespace) -> int:
    report = analyze_modset(args.config, args.mods_root, tools_root=args.tools_root)
    if args.json:
        print_json(report.as_dict())
    else:
        print(f"Включено модов: {len(report.load_order)}")
        for item in report.load_order:
            priority = (
                item["priority"]
                if item["priority"] is not None
                else f"0 ({item['priority_source']})"
            )
            configured = (
                f"; CurrentMod={item['configured_order']}"
                if item["configured_order"] != item["order"]
                else ""
            )
            print(
                f"  [{item['order']}] Priority={priority}{configured} "
                f"{item['name']} ({item['path']})"
            )
        print(f"Зависимостей: {len(report.dependency_edges)}; объявленных конфликтов: {len(report.conflict_edges)}")
        print(f"Циклов зависимостей: {len(report.cycles)}")
        for cycle in report.cycles:
            print("  " + " -> ".join(cycle))
        print(f"Пересечений игровых путей: {len(report.collisions)}")
        for collision in report.collisions:
            mods = ", ".join(owner.mod for owner in collision.owners)
            print(f"  {collision.kind:24} {collision.path}: {mods}; resolution={collision.resolution}")
        for issue in report.issues:
            print(f"{issue.severity.upper():7} {issue.code}: {issue.message}")
    return 2 if any(issue.severity == "error" for issue in report.issues) else 0


def cmd_pack(args: argparse.Namespace) -> int:
    result = pack_mod(args.mod, args.output, prefix=args.prefix, exclude=args.exclude)
    if args.json:
        print_json(result)
    else:
        print(f"Архив: {result['output']}")
        print(f"Файлов: {result['file_count']}; размер: {human_size(result['archive_size'])}")
        print(f"SHA-256: {result['sha256']}")
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    chain = Toolchain(args.tools_root)
    status = chain.status()
    if args.json:
        print_json({"tools_root": str(chain.tools_root), "tools": status, "formats": [item.as_dict() for item in format_catalog()]})
    else:
        print(f"Каталог инструментов: {chain.tools_root}")
        for item in status:
            mark = "OK" if item["available"] else "НЕТ"
            mode = "автоматически" if item["automatic"] else "через редактор"
            print(f"{mark:3} {item['name']:12} {mode:16} {item['path']}")
            print(f"    {item['purpose']}")
    return 2 if any(not item["available"] for item in status) else 0


def cmd_doctor_processes(args: argparse.Namespace) -> int:
    result = terminate_hidden_processes() if args.terminate else inspect_hidden_processes()
    current = result["remaining"] if args.terminate else result
    if args.json:
        print_json(result)
    else:
        if args.terminate:
            for action in result["actions"]:
                suffix = f" ({action.get('executable')})" if action.get("executable") else ""
                print(f"{action['status'].upper():10} PID {action['pid']}{suffix}")
                if action.get("error"):
                    print(f"           {action['error']}")
                if action.get("reason"):
                    print(f"           {action['reason']}")
        if current["desktop_count"] == 0:
            print("Скрытых процессов SRHD ModKit не найдено.")
        else:
            print(
                f"Скрытых desktop: {current['desktop_count']}; "
                f"процессов: {current['process_count']}."
            )
            for desktop in current["desktops"]:
                print(desktop["name"])
                if not desktop["processes"]:
                    print("  PID не обнаружен; desktop всё ещё занят или завершается")
                for process in desktop["processes"]:
                    executable = process.get("executable") or process.get("name") or "неизвестно"
                    print(
                        f"  PID {process['pid']} (родитель {process.get('parent_pid')}): "
                        f"{executable}"
                    )
    return 0 if current["desktop_count"] == 0 else 2


def cmd_convert(args: argparse.Namespace) -> int:
    chain = Toolchain(args.tools_root)
    items = chain.convert(
        args.inputs,
        args.output,
        direction=args.direction,
        gi_mode=args.mode,
        overwrite=args.overwrite,
    )
    value = {
        "direction": args.direction,
        "count": len(items),
        "items": [item.as_dict() for item in items],
    }
    if args.json:
        print_json(value)
    else:
        print(f"Преобразовано файлов: {len(items)}")
        for item in items:
            print(f"{item.source} -> {item.destination} ({human_size(item.destination_size)})")
            for recommendation in item.recommendations:
                print(f"  Рекомендация [{recommendation.code}]: {recommendation.message}")
    return 0


def cmd_open_editor(args: argparse.Namespace) -> int:
    result = Toolchain(args.tools_root).open_editor(args.file, allow_gui=args.allow_gui)
    if args.json:
        print_json(result)
    else:
        print(f"Файл передан редактору: {result['file']}")
        print(f"Редактор: {result['tool']} ({result['executable']})")
        if result.get("note"):
            print(result["note"])
    return 0


def cmd_stage(args: argparse.Namespace) -> int:
    result = stage_tree(args.source, args.destination)
    if args.json:
        print_json(result)
    else:
        print(f"Проверенная копия: {result['destination']}")
        print(f"Файлов: {result['file_count']}; размер: {human_size(result['total_size'])}")
    return 0


def _load_dat_source(path: str | Path, chain: Toolchain, temp: Path) -> tuple[BlockParDocument, Path]:
    path = Path(path).resolve()
    if path.suffix.casefold() == ".txt":
        return load_blockpar(path), path
    if path.suffix.casefold() != ".dat":
        raise ValueError("Ожидается DAT или экспортированный BlockPar TXT")
    exported = temp / path.with_suffix(".txt").name
    chain.convert_dat(path, exported)
    return load_blockpar(exported), exported


def _walk_blockpar(nodes: list[BlockParNode], prefix: str = ""):
    counts: dict[str, int] = {}
    for node in nodes:
        folded = node.name.casefold()
        counts[folded] = counts.get(folded, 0) + 1
        same_names = sum(item.name.casefold() == folded for item in nodes)
        label = f"{node.name}[{counts[folded]}]" if same_names > 1 else node.name
        path = f"{prefix}/{label}" if prefix else label
        yield path, node
        yield from _walk_blockpar(node.children, path)


def cmd_dat_convert(args: argparse.Namespace) -> int:
    result = Toolchain(args.tools_root).convert_dat(
        args.source,
        args.output,
        overwrite=args.overwrite,
        verify=not args.no_verify,
    )
    if args.json:
        print_json(result)
    else:
        print(f"Результат: {result['destination']}")
        print(f"Проверка дерева: {'пройдена' if result['verified'] else 'отключена'}")
        print(f"SHA-256: {result['destination_sha256']}")
    return 0


def cmd_dat_tree(args: argparse.Namespace) -> int:
    chain = Toolchain(args.tools_root)
    with tempfile.TemporaryDirectory(prefix="srhd-dat-tree-") as name:
        document, _ = _load_dat_source(args.source, chain, Path(name))
        if args.json:
            print_json(document.as_dict(include_raw=args.include_raw))
            return 0
        for path, node in _walk_blockpar(document.roots):
            print(f"{path}\tпараметров={len(node.parameters)}\tблоков={len(node.children)}")
    return 0


def cmd_dat_get(args: argparse.Namespace) -> int:
    chain = Toolchain(args.tools_root)
    with tempfile.TemporaryDirectory(prefix="srhd-dat-get-") as name:
        document, _ = _load_dat_source(args.source, chain, Path(name))
        node = document.find_node(args.node)
        if args.key is None:
            value: Any = node.as_dict(include_raw=args.include_raw)
        else:
            params = node.parameters_named(args.key, case_sensitive=args.case_sensitive)
            if not params:
                raise KeyError(f"Параметр не найден: {args.key}")
            value = [item.value for item in params]
        if args.json:
            print_json({"source": str(Path(args.source).resolve()), "node": args.node, "key": args.key, "value": value})
        elif isinstance(value, list):
            for item in value:
                print(item)
        else:
            print_json(value)
    return 0


def cmd_dat_set(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    output = Path(args.output).resolve()
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"Результат уже существует: {output}")
    if source.suffix.casefold() != output.suffix.casefold():
        raise ValueError("dat set сохраняет тот же тип: DAT -> DAT или TXT -> TXT")
    chain = Toolchain(args.tools_root)
    with tempfile.TemporaryDirectory(prefix="srhd-dat-set-") as name:
        temp = Path(name)
        document, _ = _load_dat_source(source, chain, temp)
        node = document.find_node(args.node)
        changed = node.set_parameter(args.key, args.value, create=args.create, all_matches=args.all)
        if source.suffix.casefold() == ".txt":
            document.save(output)
            load_blockpar(output)
            result = {"destination": str(output), "destination_sha256": sha256_file(output), "verified": True}
        else:
            editable = temp / source.with_suffix(".txt").name
            document.save(editable, encoding="utf-8", bom=False)
            result = chain.convert_dat(editable, output, overwrite=args.overwrite, verify=True)
        result.update({"node": args.node, "key": args.key, "value": args.value, "changed": changed})
        if args.json:
            print_json(result)
        else:
            print(f"Изменено параметров: {changed}")
            print(f"Результат: {result['destination']}")
            print("Обратная проверка дерева: пройдена")
    return 0


def cmd_dat_patch(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    output = Path(args.output).resolve()
    patch_path = Path(args.patch).resolve()
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"Результат уже существует: {output}")
    if source.suffix.casefold() != output.suffix.casefold() or source.suffix.casefold() not in {".dat", ".txt"}:
        raise ValueError("dat patch сохраняет тот же тип: DAT -> DAT или TXT -> TXT")
    payload = json.loads(patch_path.read_text(encoding="utf-8-sig"))
    operations = payload.get("operations") if isinstance(payload, dict) else payload
    if not isinstance(operations, list):
        raise ValueError("JSON-патч должен быть массивом операций или объектом с полем operations")

    chain = Toolchain(args.tools_root)
    with tempfile.TemporaryDirectory(prefix="srhd-dat-patch-") as name:
        temp = Path(name)
        document, _ = _load_dat_source(source, chain, temp)
        changes = document.apply_operations(operations)
        if source.suffix.casefold() == ".txt":
            document.save(output)
            load_blockpar(output)
            result = {"destination": str(output), "destination_sha256": sha256_file(output), "verified": True}
        else:
            # The source basename matters for BlockPar's encryption mode (notably CacheData.dat).
            editable = temp / source.with_suffix(".txt").name
            document.save(editable, encoding="utf-8", bom=False)
            result = chain.convert_dat(editable, output, overwrite=args.overwrite, verify=True)
    result.update({"patch": str(patch_path), "operations": len(operations), "changes": changes})
    if args.json:
        print_json(result)
    else:
        print(f"Применено операций: {len(operations)}")
        print(f"Результат: {result['destination']}")
        print("Обратная проверка дерева: пройдена")
    return 0


def cmd_dat_validate(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    if source.suffix.casefold() == ".dat" and is_empty_rscript_lang_dat(source):
        result = {
            "source": str(source),
            "encoding": "utf-16-le-bom",
            "format": "rscript-empty-lang-dat",
            "roots": 0,
            "nodes": 0,
            "parameters": 0,
            "valid": True,
            "temporary_export": None,
        }
        if args.json:
            print_json(result)
        else:
            print("Пустой RScript DATA/Script/Lang.dat корректен: UTF-16LE BOM FF FE, записей 0")
        return 0

    chain = Toolchain(args.tools_root)
    with tempfile.TemporaryDirectory(prefix="srhd-dat-validate-") as name:
        document, exported = _load_dat_source(args.source, chain, Path(name))
        nodes = list(_walk_blockpar(document.roots))
        text_issues = lint_blockpar_display_text(document, source)
        result = {
            "source": str(Path(args.source).resolve()),
            "encoding": document.encoding,
            "roots": len(document.roots),
            "nodes": len(nodes),
            "parameters": sum(len(node.parameters) for _, node in nodes),
            "valid": True,
            "issues": [issue.as_dict() for issue in text_issues],
            "temporary_export": str(exported) if Path(args.source).suffix.casefold() == ".txt" else None,
        }
        if args.json:
            print_json(result)
        else:
            print(f"BlockPar корректен: корней {result['roots']}, блоков {result['nodes']}, параметров {result['parameters']}")
            print(f"Кодировка текстового представления: {result['encoding']}")
            for issue in text_issues:
                suffix = f" [{issue.location}]" if issue.location else ""
                print(f"{issue.severity.upper():7} {issue.code}: {issue.message}{suffix}")
    return 0
