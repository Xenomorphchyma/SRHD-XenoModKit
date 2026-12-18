from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath
from typing import Mapping, Sequence

from .blockpar import BlockParDocument
from .files import iter_files
from .lint_core import (
    _BASE_CUSTOM_FACTION_EMBLEM_KEYS,
    CustomFactionUse,
    RuntimeIssue,
    _custom_faction_emblem_keys,
    _iter_code_containers,
    _iter_parsed_calls,
    _literal_string,
    _node_parameters,
    literal_custom_faction_uses,
)
from .module_info import find_module_info, parse_module_info
from .resources import verify_resource
from .scripts import RsonProject


def lint_custom_faction_resources(
    projects: Sequence[RsonProject],
    main_documents: Sequence[BlockParDocument] | None = None,
) -> list[RuntimeIssue]:
    """Match literal custom factions to their mandatory ship emblem registration."""

    uses: dict[str, list[CustomFactionUse]] = {}
    labels: dict[str, str] = {}
    for project in projects:
        for use in literal_custom_faction_uses(project):
            folded = use.faction.casefold()
            labels.setdefault(folded, use.faction)
            uses.setdefault(folded, []).append(use)
    if not uses:
        return []

    registrations: set[str] | None = None
    if main_documents is not None:
        registrations = set()
        for document in main_documents:
            registrations.update(_custom_faction_emblem_keys(document))

    issues: list[RuntimeIssue] = []
    for folded, faction_uses in sorted(uses.items()):
        faction = labels[folded]
        expected_key = f"2{faction}"
        if expected_key.casefold() in _BASE_CUSTOM_FACTION_EMBLEM_KEYS:
            continue
        if registrations is not None and expected_key.casefold() in registrations:
            continue
        first = next((use for use in faction_uses if use.reachable), faction_uses[0])
        count = len(faction_uses)
        expected_path = f"Data/Race/Emblem/{expected_key}"
        if registrations is None:
            severity = "warning"
            message = (
                f"Литеральная кастомная фракция {faction!r} используется в "
                f"{count} вызовах ShipCustomFaction, но Main.dat не передан: "
                f"регистрацию корабельной эмблемы {expected_path} проверить нельзя. "
                "Проверяйте каталог мода целиком или передайте --main"
            )
        else:
            severity = "error" if any(use.reachable for use in faction_uses) else "warning"
            message = (
                f"Кастомная фракция {faction!r} используется в {count} вызовах "
                f"ShipCustomFaction, но в Main.dat отсутствует непустая регистрация "
                f"{expected_path}. При отрисовке видимого корабля движок запрашивает "
                f"Race.Emblem.{expected_key} и может завершиться EBlockPar/EAccessViolation"
            )
            if severity == "warning":
                message += "; вызовы сейчас недостижимы из обработчиков, поэтому риск не блокирует выпуск"
        issues.append(
            RuntimeIssue(
                severity,
                "runtime-custom-faction-emblem-unregistered",
                message,
                first.path,
                first.location,
                first.evidence,
            )
        )
    return issues


def _local_useless_item_names(
    language_documents: Mapping[
        str,
        Sequence[tuple[str | Path, BlockParDocument]],
    ],
) -> set[str]:
    """Return useless-item identifiers declared by the mod's own Lang files."""

    result: set[str] = set()
    for documents in language_documents.values():
        for _source, document in documents:
            for node_path, key, _value in _node_parameters(document.roots):
                parts = [part for part in node_path.split("/") if part]
                if not parts or parts[0].casefold() != "uselessitems":
                    continue
                if len(parts) >= 2:
                    result.add(parts[1].casefold())
                else:
                    result.add(key.casefold())
    return result


def _useless_item_image_registrations(
    cache_documents: Sequence[tuple[str | Path, BlockParDocument]],
) -> dict[str, list[tuple[str, str, str]]]:
    result: dict[str, list[tuple[str, str, str]]] = {}
    for source, document in cache_documents:
        for node_path, key, value in _node_parameters(document.roots):
            parts = tuple(part.casefold() for part in node_path.split("/") if part)
            if len(parts) < 2 or parts[-2:] != ("bm", "itemsuseless"):
                continue
            result.setdefault(key.casefold(), []).append(
                (key, value, str(source))
            )
    return result


def _effective_useless_item_cache_documents(
    root: Path,
    cache_documents: Sequence[tuple[str | Path, BlockParDocument]],
) -> tuple[tuple[str | Path, BlockParDocument], ...]:
    """Prefer the game-facing CFG CacheData over editable SOURCE copies."""

    final_dat: list[tuple[str | Path, BlockParDocument]] = []
    final_text: list[tuple[str | Path, BlockParDocument]] = []
    for source, document in cache_documents:
        try:
            relative = Path(source).resolve().relative_to(root.resolve())
        except ValueError:
            continue
        parts = tuple(part.casefold() for part in relative.parts)
        if len(parts) != 2 or parts[0] != "cfg":
            continue
        if parts[1] == "cachedata.dat":
            final_dat.append((source, document))
        elif parts[1] == "cachedata.txt":
            final_text.append((source, document))
    selected = final_dat or final_text
    return tuple(selected or cache_documents)


def _local_useless_item_image_names(root: Path) -> set[str]:
    result: set[str] = set()
    if not root.is_dir():
        return result
    for path in iter_files(root):
        if path.suffix.casefold() not in {".gi", ".gai"}:
            continue
        parts = tuple(part.casefold() for part in path.relative_to(root).parts[:-1])
        if len(parts) < 2 or parts[-2:] != ("data", "itemsuseless"):
            continue
        result.add(path.stem.casefold())
    return result


def _has_local_useless_item_image(
    item_name: str,
    image_names: set[str],
) -> bool:
    """Recognize a likely local payload without treating it as registration."""

    folded = item_name.casefold()
    pattern = re.compile(
        rf"^(?:2)?{re.escape(folded)}(?:_[sc])?$",
        re.IGNORECASE,
    )
    return any(pattern.fullmatch(candidate) for candidate in image_names)


def _nearby_useless_item_registration_keys(
    item_name: str,
    registrations: Mapping[str, Sequence[tuple[str, str, str]]],
) -> list[str]:
    folded = item_name.casefold()
    pattern = re.compile(
        rf"^(?:[0-9])?{re.escape(folded)}(?:_[sc])?$",
        re.IGNORECASE,
    )
    return sorted(
        {
            original
            for key, entries in registrations.items()
            if pattern.fullmatch(key)
            for original, _value, _source in entries
        },
        key=str.casefold,
    )


def _quest_item_image_target_issue(
    root: Path,
    *,
    module_name: str,
    dependencies: set[str],
    expected_key: str,
    value: str,
    source: str,
) -> tuple[bool, RuntimeIssue | None]:
    r"""Resolve one static quest-item icon without assuming an installed game.

    ``DATA\...`` is a base-game namespace whose files normally live inside
    PKG containers, so a standalone mod audit cannot use ``Path.exists`` for
    it.  A declared dependency is likewise allowed to be absent from a release
    workspace.  Only a path that explicitly names the current module can be
    resolved completely and verified without external state.
    """

    target = value.strip()
    windows = PureWindowsPath(target)
    parts = tuple(windows.parts)
    folded_parts = tuple(part.casefold() for part in parts)
    evidence = f"Bm/ItemsUseless/{expected_key}={target}"
    if (
        not target
        or windows.is_absolute()
        or windows.drive
        or windows.root
        or any(part in {"", ".", ".."} for part in parts)
    ):
        return False, RuntimeIssue(
            "warning",
            "runtime-quest-item-image-target-unsafe",
            f"Регистрация {expected_key} содержит небезопасный путь {target!r}. "
            "Разрешены только относительные игровые пути DATA\\... или Mods\\...",
            source,
            f"Bm/ItemsUseless/{expected_key}",
            evidence,
        )
    if windows.suffix.casefold() != ".gi":
        return False, RuntimeIssue(
            "warning",
            "runtime-quest-item-image-target-format-invalid",
            f"Статический ключ {expected_key} должен вести на GI, но указан "
            f"{windows.suffix or 'файл без расширения'}. Анимированный GAI "
            "регистрируется отдельным ключом _c; игра иначе подставит Usl_FishCont",
            source,
            f"Bm/ItemsUseless/{expected_key}",
            evidence,
        )
    if not folded_parts:
        return False, None
    if folded_parts[0] == "data":
        # Base resources are packed into DATA/*.pkg in a normal installation.
        # Their absence as loose files is not evidence of a broken reference.
        return True, None
    if folded_parts[0] != "mods":
        return True, RuntimeIssue(
            "info",
            "runtime-quest-item-image-target-unresolved",
            f"Источник {target!r} не относится к стандартным пространствам DATA "
            "или Mods. Одиночный аудит не может доказать наличие ресурса; "
            "проверьте его в активном наборе модов",
            source,
            f"Bm/ItemsUseless/{expected_key}",
            evidence,
        )

    data_index = next(
        (
            index
            for index, part in enumerate(folded_parts[1:], start=1)
            if part == "data"
        ),
        None,
    )
    if data_index is None or data_index <= 1:
        return True, RuntimeIssue(
            "info",
            "runtime-quest-item-image-target-unresolved",
            f"Путь мода {target!r} не содержит стандартную границу "
            "Mods\\...\\<мод>\\DATA. Одиночный аудит не может надёжно "
            "определить владельца ресурса",
            source,
            f"Bm/ItemsUseless/{expected_key}",
            evidence,
        )
    target_module_index = data_index - 1
    target_module = folded_parts[target_module_index]
    if target_module == module_name.casefold():
        tail = parts[target_module_index + 1 :]
        if not tail:
            return False, RuntimeIssue(
                "warning",
                "runtime-quest-item-image-target-missing",
                f"Регистрация {expected_key} указывает на каталог текущего мода, "
                "а не на GI-файл. Игра подставит Usl_FishCont",
                source,
                f"Bm/ItemsUseless/{expected_key}",
                evidence,
            )
        local = root.joinpath(*tail)
        if not local.is_file():
            return False, RuntimeIssue(
                "warning",
                "runtime-quest-item-image-target-missing",
                f"Регистрация {expected_key} указывает на собственный файл "
                f"{target!r}, но в моде отсутствует {local}. Игра подставит "
                "Usl_FishCont",
                source,
                f"Bm/ItemsUseless/{expected_key}",
                evidence,
            )
        try:
            verified = verify_resource(local)
        except Exception as exc:
            return False, RuntimeIssue(
                "warning",
                "runtime-quest-item-image-target-invalid",
                f"Собственный ресурс {target!r} найден, но не проходит проверку GI: "
                f"{exc}. Игра может подставить Usl_FishCont",
                str(local),
                f"Bm/ItemsUseless/{expected_key}",
                evidence,
            )
        if (
            verified.get("format") == "GI image"
            and (
                verified.get("frame_type") != 2
                or verified.get("layer_count") != 3
            )
        ):
            return True, RuntimeIssue(
                "warning",
                "runtime-quest-item-image-layout-atypical",
                f"Статическая иконка предмета {expected_key} структурно исправна, "
                f"но использует GI type {verified.get('frame_type')} с "
                f"числом слоёв {verified.get('layer_count')}. Для ресурсов "
                "DATA\\ItemsUseless штатные и установленные образцы почти всегда "
                "используют type 2 с тремя RLE-слоями. Однослойный GI может "
                "выглядеть нормально в крупном слоте, но смещаться или иначе "
                "масштабироваться во вторичных карточках интерфейса. Рекомендуется "
                "пересобрать PNG командой convert png-gi --mode 2; редкие "
                "подтверждённые форматы не запрещены",
                str(local),
                f"Bm/ItemsUseless/{expected_key}",
                evidence,
            )
        return True, None

    if target_module in dependencies:
        # A release workspace is allowed not to contain declared dependencies.
        # Their activation and actual files belong to audit_collection/compat.
        return True, None
    return True, RuntimeIssue(
        "warning",
        "runtime-quest-item-image-target-external-undeclared",
        f"Регистрация {expected_key} использует ресурс другого мода {target!r}, "
        "но соответствующее имя отсутствует в Dependence. Ссылка может работать "
        "только при случайно активном стороннем моде",
        source,
        f"Bm/ItemsUseless/{expected_key}",
        evidence,
    )


def lint_quest_item_images(
    root: str | Path,
    projects: Sequence[RsonProject],
    cache_documents: Sequence[tuple[str | Path, BlockParDocument]],
    language_documents: Mapping[
        str,
        Sequence[tuple[str | Path, BlockParDocument]],
    ],
) -> list[RuntimeIssue]:
    """Warn once per mod-owned CreateQuestItem type without an image.

    SRHD treats these values as ``UselessItems`` identifiers and resolves the
    static icon through the exact CacheData key
    ``Bm/ItemsUseless/2<Type>_s``.  A GI/GAI payload in
    ``DATA/ItemsUseless`` does not register itself.  When the key is absent,
    empty or merely similar (for example ``2<Type>`` without ``_s``), the
    engine logs the failure for every created item and substitutes
    ``Usl_FishCont``.  Local Lang ownership keeps base-game identifiers and
    dependency-provided items out of this single-mod advisory.
    """

    owned = _local_useless_item_names(language_documents)
    if not owned:
        return []
    resolved_root = Path(root).resolve()
    effective_cache = _effective_useless_item_cache_documents(
        resolved_root,
        cache_documents,
    )
    registrations = _useless_item_image_registrations(effective_cache)
    image_names = _local_useless_item_image_names(resolved_root)
    module_name = resolved_root.name
    dependencies: set[str] = set()
    info_path = find_module_info(resolved_root)
    if info_path is not None:
        try:
            module = parse_module_info(info_path)
            module_name = module.name or module_name
            dependencies = {value.casefold() for value in module.dependencies}
        except Exception:
            # ModuleInfo has its own validator.  Resource checking remains
            # useful with the directory name as a conservative fallback.
            pass
    uses: dict[str, list[tuple[str, str, str]]] = {}
    labels: dict[str, str] = {}
    for project in projects:
        source = str(project.path) if project.path else str(Path(root).resolve())
        for container in _iter_code_containers(project):
            text = "\n".join(container.lines)
            for position, arguments, end in _iter_parsed_calls(text, "CreateQuestItem"):
                if not arguments or (item_name := _literal_string(arguments[0])) is None:
                    continue
                folded = item_name.casefold()
                if folded not in owned:
                    continue
                line_number = text.count("\n", 0, position) + 1
                labels.setdefault(folded, item_name)
                uses.setdefault(folded, []).append(
                    (
                        source,
                        f"{container.location}:{line_number}",
                        text[position:end].strip(),
                    )
                )

    issues: list[RuntimeIssue] = []
    for folded, occurrences in sorted(uses.items()):
        item_name = labels[folded]
        expected_key = f"2{item_name}_s"
        exact = registrations.get(expected_key.casefold(), ())
        target_issues: list[RuntimeIssue] = []
        accepted_target = False
        for _key, value, registration_source in exact:
            if not value.strip():
                continue
            accepted, target_issue = _quest_item_image_target_issue(
                resolved_root,
                module_name=module_name,
                dependencies=dependencies,
                expected_key=expected_key,
                value=value,
                source=registration_source,
            )
            accepted_target |= accepted
            if target_issue is not None:
                target_issues.append(target_issue)
        if accepted_target:
            issues.extend(target_issues)
            continue
        if target_issues:
            issues.append(target_issues[0])
            continue
        source, location, evidence = occurrences[0]
        nearby = [
            key
            for key in _nearby_useless_item_registration_keys(
                item_name,
                registrations,
            )
            if key.casefold() != expected_key.casefold()
        ]
        local_payload = _has_local_useless_item_image(item_name, image_names)
        if nearby:
            details = ", ".join(repr(key) for key in nearby)
            issues.append(
                RuntimeIssue(
                    "warning",
                    "runtime-quest-item-image-registration-key-invalid",
                    f"Для собственного типа CreateQuestItem {item_name!r} "
                    f"CacheData содержит похожий ключ {details}, но движок "
                    f"запрашивает точный Bm/ItemsUseless/{expected_key}. "
                    "Суффикс _s и префикс 2 обязательны для статической иконки"
                    + (
                        "; найденный файл в DATA/ItemsUseless сам себя не регистрирует"
                        if local_payload
                        else ""
                    )
                    + ". Игра продолжит работу, однако подставит Usl_FishCont",
                    source,
                    location,
                    evidence,
                )
            )
            continue
        empty_registration = bool(exact)
        issues.append(
            RuntimeIssue(
                "warning",
                "runtime-quest-item-image-missing",
                f"Собственный тип CreateQuestItem {item_name!r} используется в "
                f"{len(occurrences)} вызовах, но для него отсутствует "
                f"{'непустая ' if empty_registration else ''}регистрация "
                f"Bm/ItemsUseless/{expected_key} в CacheData"
                + (
                    "; файл в DATA/ItemsUseless найден, но без точного ключа "
                    "движок его не использует"
                    if local_payload
                    else ""
                )
                + ". Игра продолжит работу, однако запишет повторяющееся "
                "«Can not find image for useless item» и подставит Usl_FishCont",
                source,
                location,
                evidence,
            )
        )
    return issues
