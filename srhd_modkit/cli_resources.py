from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from .cli_output import human_size, print_json
from .formats import inspect_file, scan_formats
from .quests import (
    build_quest_from_json,
    export_quest_json,
    inspect_quest,
    verify_quest,
)
from .rangers_exe import (
    EXE_SCHEMA,
    find_pattern,
    find_symbol,
    hooks_from_manifest,
    hooks_from_source,
    identify_executable,
    iter_executables,
    load_pe,
    load_symbols,
    make_signature,
    parse_pattern,
    port_address,
    probe_hooks,
    symbol_at,
    symbol_chunks,
)
from .resources import (
    build_gai,
    build_pkg,
    extract_resource,
    inspect_resource,
    verify_resource,
)


def cmd_formats(args: argparse.Namespace) -> int:
    path = Path(args.path).resolve()
    if path.is_file():
        result = inspect_file(path, include_hash=args.hash)
        if args.json:
            print_json(result)
        else:
            print(f"Формат: {result['format']} ({result['extension'] or 'без расширения'})")
            print(f"Категория: {result['category']}; обработка: {result['handling']}")
            print(f"Размер: {human_size(result['size'])}")
            if result.get("width"):
                print(f"Размер изображения: {result['width']} × {result['height']}")
            if result["signature_valid"] is not None:
                print(f"Сигнатура: {'верна' if result['signature_valid'] else 'НЕВЕРНА'}")
            if result["editor"]:
                print(f"Редактор: {result['editor']}")
            if result.get("sha256"):
                print(f"SHA-256: {result['sha256']}")
        return 2 if result["signature_valid"] is False else 0

    result = scan_formats(path, include_hash=args.hash)
    if args.json:
        print_json(result)
        return 2 if result["invalid_signatures"] else 0
    print(f"Файлов: {result['file_count']}; размер: {human_size(result['total_size'])}")
    print("ФАЙЛОВ\tРАЗМЕР\tРЕЖИМ\tФОРМАТ")
    for item in result["extensions"]:
        print(f"{item['count']}\t{human_size(item['size'])}\t{item['handling']}\t{item['extension']}: {item['format']}")
    if result["invalid_signatures"]:
        print(f"Неверных сигнатур: {len(result['invalid_signatures'])}")
        for item in result["invalid_signatures"]:
            print(f"  {item['path']}")
    return 2 if result["invalid_signatures"] else 0


def cmd_resource_info(args: argparse.Namespace) -> int:
    result = inspect_resource(args.source)
    if args.json:
        print_json(result)
    else:
        print(f"Формат: {result['format']}; размер: {human_size(result['size'])}")
        if result["format"] == "GI image":
            print(
                f"Размер: {result['width']} × {result['height']}; "
                f"тип: {result['frame_type']}; слоёв: {result['layer_count']}"
            )
        if result["format"].startswith(("GAI", "HAI")):
            print(f"Кадров: {result['frame_count']}; размер: {result['width']} × {result['height']}")
        if result["format"] == "HAI animation/image":
            layout = "стандартная" if result["standard_layout"] else "расширенная/неизученная"
            print(
                f"Разметка кадров: {layout}; физически {result['physical_frame_size']} байт, "
                f"заявлено {result['nominal_frame_size']}"
            )
        if result["format"] == "resource package":
            print(f"Путь внутри: {'/'.join(result['folders'])}")
            print(f"Файлов: {result['file_count']}; после распаковки: {human_size(result['uncompressed_size'])}")
        print("Headless-возможности: " + ", ".join(result["capabilities"]))
    return 0


def cmd_resource_list(args: argparse.Namespace) -> int:
    result = inspect_resource(args.source, listing=True)
    if args.json:
        print_json(result)
    elif "files" in result:
        print(f"PKG-файлов: {len(result['files'])}; путь: {'/'.join(result['folders'])}")
        for item in result["files"]:
            print(
                f"{item['index']:4}  {human_size(item['uncompressed_size']):>10}  "
                f"{human_size(item['compressed_size']):>10}  {item['name']}"
            )
    elif "frames" in result:
        print(f"Кадров: {len(result['frames'])}")
        for item in result["frames"]:
            dimensions = ""
            if "width" in item:
                dimensions = f"  {item['width']}×{item['height']}"
            print(f"{item['index']:4}  {item['offset']:10}  {human_size(item['size']):>10}{dimensions}")
    else:
        print(f"Слоёв GI: {len(result['layers'])}")
        for item in result["layers"]:
            print(
                f"{item['index']:4}  {item['offset']:10}  {human_size(item['size']):>10}  "
                f"{item['width']}×{item['height']}"
            )
    return 0


def cmd_resource_verify(args: argparse.Namespace) -> int:
    result = verify_resource(args.source)
    if args.json:
        print_json(result)
    elif result["format"] == "resource package":
        print(
            f"PKG структурно корректен: распаковано и проверено {result['verified_files']} файлов, "
            f"{human_size(result['verified_uncompressed_size'])}"
        )
        print(
            "ZL02-разбивка: "
            + (
                "НЕ соответствует штатным PKG SRHD"
                if result["compatibility_issues"]
                else "соответствует штатному пределу 64 КиБ"
            )
        )
        for issue in result["compatibility_issues"]:
            print(f"ERROR {issue['code']}: {issue['message']}")
        print("Runtime в игре: не доказан структурной проверкой")
    else:
        print(f"{result['format']} корректен: структура и границы данных проверены.")
    return 1 if result.get("compatibility_issues") else 0


def cmd_resource_extract(args: argparse.Namespace) -> int:
    result = extract_resource(args.source, args.output, overwrite=args.overwrite)
    if args.json:
        print_json(result)
    else:
        print(f"Извлечено файлов: {result['files']}; размер: {human_size(result['written_size'])}")
        print(f"Каталог: {result['output']}")
        if result.get("package_root"):
            print(f"Корень содержимого PKG: {result['package_root']}")
    return 0


def cmd_resource_build_gai(args: argparse.Namespace) -> int:
    result = build_gai(
        args.frames,
        args.output,
        template=args.template,
        width=args.width,
        height=args.height,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        print(f"GAI: {result['output']}")
        print(f"Кадров: {result['frames']}; холст: {result['width']} × {result['height']}")
        print(f"SHA-256: {result['sha256']}; проверен: {'да' if result['verified'] else 'НЕТ'}")
    return 0


def cmd_resource_build_pkg(args: argparse.Namespace) -> int:
    result = build_pkg(
        args.source,
        args.output,
        package_folders=args.folders,
        template=args.template,
        chunk_size=args.chunk_size,
        overwrite=args.overwrite,
    )
    if args.json:
        print_json(result)
    else:
        print(f"PKG: {result['output']}")
        print(f"Файлов: {result['files']}; после распаковки: {human_size(result['uncompressed_size'])}")
        print(f"SHA-256: {result['sha256']}; проверен: {'да' if result['verified'] else 'НЕТ'}")
    return 0


def _parse_va(value: str) -> int:
    try:
        return int(value, 16)
    except ValueError as exc:
        raise ValueError(f"адрес должен быть шестнадцатеричным, например 0x0079CBFF: {value}") from exc


def _resolve_site(args: argparse.Namespace) -> tuple[int, list[tuple[int, int]] | None]:
    """VA from --va, or from --name in a --symbols map of the same EXE.

    With --name the function's chunks come back too: they are the region
    whose references and constants locate it in a recompiled build.
    """

    if args.va:
        return _parse_va(args.va), None
    if not args.name or not args.symbols:
        raise ValueError("укажите --va либо --name вместе с --symbols")
    symbols = load_symbols(args.symbols)
    matches = find_symbol(symbols, args.name)
    if not matches:
        raise ValueError(f"символ {args.name!r} не найден в {args.symbols}")
    exact = [item for item in matches if item[0].casefold() == args.name.casefold()]
    if len(exact) != 1 and len(matches) != 1:
        names = ", ".join(name for name, _, _ in matches[:8])
        raise ValueError(f"имя {args.name!r} неоднозначно: {names}")
    name, start, _ = (exact or matches)[0]
    return start + (args.offset or 0), symbol_chunks(symbols, start)


def cmd_exe_identify(args: argparse.Namespace) -> int:
    results = [identify_executable(path) for path in iter_executables(args.exe)]
    if args.json:
        print_json({"schema": EXE_SCHEMA, "executables": results})
        return 0
    for item in results:
        print(item["path"])
        print(f"  профиль: {item['profile']} (ebp-локалов на КБ: "
              f"{item['profile_metric']['ebp_locals_per_kb']}, порог {item['profile_metric']['threshold']})")
        print(f"  сборка: {item['known_build'] or 'неизвестна'}; дата в PE: {item['build_date']} "
              f"({item['timestamp']})")
        print(f"  SHA-256: {item['sha256']}")
        for note in item["notes"]:
            print(f"  примечание: {note}")
    return 0


def cmd_exe_scan(args: argparse.Namespace) -> int:
    pattern = parse_pattern(args.pattern)
    rows = []
    for path in iter_executables(args.exe):
        image = load_pe(path)
        matches = find_pattern(image, pattern, limit=args.limit)
        rows.append({
            "exe": str(path.resolve()),
            "profile": identify_executable(path)["profile"],
            "matches": len(matches),
            "va": [f"{image.offset_to_va(offset):#010x}" for offset in matches],
        })
    if args.json:
        print_json({"schema": EXE_SCHEMA, "pattern": pattern.text(), "results": rows})
    else:
        for row in rows:
            shown = ", ".join(row["va"][:8]) + (" …" if len(row["va"]) > 8 else "")
            print(f"{row['matches']:4} [{row['profile']}] {row['exe']}  {shown}")
    return 0 if all(row["matches"] for row in rows) else 1


def cmd_exe_sig(args: argparse.Namespace) -> int:
    va, _ = _resolve_site(args)
    result = make_signature(load_pe(args.exe), va, min_length=args.min_length, max_length=args.max_length)
    if args.json:
        print_json({"schema": EXE_SCHEMA, **result})
    else:
        state = "уникальна" if result["unique"] else f"НЕ уникальна ({result.get('matches')} совпадений)"
        print(f"{result['va']}: {result['length']} байт, {state}")
        print(f"  {result['pattern']}")
        print(f"  {{ {result['c_array']} }}")
    return 0 if result["unique"] else 1


def cmd_exe_probe(args: argparse.Namespace) -> int:
    hooks = []
    for path in args.source or []:
        hooks.extend(hooks_from_source(path, all_arrays=args.all_arrays, min_length=args.min_length))
    for path in args.hooks or []:
        hooks.extend(hooks_from_manifest(path))
    if not hooks:
        raise ValueError("не найдено ни одной сигнатуры: укажите --source с исходником плагина или --hooks")
    report = probe_hooks(hooks, iter_executables(args.exe))
    if args.json:
        print_json(report)
    else:
        marks = {"ok": "ok", "found": "ok", "other-profile": "  ", "missing": "НЕТ", "count-mismatch": "!="}
        for exe in report["executables"]:
            print(f"{exe['exe']} [{exe['profile']}] {exe['known_build'] or ''}")
            for row in exe["hooks"]:
                where = ", ".join(row["va"][:3]) + (" …" if row["matches"] > 3 else "")
                expect = f"/{row['expect']}" if row["expect"] is not None else ""
                print(f"  {marks[row['status']]:3} {row['matches']:3}{expect:3} {row['name']:44} "
                      f"[{row['profile']}] {where}")
        print(f"Проблем: {report['failures']}")
    return 0 if report["failures"] == 0 else 2


def cmd_exe_port(args: argparse.Namespace) -> int:
    va, regions = _resolve_site(args)
    results = [port_address(args.old, va, path, regions=regions) for path in iter_executables(args.new)]
    if args.json:
        print_json(results[0] if len(results) == 1 else {"schema": EXE_SCHEMA, "results": results})
        return 0 if all(item.get("va") for item in results) else 1
    for item in results:
        print(f"{item['old']['va']} [{item['old']['profile']}] -> {item['new']['path']} [{item['new']['profile']}]")
        print(f"  метод: {item['method']}, уверенность: {item['confidence']}")
        if item.get("va"):
            print(f"  новый адрес: {item['va']}")
            signature = item.get("signature")
            if signature:
                print(f"  сигнатура ({signature['length']} байт): {signature['pattern']}")
            continue
        if item.get("message"):
            print(f"  {item['message']}")
        if item.get("estimate"):
            print(f"  оценка по общим фрагментам: {item['estimate']['va']}")
        for hint in item.get("site_hints", [])[:4]:
            print(f"  константа {hint['const']} у места хука найдена в {hint['new_va']}")
        for candidate in item.get("candidates", [])[:3]:
            evidence = ", ".join(candidate["evidence"][:4])
            start = candidate.get("function_start_guess")
            routine = f", начало функции ~{start}" if start else ""
            print(f"  кандидат {candidate['region']} (вес {candidate['weight']}{routine}): {evidence}")
    return 0 if all(item.get("va") for item in results) else 1


def cmd_exe_symbol(args: argparse.Namespace) -> int:
    symbols = load_symbols(args.symbols)
    query = args.query
    if re.fullmatch(r"0[xX][0-9A-Fa-f]+", query):
        found = symbol_at(symbols, int(query, 16))
        rows = [] if found is None else [{"name": found[0], "start": f"{found[1]:#010x}",
                                           "offset": int(query, 16) - found[1]}]
    else:
        rows = [{"name": name, "start": f"{start:#010x}", "end": f"{end:#010x}"}
                for name, start, end in find_symbol(symbols, query)]
    if args.json:
        print_json({"schema": EXE_SCHEMA, "query": query, "symbols": rows})
    else:
        for row in rows:
            suffix = f"+{row['offset']:#x}" if "offset" in row else f"..{row['end']}"
            print(f"{row['start']}{suffix}  {row['name']}")
        if not rows:
            print("Ничего не найдено")
    return 0 if rows else 1


def _print_quest_issues(result: dict[str, Any]) -> None:
    for issue in result.get("issues", []):
        suffix = f" [{issue['location']}]" if issue.get("location") else ""
        print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']}{suffix}")
        if issue.get("evidence"):
            print(f"         {issue['evidence']}")


def cmd_quest_info(args: argparse.Namespace) -> int:
    result = inspect_quest(args.source)
    if args.json:
        print_json(result)
    else:
        print(
            f"{result['format']} {result['header_hex']}: параметров {result['parameters']}, "
            f"локаций {result['locations']}, переходов {result['jumps']}"
        )
        print(f"Поведение старого TGE: {'да' if result['old_tge_behaviour'] else 'нет'}")
        print(f"Сложность QMM hardness: {result['hardness']}")
        for kind, values in result["media"].items():
            print(f"{kind}: {len(values)}")
        print("Локации -> изображения:")
        for row in result["location_images"]:
            images = ", ".join(row["images"]) or "<нет>"
            print(f"  {row['location_id']}: {images}")
        print(f"Локаций без изображения: {len(result['locations_without_images'])}")
        repeated = [
            item
            for item in result["image_usage"]
            if item["location_count"] >= result["image_reuse_warning_threshold"]
        ]
        if repeated:
            print("Часто повторяемые кадры:")
            for item in repeated:
                print(f"  {item['image']}: {item['location_count']} локаций")
        _print_quest_issues(result)
    return 2 if not result["valid"] else 0


def cmd_quest_validate(args: argparse.Namespace) -> int:
    result = inspect_quest(args.source)
    if args.json:
        print_json(result)
    else:
        _print_quest_issues(result)
        if result["valid"]:
            print(
                f"Квест корректен: {result['parameters']} параметров, "
                f"{result['locations']} локаций, {result['jumps']} переходов."
            )
    return 2 if not result["valid"] else 0


def cmd_quest_roundtrip(args: argparse.Namespace) -> int:
    result = verify_quest(args.source)
    if args.json:
        print_json(result)
    else:
        _print_quest_issues(result)
        print(
            "Round-trip: "
            + ("пройден, сборка детерминирована" if result["roundtrip"] else "НЕ ПРОЙДЕН")
        )
        print(f"SHA-256 контрольного QMM: {result['rebuilt_sha256']}")
    return 2 if not result["verified"] else 0


def cmd_quest_export_json(args: argparse.Namespace) -> int:
    result = export_quest_json(args.source, args.output, overwrite=args.overwrite)
    if args.json:
        print_json(result)
    else:
        print(f"JSON квеста: {result['output']}")
        print(
            f"Параметров {result['parameters']}, локаций {result['locations']}, "
            f"переходов {result['jumps']}"
        )
    return 0


def cmd_quest_build(args: argparse.Namespace) -> int:
    result = build_quest_from_json(args.source, args.output, overwrite=args.overwrite)
    if args.json:
        print_json(result)
    else:
        print(f"QMM: {result['output']}")
        print(f"SHA-256: {result['sha256']}")
        print("Контрольная загрузка и повторная сборка: пройдены")
    return 0
