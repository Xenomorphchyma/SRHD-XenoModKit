"""Static XenoNativeLoader settings inspection. No plugin code runs here."""
from __future__ import annotations

import ctypes
import os
import re
import struct
from pathlib import Path
from typing import Callable

SETTINGS_EXPORT = "XenoPlugin_SettingsV1"
RESOURCE = "XENO_DEFAULT_INI"
LIMIT = 1024 * 1024


def default_resource(data: bytes, directory: int, offset: Callable[[int, int], int], resource: str = RESOURCE) -> bytes | None:
    """Follow only RT_RCDATA -> XENO_DEFAULT_INI -> language, with bounded relative offsets."""
    rva, size = struct.unpack_from("<II", data, directory + 16)
    if not rva:
        return None
    base = offset(rva, size)

    def at(pos: int, count: int) -> int:
        if pos + count > size:
            raise ValueError("Недопустимое смещение в ресурсах PE")
        return base + pos

    flag = 1 << 31

    def children(pos: int):
        named, numeric = struct.unpack_from("<HH", data, at(pos, 16) + 12)
        count = named + numeric
        table = at(pos + 16, count * 8)
        for i in range(count):
            yield struct.unpack_from("<II", data, table + i * 8)

    for kind, branch in children(0):
        if kind != 10 or not branch & flag:
            continue
        for name, leaf in children(branch ^ flag):
            if not name & flag or not leaf & flag:
                continue
            pos = name ^ flag
            n, = struct.unpack_from("<H", data, at(pos, 2))
            if n != len(resource):
                continue
            start = at(pos + 2, n * 2)
            if data[start:start + n * 2].decode("utf-16-le").upper() != resource:
                continue
            entries = list(children(leaf ^ flag))
            if len(entries) != 1 or entries[0][1] & flag:
                raise ValueError("Ожидается единственный языковой вариант ресурса")
            address, count = struct.unpack_from("<II", data, at(entries[0][1], 16))
            if not 0 < count <= LIMIT:
                raise ValueError("Размер ресурса INI вне диапазона 1..1048576")
            start = offset(address, count)
            return data[start:start + count]
    return None


def write_resource(staged: Path, content: bytes) -> None:
    """Caller owns a disposable, unsigned staging copy. No LoadLibrary on the plugin."""
    if os.name != "nt":
        raise ValueError("Для embed_native_defaults требуется Windows")
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr, text, integer = ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int
    begin, update, finish = api.BeginUpdateResourceW, api.UpdateResourceW, api.EndUpdateResourceW
    begin.argtypes, begin.restype = (text, integer), ptr
    update.argtypes = (ptr, ptr, text, ctypes.c_ushort, ptr, ctypes.c_uint32)
    finish.argtypes = (ptr, integer)
    handle = begin(str(staged), False)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    commit = False
    try:
        if not update(handle, 10, RESOURCE, 0, content, len(content)):
            raise ctypes.WinError(ctypes.get_last_error())
        commit = True
    finally:
        if not finish(handle, not commit) and commit:
            raise ctypes.WinError(ctypes.get_last_error())


def settings_schema(text: str, template: dict | None = None) -> tuple[dict, list[str]]:
    """Only report INI evidence. A PE export alone says nothing about individual live keys."""
    fields, errors = {}, []
    section = note = ""
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if line.startswith((";", "#")):
            note = line[1:]
            continue
        if line.startswith("[") and line.endswith("]"):
            section, note = line[1:-1].strip(), ""
            continue
        key, sep, raw = line.partition("=")
        if not sep or not section or not key.strip() or "\0" in line:
            errors.append(f"Некорректная строка {i}")
            continue
        key = key.strip()
        label = f"{section}.{key}"
        ident = (section.casefold(), key.casefold())
        hint, note = note, ""
        if ident in fields:
            errors.append(f"{label} повторяется в строке {i}")
            continue
        if not all(re.fullmatch(r"[a-zA-Z0-9_. -]{1,100}", part) for part in (section, key)):
            errors.append(f"{label} пропускается меню из-за имени")
        token = re.split("[;#]", raw, maxsplit=1)[0].strip().casefold()
        default = (template or {}).get(ident, {})
        bounds = re.search(r"([+-]?[0-9]+)\s*\.\.\s*([+-]?[0-9]+)", hint)
        limits = default.get("range")
        if bounds and not limits:
            if max(map(len, bounds.groups())) > 11:
                errors.append(f"{label} имеет недопустимый диапазон")
            else:
                limits = list(map(int, bounds.groups()))
        literal_bool = token in ("yes", "no", "true", "false", "on", "off")
        numeric = bool(re.fullmatch(r"-?[0-9]+", token))
        compact_list = bool(re.search(r"\S[;#]\S", raw))
        # A lone 0/1 does not prove that a setting is an integer or a switch.
        if ident == ("plugin", "enabled") or default.get("kind") == "bool" or re.search(r"@bool\b", hint, re.I):
            kind = "bool"
        elif limits or default.get("kind") == "int" or re.search(r"@int\b", hint, re.I):
            kind = "int"
        elif compact_list:
            kind = "text"
        elif literal_bool:
            kind = "bool"
        elif token in ("0", "1"):
            kind = "unspecified"
        else:
            kind = "int" if numeric else "text"
        row = {"name": label, "kind": kind}
        if default.get("new_game_only_hint"):
            row["new_game_only_hint"] = True
        if kind == "bool" and not literal_bool and token not in ("0", "1"):
            errors.append(f"{label} ожидает переключатель")
        elif kind == "int":
            if limits:
                row["range"] = limits
            if not numeric:
                errors.append(f"{label} ожидает целое число")
            elif len(token) > 11 or not -(2**31) <= int(token) < 2**31:
                errors.append(f"{label} вне диапазона int32")
            elif limits:
                lo, hi = limits
                if not -(2**31) <= lo <= int(token) <= hi < 2**31:
                    errors.append(f"{label} вне диапазона {lo}..{hi}")
        fields[ident] = row
    if len(fields) > 4096:
        errors.append("Более 4096 ключей")
    if not fields:
        errors.append("Нет параметров INI")
    return fields, errors


def settings_log(path: str | Path, session: str | None = None) -> dict:
    policy = re.compile(r"settings_policy plugin=(.*?) live=\[(.*?)\] restart=\[(.*?)\]")
    scope = re.compile(r"settings_new_game_only plugin=(.*?) keys=\[(.*?)\]")
    result = None
    pending = {}
    with Path(path).open(encoding="utf-8-sig", errors="replace") as stream:
        for raw in stream:
            line = re.sub(r"^\[[^]]+\]\s*", "", raw.strip())
            if line.startswith("session_start "):
                if session and result is not None:
                    break
                header = dict(re.findall(r"(\w+)=(\S+)", line))
                if session and header.get("id") != session:
                    continue
                pending = {}
                result = {"session": header.get("id"), "version": header.get("version"),
                          "plugins": {}, "events": [], "menu_opens": 0}
            if result is None:
                continue
            match = policy.fullmatch(line)
            if match:
                plugin, live, restart = match.groups()
                pending[plugin] = {"live": live.split(",") if live else [],
                                   "restart": restart.split(",") if restart else []}
            elif match := scope.fullmatch(line):
                plugin, keys = match.groups()
                if plugin in pending and keys:
                    pending[plugin]["new_game_only"] = keys.split(",")
            elif line.startswith("settings_open "):
                result["plugins"], pending = pending, {}
                result["menu_opens"] += 1
            elif line.startswith(("settings_save=", "settings_restart=", "settings_rollback=",
                                  "settings_live=", "settings_stall ", "ini_defaults=skipped")):
                result["events"].append(line)
    if result is None:
        raise ValueError("Сессия XenoNativeLoader не найдена")
    if pending:
        result["plugins"] = pending
    return result


def embedding_inputs(paths):
    """The same virtual inventory is used before and after generating artifacts."""
    names = {str(p).replace("\\", "/").casefold(): p for p in paths}
    configs = []
    for name in names:
        if name == "xenonativeplugin.ini" or (
            name.startswith("native/") and (name.endswith("/xenonativeplugin.ini") or name.endswith(".xenomanifest.ini"))
        ):
            raise ValueError("Для встраивания INI нужны автоматические плагины без манифеста")
        if name.startswith("native/") and name.endswith(".xenoplugin.dll"):
            ini = name[:-4] + ".ini"
            if ini not in names:
                raise ValueError(f"Отсутствует шаблон {ini}")
            configs.append(names[ini])
    if not configs:
        raise ValueError("Для встраивания INI требуется Native/*.XenoPlugin.dll")
    return configs


def literal_bindings(source: str) -> dict:
    """Optional hints from literal XenoSettingsV1::Bind calls in the starter source.

    Never evaluate expressions. Conflicting or computed limits remain unknown.
    """
    bindings = {}
    ambiguous = set()
    pattern = re.compile(
        r'^\s*(?:if\s*\(\s*)?\w+\.Bind\(\s*L"([A-Za-z0-9_. -]+)"\s*,\s*'
        r'L"([A-Za-z0-9_. -]+)"\s*,\s*[\w.]+\s*,\s*(-?\d{1,10})\s*,\s*(-?\d{1,10})\s*\)'
    )
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    for line in source.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        group, name, low, high = match.groups()
        ident = group.casefold(), name.casefold()
        bounds = [int(low), int(high)]
        hint = {"kind": "bool" if bounds == [0, 1] else "int", "range": bounds}
        if ident in bindings and bindings[ident] != hint:
            ambiguous.add(ident)
        bindings[ident] = hint
    hints = {key: value for key, value in bindings.items() if key not in ambiguous}
    for group, name in re.findall(
        r'^\s*\w+\.NewGameOnly\(\s*L"([A-Za-z0-9_. -]+)"\s*,\s*L"([A-Za-z0-9_. -]+)"\s*\)\s*;',
        source, re.M,
    ):
        hints.setdefault((group.casefold(), name.casefold()), {})["new_game_only_hint"] = True
    return hints
