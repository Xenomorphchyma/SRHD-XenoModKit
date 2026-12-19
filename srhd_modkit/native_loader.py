from __future__ import annotations

import configparser
import hashlib
import json
import locale
import os
import re
import struct
import tempfile
import tomllib
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import wraps
from pathlib import Path, PureWindowsPath
from typing import Any, Iterable

from .files import iter_files
from .native_settings import (
    LIMIT,
    SETTINGS_EXPORT,
    default_resource,
    embedding_inputs,
    literal_bindings,
    settings_schema,
    write_resource,
)

NATIVE_LOADER_SCHEMA = "srhd-modkit-native-loader-v1"
NATIVE_LOADER_MINIMUM_VERSION = "0.6.5"
NATIVE_LOADER_TESTED_VERSION = "0.8.0"
NATIVE_LOADER_SOURCE_URL = "https://github.com/Xenomorphchyma/XenoMods"
# Public compatibility alias retained for callers that used the original API.
NATIVE_LOADER_VERSION = NATIVE_LOADER_MINIMUM_VERSION
NATIVE_HOST_API = 1
NATIVE_SCRIPT_API_SCHEMA = "srhd-modkit-native-script-api-v1"
_QUERY_EXPORT = "XenoPlugin_Query"
_INITIALIZE_EXPORT = "XenoPlugin_Initialize"
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True, slots=True)
class NativeLoaderIssue:
    severity: str
    code: str
    message: str
    path: str | None = None
    remediation: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "path": self.path,
            "remediation": self.remediation,
        }


@dataclass(frozen=True, slots=True)
class PeDllInfo:
    path: Path
    machine: int
    architecture: str
    pe_kind: str
    is_dll: bool
    exports: tuple[str, ...]
    sha256: str
    defaults: bytes | None = None
    signed: bool = False
    manifest_data: bytes | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "machine": f"0x{self.machine:04X}",
            "architecture": self.architecture,
            "pe_kind": self.pe_kind,
            "is_dll": self.is_dll,
            "exports": list(self.exports),
            "settings_export": SETTINGS_EXPORT in self.exports,
            "embedded_manifest": self.manifest_data is not None,
            "embedded_defaults": self.defaults is not None,
            "certificate_table": self.signed,
            "sha256": self.sha256,
        }


@dataclass(frozen=True, slots=True)
class NativePluginInfo:
    source: str
    manifest: Path | None
    dll: Path | None
    config: Path | None
    enabled: bool
    legacy: bool
    pe: PeDllInfo | None = None
    settings: tuple[dict, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "manifest": str(self.manifest) if self.manifest is not None else None,
            "dll": str(self.dll) if self.dll is not None else None,
            "config": str(self.config) if self.config is not None else None,
            "enabled": self.enabled,
            "legacy": self.legacy,
            "pe": self.pe.as_dict() if self.pe is not None else None,
            "settings": list(self.settings),
        }


@dataclass(frozen=True, slots=True)
class NativeScriptFunctionInfo:
    """A script function supplied by a Native Loader plugin.

    ``verified`` is true only for a sidecar manifest.  A legacy plugin can
    register a function from a private runtime hook without exporting a PE
    symbol; in that case ModKit records a conservative embedded-name
    candidate instead of pretending that the registration was proven.
    """

    name: str
    arities: tuple[int, ...]
    source: str
    dll: Path | None = None
    verified: bool = False
    enabled: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "arities": list(self.arities),
            "source": self.source,
            "dll": str(self.dll) if self.dll is not None else None,
            "verified": self.verified,
            "enabled": self.enabled,
        }


@dataclass(frozen=True, slots=True)
class NativeLoaderReport:
    root: Path
    plugins: tuple[NativePluginInfo, ...]
    issues: tuple[NativeLoaderIssue, ...]
    detected: bool
    complete: bool
    schema: str = NATIVE_LOADER_SCHEMA

    @property
    def valid(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def as_dict(self) -> dict[str, Any]:
        embedded = any(p.pe and (p.pe.defaults or p.pe.manifest_data) for p in self.plugins)
        return {
            "schema": self.schema,
            "root": str(self.root),
            "loader": {
                "minimum_version": "0.8.4" if embedded else NATIVE_LOADER_VERSION,
                "host_api_minimum": NATIVE_LOADER_VERSION,
                "base_template_tested_version": NATIVE_LOADER_TESTED_VERSION,
                **({} if embedded else {"tested_version": NATIVE_LOADER_TESTED_VERSION}),
                "embedded_ini_version": "0.8.4",
                "settings_version": "0.8.4",
                "source": NATIVE_LOADER_SOURCE_URL,
                "host_api": NATIVE_HOST_API,
                "activation": "active-ModCFG-entry + ModuleInfo Priority/Dependence",
                "runtime_query_executed": False,
            },
            "detected": self.detected,
            "valid": self.valid,
            "complete": self.complete,
            "layout": {
                "recommended": "single-plugin-config",
                "mod_root": ["ModuleInfo.txt", "Native/", "SOURCE/"],
                "runtime": [
                    "Native/<Plugin>.XenoPlugin.dll",
                    "Native/<Plugin>.XenoPlugin.ini or XENO_DEFAULT_INI (0.8.4+)",
                ],
                "source": ["SOURCE/Native/<Plugin>/", "SOURCE/Native/build.ps1"],
                "rules": [
                    "Выберите automatic INI рядом с <Plugin>.XenoPlugin.dll ИЛИ один корневой XenoNativePlugin.ini; не создавайте оба варианта для одной DLL",
                    "В automatic INI Dll=<Plugin>.XenoPlugin.dll; в корневом manifest Dll=Native\\<Plugin>.dll",
                    "XenoCore.dll, dsound.dll и XenoNative.ini устанавливаются рядом с Rangers.exe и не входят в мод",
                    "Native Script API sidecar (*.XenoScriptApi.json) хранится в SOURCE/Native и не публикуется в игровом архиве",
                ],
                "detected_config_files": sorted(
                    str(path) for plugin in self.plugins
                    for path in {plugin.manifest, plugin.config} if path and path.is_file()
                ),
            },
            "plugins": [plugin.as_dict() for plugin in self.plugins],
            "issues": [issue.as_dict() for issue in self.issues],
            "summary": {
                "plugins": len(self.plugins),
                "enabled": sum(plugin.enabled for plugin in self.plugins),
                "errors": sum(issue.severity == "error" for issue in self.issues),
                "warnings": sum(issue.severity == "warning" for issue in self.issues),
            },
        }


def _u16(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 2 > len(data):
        raise ValueError("PE обрезан при чтении uint16")
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise ValueError("PE обрезан при чтении uint32")
    return struct.unpack_from("<I", data, offset)[0]


_inspection: ContextVar[dict[str, PeDllInfo] | None] = ContextVar("native_inspection", default=None)


def inspection_scope(func):
    """Bound parsed PE metadata to a single build, including nested plans."""
    @wraps(func)
    def run(*args, **kwargs):
        if _inspection.get() is not None:
            return func(*args, **kwargs)
        token = _inspection.set({})
        try:
            return func(*args, **kwargs)
        finally:
            _inspection.reset(token)
    return run


def inspect_native_dll(path: str | Path) -> PeDllInfo:
    source = Path(path).resolve()
    data = source.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    cache = _inspection.get()
    if cache is not None and digest in cache:
        return replace(cache[digest], path=source)
    info = _parse_pe(source, data, digest)
    if cache is not None and len(cache) < 64:
        cache[digest] = info
    return info


def _parse_pe(source: Path, data: bytes, digest: str) -> PeDllInfo:
    if len(data) < 64 or data[:2] != b"MZ":
        raise ValueError("файл не имеет DOS/PE сигнатуры MZ")
    pe_offset = _u32(data, 0x3C)
    if pe_offset + 24 > len(data) or data[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise ValueError("файл не имеет сигнатуры PE\\0\\0")
    coff = pe_offset + 4
    machine = _u16(data, coff)
    section_count = _u16(data, coff + 2)
    optional_size = _u16(data, coff + 16)
    characteristics = _u16(data, coff + 18)
    optional = coff + 20
    magic = _u16(data, optional)
    if magic == 0x10B:
        pe_kind = "PE32"
        directory = optional + 96
    elif magic == 0x20B:
        pe_kind = "PE32+"
        directory = optional + 112
    else:
        raise ValueError(f"неподдерживаемая PE optional-header magic 0x{magic:04X}")
    if optional + optional_size > len(data):
        raise ValueError("PE optional header обрезан")
    export_rva = _u32(data, directory) if directory + 8 <= optional + optional_size else 0
    section_table = optional + optional_size
    sections: list[tuple[int, int, int, int]] = []
    for index in range(section_count):
        entry = section_table + index * 40
        if entry + 40 > len(data):
            raise ValueError("таблица секций PE обрезана")
        virtual_size = _u32(data, entry + 8)
        virtual_address = _u32(data, entry + 12)
        raw_size = _u32(data, entry + 16)
        raw_offset = _u32(data, entry + 20)
        sections.append((virtual_address, max(virtual_size, raw_size), raw_offset, raw_size))

    def rva_offset(rva: int, size: int = 1) -> int:
        for virtual, span, raw, raw_size in sections:
            if virtual <= rva and rva + size <= virtual + span:
                offset = raw + (rva - virtual)
                if offset + size > len(data) or rva - virtual + size > raw_size:
                    raise ValueError(f"RVA 0x{rva:X} указывает за файловые данные секции")
                return offset
        if rva + size <= len(data):
            return rva
        raise ValueError(f"RVA 0x{rva:X} не принадлежит PE-секции")

    exports: list[str] = []
    if export_rva:
        export = rva_offset(export_rva, 40)
        number_of_names = _u32(data, export + 24)
        names_rva = _u32(data, export + 32)
        if number_of_names > 65536:
            raise ValueError(f"неправдоподобное число экспортов PE: {number_of_names}")
        names_offset = rva_offset(names_rva, number_of_names * 4) if number_of_names else 0
        for index in range(number_of_names):
            name_rva = _u32(data, names_offset + index * 4)
            name_offset = rva_offset(name_rva)
            end = data.find(b"\0", name_offset, min(len(data), name_offset + 4096))
            if end < 0:
                raise ValueError("имя PE-экспорта не завершено NUL")
            exports.append(data[name_offset:end].decode("ascii", errors="replace"))

    architecture = {0x014C: "x86", 0x8664: "x64", 0x01C4: "arm"}.get(
        machine, f"machine-0x{machine:04X}"
    )
    return PeDllInfo(
        source,
        machine,
        architecture,
        pe_kind,
        bool(characteristics & 0x2000),
        tuple(sorted(set(exports), key=str.casefold)),
        digest,
        default_resource(data, directory, rva_offset) if directory + 24 <= optional + optional_size else None,
        bool(directory + 40 <= optional + optional_size and _u32(data, directory + 32)),
        default_resource(data, directory, rva_offset, "XENO_MANIFEST_INI")
        if directory + 24 <= optional + optional_size else None,
    )


_SCRIPT_API_MANIFEST_SUFFIXES = (
    ".xenoscriptapi.json",
    ".xeno-script-api.json",
    ".script-api.json",
)
_SCRIPT_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _native_script_api_manifests(root: Path) -> list[Path]:
    return sorted(
        (
            path
            for path in iter_files(root)
            if path.name.casefold().endswith(_SCRIPT_API_MANIFEST_SUFFIXES)
            and any(part.casefold() in {"source", "sources", "native"} for part in path.relative_to(root).parts[:-1])
            and not any(part.casefold().startswith(".srhd-") for part in path.relative_to(root).parts)
        ),
        key=lambda path: str(path).casefold(),
    )


def _native_script_api_dlls(root: Path) -> list[tuple[Path, bool]]:
    """Return plugin DLLs and their static Enabled state without loading them."""

    native = _native_tree(root)
    if native is None:
        return []
    candidates: dict[str, tuple[Path, bool]] = {}
    for path in iter_files(native):
        folded = path.name.casefold()
        if folded.endswith(".xenoplugin.dll"):
            candidates[str(path.resolve()).casefold()] = (path, True)
    configs = [
        path
        for path in iter_files(root)
        if path.name.casefold() in {"xenonativeplugin.ini", "xenonativeplugin.cfg"}
        or path.name.casefold().endswith(".xenomanifest.ini")
    ]
    for config in configs:
        try:
            parser = _read_ini(config)
            section = _section_name(parser, "Plugin")
            if section is None:
                continue
            value = parser.get(section, "Dll", fallback="").strip()
            if not value:
                continue
            enabled, _valid = _bool_value(parser, "Plugin", "Enabled", True)
            dll = _manifest_relative_path(config, value, root)
            if dll.is_file() and dll.suffix.casefold() == ".dll":
                candidates[str(dll.resolve()).casefold()] = (dll, enabled)
        except Exception:
            # The normal validator reports malformed manifests.  Discovery is
            # deliberately best-effort and must never hide that validator's
            # diagnostics or execute an untrusted config.
            continue
    return sorted(candidates.values(), key=lambda item: str(item[0]).casefold())


def _embedded_script_names(path: Path, wanted: set[str]) -> set[str]:
    """Find exact RScript-like names embedded in a legacy DLL.

    Native Loader legacy plugins commonly keep their registration table as
    UTF-16 strings and expose no PE exports.  Matching only names already
    called by the RSON avoids treating arbitrary strings in a DLL as APIs.
    """

    if not wanted:
        return set()
    data = path.read_bytes()
    found: set[str] = set()
    for name in wanted:
        encoded_ascii = name.encode("ascii", errors="ignore") + b"\0"
        encoded_utf16 = name.encode("utf-16le") + b"\0\0"
        if encoded_ascii in data or encoded_utf16 in data:
            found.add(name)
    return found


def _manifest_dll_for_api(manifest: Path, raw: dict[str, Any], root: Path) -> Path | None:
    value = raw.get("dll")
    if value is None:
        stem = manifest.name
        for suffix in _SCRIPT_API_MANIFEST_SUFFIXES:
            if stem.casefold().endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        for candidate in (manifest.with_name(stem + ".dll"), manifest.parent / "Native" / (stem + ".dll")):
            if candidate.is_file():
                return candidate.resolve()
        return None
    if not isinstance(value, str):
        raise ValueError("поле dll в Native Script API manifest должно быть строкой")
    return _manifest_relative_path(manifest, value, root)


def discover_native_script_functions(
    root: str | Path,
    *,
    wanted: Iterable[str] = (),
) -> tuple[dict[str, NativeScriptFunctionInfo], tuple[NativeLoaderIssue, ...]]:
    """Discover functions registered by XenoNativeLoader without DLL execution.

    Explicit ``*.XenoScriptApi.json`` sidecars provide names and arities.  For
    legacy DLLs without a sidecar, an exact ASCII/UTF-16 name match is only a
    candidate and is reported as unverified; it is never silently treated as
    a built-in API.  This is the safe middle ground for hooks such as
    ``StarMapGetObjectCluster`` which are not PE exports.
    """

    resolved_root = Path(root).resolve()
    wanted_names = {str(value) for value in wanted if _SCRIPT_IDENTIFIER_RE.fullmatch(str(value))}
    functions: dict[str, NativeScriptFunctionInfo] = {}
    issues: list[NativeLoaderIssue] = []
    for manifest in _native_script_api_manifests(resolved_root):
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("schema") != NATIVE_SCRIPT_API_SCHEMA:
                raise ValueError(f"ожидалась schema={NATIVE_SCRIPT_API_SCHEMA}")
            dll = _manifest_dll_for_api(manifest, raw, resolved_root)
            if dll is None or not dll.is_file():
                raise ValueError("manifest ссылается на отсутствующую DLL; укажите относительный путь dll")
            functions_raw = raw.get("functions")
            if not isinstance(functions_raw, list):
                raise ValueError("поле functions должно быть массивом")
            enabled = True
            for function in functions_raw:
                if not isinstance(function, dict):
                    raise ValueError("элемент functions должен быть объектом")
                name = function.get("name")
                if not isinstance(name, str) or _SCRIPT_IDENTIFIER_RE.fullmatch(name) is None:
                    raise ValueError(f"недопустимое имя функции {name!r}")
                raw_arity = function.get("arity", function.get("arities", []))
                if isinstance(raw_arity, int):
                    arities = (raw_arity,)
                elif isinstance(raw_arity, list) and all(isinstance(item, int) and item >= 0 for item in raw_arity):
                    arities = tuple(sorted(set(raw_arity)))
                elif raw_arity in (None, []):
                    arities = ()
                else:
                    raise ValueError(f"недопустимая arity для {name}")
                if any(item < 0 for item in arities):
                    raise ValueError(f"отрицательная arity для {name}")
                functions[name.casefold()] = NativeScriptFunctionInfo(
                    name, arities, "manifest", dll, True, enabled
                )
        except Exception as exc:
            issues.append(
                NativeLoaderIssue(
                    "error",
                    "native-loader-script-api-manifest-invalid",
                    f"Не удалось прочитать Native Script API manifest: {exc}",
                    str(manifest),
                    "Используйте schema srhd-modkit-native-script-api-v1 и не запускайте DLL для генерации отчёта.",
                )
            )

    for dll, enabled in _native_script_api_dlls(resolved_root):
        embedded = _embedded_script_names(dll, wanted_names)
        if not enabled:
            for name in sorted(embedded, key=str.casefold):
                issues.append(
                    NativeLoaderIssue(
                        "error",
                        "native-loader-script-api-plugin-disabled",
                        f"RSON вызывает {name}, но DLL {dll.name} указана как Enabled=0; игра завершит выполнение с Not link var, пока плагин не будет включён",
                        str(dll),
                        "Включите plugin только если он совместим с текущей сборкой игры; иначе удалите вызов или добавьте корректную зависимость.",
                    )
                )
            continue
        for name in embedded:
            folded = name.casefold()
            if folded in functions:
                continue
            functions[folded] = NativeScriptFunctionInfo(
                name, (), "embedded-name", dll, False, enabled
            )
    return functions, tuple(issues)


def _decode_ini(path: Path) -> str:
    return _decode_config(path.read_bytes())


def _decode_config(data: bytes) -> str:
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16")
    if data.startswith(b"\xfe\xff"):
        raise UnicodeError("XenoNativeLoader Host API V1 поддерживает UTF-16LE BOM, но не UTF-16BE")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        encoding = locale.getpreferredencoding(False) or "cp1251"
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            return data.decode("cp1251")


def _read_ini(path: Path) -> configparser.ConfigParser:
    # Windows profile APIs tolerate repeated keys/sections in old INI files.
    # Do not reject a mod config more strictly than the Loader itself.
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str.casefold
    parser.read_string(_decode_ini(path), source=str(path))
    return parser


def _section_name(parser: configparser.ConfigParser, wanted: str) -> str | None:
    folded = wanted.casefold()
    return next((section for section in parser.sections() if section.casefold() == folded), None)


def _bool_value(
    parser: configparser.ConfigParser,
    section: str,
    key: str,
    default: bool,
) -> tuple[bool, bool]:
    actual_section = _section_name(parser, section)
    if actual_section is None or not parser.has_option(actual_section, key):
        return default, True
    raw = re.split("[;#]", parser.get(actual_section, key), maxsplit=1)[0].strip().casefold()
    if raw in _TRUE_VALUES:
        return True, True
    if raw in _FALSE_VALUES:
        return False, True
    return default, False


def _inside(root: Path, path: Path) -> bool:
    resolved_root = root.resolve()
    resolved = path.resolve(strict=False)
    return resolved == resolved_root or resolved_root in resolved.parents


def _manifest_relative_path(manifest: Path, value: str, root: Path) -> Path:
    raw = value.strip().replace("/", "\\")
    windows = PureWindowsPath(raw)
    if not raw or windows.is_absolute() or windows.drive or ".." in windows.parts:
        raise ValueError(f"небезопасный относительный путь {value!r}")
    candidate = manifest.parent.joinpath(*windows.parts)
    if not _inside(root, candidate):
        raise ValueError(f"путь выходит за корень мода: {value!r}")
    return candidate.resolve(strict=False)


def _native_tree(root: Path) -> Path | None:
    return next(
        (child for child in root.iterdir() if child.is_dir() and child.name.casefold() == "native"),
        None,
    )


def _plugin_pe_issues(path: Path, pe: PeDllInfo, legacy: bool) -> list[NativeLoaderIssue]:
    issues: list[NativeLoaderIssue] = []
    if pe.architecture != "x86" or pe.pe_kind != "PE32":
        issues.append(
            NativeLoaderIssue(
                "error",
                "native-loader-plugin-not-x86",
                f"Space Rangers HD и XenoNativeLoader требуют x86 PE32 DLL, получено {pe.architecture} {pe.pe_kind}",
                str(path),
                "Соберите плагин компилятором MSVC x86.",
            )
        )
    if not pe.is_dll:
        issues.append(
            NativeLoaderIssue(
                "error",
                "native-loader-plugin-not-dll",
                "PE-файл не имеет флага IMAGE_FILE_DLL",
                str(path),
            )
        )
    if not legacy:
        if SETTINGS_EXPORT not in pe.exports and any(
            re.fullmatch(r"_?XenoPlugin_SettingsV1(?:@\d+)?", name, re.I) for name in pe.exports
        ):
            issues.append(NativeLoaderIssue(
                "warning", "native-loader-settings-export-invalid",
                "Регистр или декорация XenoPlugin_SettingsV1 расходится с ABI. Потребуется перезапуск.",
                str(path), "В .def укажите XenoPlugin_SettingsV1=_XenoPlugin_SettingsV1@4",
            ))
        missing = [
            name
            for name in (_QUERY_EXPORT, _INITIALIZE_EXPORT)
            if name not in pe.exports
        ]
        if missing:
            issues.append(
                NativeLoaderIssue(
                    "error",
                    "native-loader-plugin-abi-export-missing",
                    "Современный plugin-DLL не экспортирует " + ", ".join(missing),
                    str(path),
                    "Экспортируйте обе C ABI-функции через extern \"C\" и .def без декорированного публичного имени.",
                )
            )
    return issues


@inspection_scope
def validate_native_mod(path: str | Path) -> NativeLoaderReport:
    root = Path(path).resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    files = iter_files(root)
    native = _native_tree(root)
    root_manifests = [
        item for item in files
        if item.parent == root and item.name.casefold() == "xenonativeplugin.ini"
    ]
    native_files = iter_files(native) if native is not None else []
    manifests = root_manifests + [
        item
        for item in native_files
        if item.name.casefold() == "xenonativeplugin.ini"
        or item.name.casefold().endswith(".xenomanifest.ini")
    ]
    automatic_dlls = [
        item for item in native_files if item.name.casefold().endswith(".xenoplugin.dll")
    ]
    detected = bool(manifests or automatic_dlls)
    plugins: list[NativePluginInfo] = []
    issues: list[NativeLoaderIssue] = []
    discovered_paths: set[str] = set()

    embedded_manifest = None
    # This is the only built-in mod for which the loader seeds a manifest.
    hangar = root / "XenoHangarPaging.Runtime.dll"
    if root.name.casefold() == "xenohangarpaging" and hangar in files and not root_manifests:
        try:
            embedded_manifest = inspect_native_dll(hangar).manifest_data
            if embedded_manifest:
                manifests.append(root / "XenoNativePlugin.ini")
                detected = True
        except (OSError, ValueError) as exc:
            issues.append(NativeLoaderIssue("error", "native-loader-plugin-pe-invalid", str(exc), str(hangar)))

    for bundled in files:
        if bundled.name.casefold() not in {"xenocore.dll", "dsound.dll", "xenonative.ini"}:
            continue
        issues.append(
            NativeLoaderIssue(
                "warning",
                "native-loader-runtime-bundled-in-mod",
                f"{bundled.name} относится к установке XenoNativeLoader рядом с Rangers.exe, а не к каталогу обычного мода",
                str(bundled),
                "Поставляйте plugin-DLL мода отдельно; сам Loader устанавливается пользователем один раз.",
            )
        )

    def inspect_plugin(
        *,
        source: str,
        manifest: Path | None,
        dll: Path | None,
        config: Path | None,
        enabled: bool,
        legacy: bool,
    ) -> None:
        pe: PeDllInfo | None = None
        if dll is not None:
            key = str(dll.resolve(strict=False)).casefold()
            if key in discovered_paths:
                issues.append(
                    NativeLoaderIssue(
                        "warning",
                        "native-loader-plugin-discovered-twice",
                        "Одна DLL обнаруживается manifest- и automatic-механизмом; Loader оставит только первое в порядке discovery",
                        str(dll),
                    )
                )
            else:
                discovered_paths.add(key)
            if not dll.is_file():
                issues.append(
                    NativeLoaderIssue(
                        "error",
                        "native-loader-plugin-dll-missing",
                        "Manifest ссылается на отсутствующую plugin-DLL",
                        str(dll),
                    )
                )
            else:
                try:
                    pe = inspect_native_dll(dll)
                    issues.extend(_plugin_pe_issues(dll, pe, legacy))
                except Exception as exc:
                    issues.append(
                        NativeLoaderIssue(
                            "error",
                            "native-loader-plugin-pe-invalid",
                            str(exc),
                            str(dll),
                        )
                    )
        fields = {}
        if not legacy and pe is not None:
            sources = []
            hints = {}
            if source == "automatic" and SETTINGS_EXPORT in pe.exports and not pe.defaults:
                stem = dll.name[:-len(".XenoPlugin.dll")]
                cpp = root / "SOURCE" / "Native" / stem / (stem + ".cpp")
                if cpp in files and cpp.stat().st_size <= LIMIT:
                    hints = literal_bindings(cpp.read_text(encoding="utf-8-sig", errors="replace"))
            if pe.defaults is not None:
                if source != "automatic":
                    issues.append(NativeLoaderIssue("warning", "native-loader-defaults-layout",
                        "Для обычного плагина с манифестом XENO_DEFAULT_INI не создаёт файл автоматически", str(dll)))
                sources.append((dll, pe.defaults))
                if source == "automatic" and config and not config.is_file():
                    try:
                        parser = configparser.ConfigParser(interpolation=None, strict=False)
                        parser.read_string(_decode_config(pe.defaults))
                        enabled, _ = _bool_value(parser, "Plugin", "Enabled", True)
                    except (configparser.Error, UnicodeError):
                        pass  # settings_schema below reports invalid templates
            if config and config.is_file() and config != manifest:
                try:
                    if config.stat().st_size <= LIMIT:
                        sources.append((config, config.read_bytes()))
                    else:
                        issues.append(NativeLoaderIssue("warning", "native-loader-settings-size",
                                                        "Меню пропускает INI больше 1 МиБ", str(config)))
                except OSError as exc:
                    issues.append(NativeLoaderIssue("warning", "native-loader-settings-read", str(exc), str(config)))
            for path, content in sources:
                try:
                    rows, problems = settings_schema(_decode_config(content), fields or hints)
                except UnicodeError as exc:
                    rows, problems = {}, [str(exc)]
                fields.update(rows)
                for problem in problems:
                    issues.append(NativeLoaderIssue("warning", "native-loader-settings-invalid", problem, str(path)))
        plugins.append(NativePluginInfo(source, manifest, dll, config, enabled, legacy, pe, tuple(fields.values())))

    for manifest in sorted(manifests, key=lambda value: str(value).casefold()):
        try:
            if embedded_manifest and manifest.parent == root:
                parser = configparser.ConfigParser(interpolation=None, strict=False)
                parser.read_string(_decode_config(embedded_manifest))
            else:
                parser = _read_ini(manifest)
        except Exception as exc:
            issues.append(
                NativeLoaderIssue("error", "native-loader-manifest-invalid", str(exc), str(manifest))
            )
            plugins.append(NativePluginInfo("manifest", manifest, None, None, False, False))
            continue
        plugin_section = _section_name(parser, "Plugin")
        if plugin_section is None:
            issues.append(
                NativeLoaderIssue(
                    "error",
                    "native-loader-manifest-plugin-section-missing",
                    "Manifest не содержит секцию [Plugin]",
                    str(manifest),
                )
            )
            plugins.append(NativePluginInfo("manifest", manifest, None, None, False, False))
            continue
        enabled, valid_enabled = _bool_value(parser, "Plugin", "Enabled", True)
        legacy, valid_legacy = _bool_value(parser, "Plugin", "Legacy", False)
        for key, valid in (("Enabled", valid_enabled), ("Legacy", valid_legacy)):
            if not valid:
                issues.append(
                    NativeLoaderIssue(
                        "warning",
                        "native-loader-manifest-bool-invalid",
                        f"[Plugin] {key} имеет неизвестное логическое значение; Loader применит default",
                        str(manifest),
                    )
                )
        dll_value = parser.get(plugin_section, "Dll", fallback="").strip()
        if not dll_value:
            issues.append(
                NativeLoaderIssue(
                    "error",
                    "native-loader-manifest-dll-missing",
                    "В [Plugin] отсутствует обязательный Dll",
                    str(manifest),
                )
            )
            inspect_plugin(
                source="manifest", manifest=manifest, dll=None, config=manifest, enabled=True, legacy=legacy
            )
            continue
        try:
            dll = _manifest_relative_path(manifest, dll_value, root)
            config_value = parser.get(plugin_section, "Config", fallback="").strip()
            config = (
                _manifest_relative_path(manifest, config_value, root)
                if config_value
                else manifest
            )
        except ValueError as exc:
            issues.append(
                NativeLoaderIssue(
                    "error", "native-loader-manifest-path-unsafe", str(exc), str(manifest)
                )
            )
            inspect_plugin(
                source="manifest", manifest=manifest, dll=None, config=None, enabled=True, legacy=legacy
            )
            continue
        if config != manifest and not config.is_file():
            issues.append(
                NativeLoaderIssue(
                    "warning",
                    "native-loader-plugin-config-missing",
                    "Manifest указывает отсутствующий Config; plugin получит путь, но сможет использовать только собственные defaults",
                    str(config),
                )
            )
        inspect_plugin(
            source="embedded-manifest" if embedded_manifest and manifest.parent == root else "manifest",
            manifest=manifest, dll=dll, config=config, enabled=enabled, legacy=legacy
        )

    for dll in sorted(automatic_dlls, key=lambda value: str(value).casefold()):
        config = dll.with_suffix(".ini")
        enabled = True
        if config.is_file():
            try:
                parser = _read_ini(config)
                enabled, valid = _bool_value(parser, "Plugin", "Enabled", True)
                if not valid:
                    issues.append(
                        NativeLoaderIssue(
                            "warning",
                            "native-loader-config-bool-invalid",
                            "[Plugin] Enabled имеет неизвестное значение; Loader применит default=1",
                            str(config),
                        )
                    )
            except Exception as exc:
                issues.append(
                    NativeLoaderIssue(
                        "warning",
                        "native-loader-plugin-config-unreadable",
                        f"ModKit не смог прочитать automatic config: {exc}; Loader может применить defaults",
                        str(config),
                    )
                )
        inspect_plugin(
            source="automatic",
            manifest=None,
            dll=dll,
            config=config,
            enabled=enabled,
            legacy=False,
        )

    # Static inspection deliberately never calls Query: doing so would execute
    # arbitrary mod code in ModKit's process. The loader itself resolves IDs
    # and exclusive capabilities at game start.
    complete = not detected
    return NativeLoaderReport(root, tuple(plugins), tuple(issues), detected, complete)


def _embed_staged_defaults(root: Path) -> None:
    """Only called on project build's disposable copy after overlays and artifacts."""
    inputs = embedding_inputs(p.relative_to(root).as_posix() for p in iter_files(root))
    report = validate_native_mod(root)
    if len(inputs) != len(report.plugins) or not report.valid or any(p.source != "automatic" for p in report.plugins):
        raise ValueError("embed_native_defaults требует automatic DLL без манифестов и ошибок native validate")
    problems = [i for i in report.issues if i.code == "native-loader-settings-invalid"]
    if problems:
        raise ValueError(f"{problems[0].path}: {problems[0].message}")
    for plugin in report.plugins:
        dll, ini = plugin.dll, plugin.config
        if not dll or not ini or not _inside(root, dll) or not _inside(root, ini):
            raise ValueError("Неверный путь DLL или INI")
        before = plugin.pe or inspect_native_dll(dll)
        if before.signed or _plugin_pe_issues(dll, before, False):
            raise ValueError(f"Требуется неподписанная PE32 DLL с корректными экспортами: {dll}")
        if not ini.is_file() or not 0 < ini.stat().st_size <= LIMIT:
            raise ValueError(f"Для встраивания требуется INI размером 1..1048576 байт: {ini}")
        content = ini.read_bytes()
        # Never update a hard link or the source DLL in place.
        with tempfile.TemporaryDirectory(dir=dll.parent) as folder:
            copy = Path(folder) / dll.name
            copy.write_bytes(dll.read_bytes())
            write_resource(copy, content)
            after = inspect_native_dll(copy)
            if after.defaults != content or after.exports != before.exports or after.machine != before.machine:
                raise ValueError(f"Проверка DLL после встраивания не пройдена: {dll}")
            os.replace(copy, dll)
        ini.unlink()


_SDK = Path(__file__).with_name("sdk")


def _cpp_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def initialize_native_mod(
    path: str | Path,
    *,
    plugin_id: str,
    name: str | None = None,
    version: str = "0.1.0",
    description: str = "Space Rangers HD native plugin",
    author: str = "Xenomorphchyma",
    capability: str = "none",
    settings: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Create a minimal, auditable Host API V1 plugin with optional menu support."""

    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,62}", plugin_id) is None:
        raise ValueError("plugin id должен начинаться с латинской буквы и содержать до 63 ASCII-символов")
    if capability not in {"none", "galaxy-generator"}:
        raise ValueError("capability должен быть none или galaxy-generator")
    root = Path(path).resolve()
    project_file = root.parent / "srhd-modkit.toml"
    generated = [
        root / "ModuleInfo.txt",
        root / "Native" / f"{plugin_id}.XenoPlugin.ini",
        root / "SOURCE" / "Native" / plugin_id / "xeno_plugin_api.h",
        root / "SOURCE" / "Native" / plugin_id / f"{plugin_id}.cpp",
        root / "SOURCE" / "Native" / plugin_id / f"{plugin_id}.def",
        root / "SOURCE" / "Native" / "build.ps1",
        project_file,
    ]
    source_dir = root / "SOURCE" / "Native" / plugin_id
    if settings:
        generated.append(source_dir / "xeno_settings_v1.h")
    existing = [item for item in generated if item.exists()]
    if existing and not overwrite:
        raise FileExistsError("Не перезаписаны существующие файлы: " + ", ".join(str(item) for item in existing))
    if project_file.is_file():
        # The project file lives beside the mod, so a folder shared by several
        # mods already holds another mod's project; --overwrite must not take it.
        try:
            other_root = tomllib.loads(project_file.read_text(encoding="utf-8")).get("mod_root")
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            other_root = None
        if not isinstance(other_root, str) or Path(other_root).as_posix().casefold() != root.name.casefold():
            raise FileExistsError(
                f"{project_file} описывает другой мод (mod_root={other_root!r}); "
                "создайте новый мод в отдельной папке проекта"
            )
    for parent in {item.parent for item in generated}:
        parent.mkdir(parents=True, exist_ok=True)
    selected_name = name or plugin_id
    capability_cpp = (
        "XENO_PLUGIN_CAP_GALAXY_GENERATOR" if capability == "galaxy-generator" else "0"
    )
    handler = startup = ""
    ini = "[Plugin]\nEnabled=1\n"
    if settings:
        handler = (_SDK / "example.cpp").read_text(encoding="utf-8")
        startup = '''    if (host->size >= sizeof(XenoPluginHostV1) && host->configGetInt && host->configGetBool) {
        current.chance = host->configGetInt(host->configPath,L"Rules",L"Chance",10,0,100);
        current.delay = host->configGetInt(host->configPath,L"Rules",L"Delay",5,1,300);
        current.startingCredits = host->configGetInt(host->configPath,L"Rules",L"StartingCredits",1000,0,100000);
        if (host->configGetBool(host->configPath,L"General",L"InstallHooks",FALSE)) {
            // Install verified startup-only hooks here.
        }
    }
'''
        ini += "\n[General]\n; @bool\nInstallHooks=0\n\n[Rules]\n; 0..100\nChance=10\n; 1..300\nDelay=5\n"
        ini += "; 0..100000\nStartingCredits=1000\n"
    cpp = f'''#include "xeno_plugin_api.h"
{handler}

extern "C" BOOL WINAPI XenoPlugin_Query(XenoPluginInfoV1* info) {{
    if (!info || info->size < XENO_PLUGIN_INFO_V1_BASE_SIZE) return FALSE;
    info->requiredHostApi = XENO_NATIVE_HOST_API_V1;
    lstrcpynW(info->id, L"{_cpp_literal(plugin_id)}", 64);
    lstrcpynW(info->version, L"{_cpp_literal(version)}", 32);
    lstrcpynW(info->description, L"{_cpp_literal(description)}", 160);
    if (info->size >= sizeof(XenoPluginInfoV1)) info->exclusiveCapabilities = {capability_cpp};
    return TRUE;
}}

extern "C" DWORD WINAPI XenoPlugin_Initialize(const XenoPluginHostV1* host) {{
    if (!host || host->size < XENO_PLUGIN_HOST_V1_BASE_SIZE || host->apiVersion < XENO_NATIVE_HOST_API_V1) return 1;
{startup}    if (host->log) host->log(L"{_cpp_literal(plugin_id)}", L"initialized");
    // Install only signature-verified hooks here. Return non-zero before partial mutation on unsupported EXE.
    return 0;
}}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID) {{
    if (reason == DLL_PROCESS_ATTACH) DisableThreadLibraryCalls(instance);
    return TRUE;
}}
'''
    definition = f'''LIBRARY "{plugin_id}.XenoPlugin.dll"
EXPORTS
    XenoPlugin_Query=_XenoPlugin_Query@4
    XenoPlugin_Initialize=_XenoPlugin_Initialize@4
'''
    if settings:
        definition += "    XenoPlugin_SettingsV1=_XenoPlugin_SettingsV1@4\n"
    build_script = f'''param([string]$OutputDirectory = (Join-Path $PSScriptRoot "..\\..\\Native"))
$ErrorActionPreference = "Stop"
$vswhere = "${{env:ProgramFiles(x86)}}\\Microsoft Visual Studio\\Installer\\vswhere.exe"
if (-not (Test-Path -LiteralPath $vswhere -PathType Leaf)) {{ throw "Install MSVC x86 Build Tools (vswhere.exe missing)." }}
$cl = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -find "VC\\Tools\\MSVC\\**\\bin\\Hostx64\\x86\\cl.exe" | Select-Object -First 1
if (-not $cl) {{ throw "MSVC x86 compiler not found." }}
$cl = (Get-Item -LiteralPath $cl).FullName
$vc = [IO.Path]::GetFullPath((Join-Path (Split-Path $cl -Parent) "..\\..\\.."))
$kits = "${{env:ProgramFiles(x86)}}\\Windows Kits\\10"
$sdk = Get-ChildItem -LiteralPath (Join-Path $kits "Include") -Directory | Where-Object {{ Test-Path (Join-Path $_.FullName "um\\Windows.h") }} | Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty Name
if (-not $sdk) {{ throw "Windows SDK not found." }}
$oldInclude, $oldLib = $env:INCLUDE, $env:LIB
$temp = Join-Path ([IO.Path]::GetTempPath()) ("srhd-native-" + [Guid]::NewGuid().ToString("N"))
try {{
    New-Item -ItemType Directory -Path $temp,$OutputDirectory -Force | Out-Null
    $env:INCLUDE = @((Join-Path $vc "include"),(Join-Path $kits "Include\\$sdk\\ucrt"),(Join-Path $kits "Include\\$sdk\\shared"),(Join-Path $kits "Include\\$sdk\\um")) -join ";"
    $env:LIB = @((Join-Path $vc "lib\\x86"),(Join-Path $kits "Lib\\$sdk\\ucrt\\x86"),(Join-Path $kits "Lib\\$sdk\\um\\x86")) -join ";"
    $dll = Join-Path $temp "{plugin_id}.XenoPlugin.dll"
    & $cl /nologo /MT /O2 /EHsc /std:c++17 /utf-8 /W4 /permissive- /LD (Join-Path $PSScriptRoot "{plugin_id}\\{plugin_id}.cpp") "/I$(Join-Path $PSScriptRoot "{plugin_id}")" ("/Fo" + $temp + "\\") "/Fe:$dll" /link /Brepro "/DEF:$(Join-Path $PSScriptRoot "{plugin_id}\\{plugin_id}.def")"
    if ($LASTEXITCODE -ne 0) {{ throw "MSVC failed with exit code $LASTEXITCODE." }}
    Copy-Item -LiteralPath $dll -Destination (Join-Path $OutputDirectory "{plugin_id}.XenoPlugin.dll") -Force
}} finally {{
    $env:INCLUDE, $env:LIB = $oldInclude, $oldLib
    if (Test-Path -LiteralPath $temp) {{ [IO.Directory]::Delete($temp, $true) }}
}}
'''
    relative_mod = root.relative_to(project_file.parent).as_posix()
    project_text = f'''schema = "srhd-modkit-project-v1"
name = "{selected_name}"
mod_root = "{relative_mod}"
prefix = "OtherMods/{root.name}"
default_variant = "release"
build_root = ".srhd-build"
cache_root = ".srhd-cache"

[variants.release]

[[external_builds]]
id = "{plugin_id.casefold()}-native"
kind = "xeno-native-plugin"
project = "{relative_mod}/SOURCE/Native/build.ps1"
mode = "prebuilt"
outputs = ["{relative_mod}/Native/{plugin_id}.XenoPlugin.dll"]
'''
    if settings:
        project_text = project_text.replace("[variants.release]", "[variants.release]\nembed_native_defaults = true")
    contents: dict[Path, tuple[str, str]] = {
        root / "ModuleInfo.txt": (
            # A plugin-only mod has no CFG or install.txt; without
            # NoNormalResources the game leaves it out of the mod list.
            f"Name={selected_name}\nAuthor={author}\nNoNormalResources=1\n"
            "Section=OtherMods\nPriority=0\nLanguages=Rus\n",
            # UTF-16 LE with BOM reads the same on every Windows code page.
            "utf-16",
        ),
        root / "Native" / f"{plugin_id}.XenoPlugin.ini": (ini, "utf-8"),
        root / "SOURCE" / "Native" / plugin_id / "xeno_plugin_api.h": ((_SDK / "xeno_plugin_api.h").read_text(encoding="utf-8"), "utf-8"),
        root / "SOURCE" / "Native" / plugin_id / f"{plugin_id}.cpp": (cpp, "utf-8"),
        root / "SOURCE" / "Native" / plugin_id / f"{plugin_id}.def": (definition, "ascii"),
        root / "SOURCE" / "Native" / "build.ps1": (build_script, "utf-8"),
        project_file: (project_text, "utf-8"),
    }
    if settings:
        header = "xeno_settings_v1.h"
        contents[source_dir / header] = ((_SDK / header).read_text(encoding="utf-8"), "utf-8")
    temporary_files: list[tuple[Path, Path]] = []
    try:
        for destination, (content, encoding) in contents.items():
            descriptor, temp_name = tempfile.mkstemp(
                prefix=f".{destination.name}.srhd-", dir=destination.parent
            )
            os.close(descriptor)
            temporary = Path(temp_name)
            temporary.write_text(content, encoding=encoding)
            temporary_files.append((temporary, destination))
        for temporary, destination in temporary_files:
            os.replace(temporary, destination)
    finally:
        for temporary, _destination in temporary_files:
            temporary.unlink(missing_ok=True)
    return {
        "schema": "srhd-modkit-native-loader-init-v1",
        "root": str(root),
        "plugin_id": plugin_id,
        "loader_minimum_version": "0.8.4" if settings else NATIVE_LOADER_VERSION,
        "settings": settings,
        "loader_tested_version": None if settings else NATIVE_LOADER_TESTED_VERSION,
        "settings_version": "0.8.4" if settings else None,
        "loader_source": NATIVE_LOADER_SOURCE_URL,
        "host_api": NATIVE_HOST_API,
        "files": [str(path) for path in generated],
        "next": [
            f"powershell -File {root / 'SOURCE' / 'Native' / 'build.ps1'}",
            f"python -B srhd.py native validate {root} --json",
            f"python -B srhd.py project build {project_file.parent} --json",
        ],
    }


__all__ = [
    "NATIVE_HOST_API",
    "NATIVE_LOADER_MINIMUM_VERSION",
    "NATIVE_LOADER_SCHEMA",
    "NATIVE_LOADER_SOURCE_URL",
    "NATIVE_LOADER_TESTED_VERSION",
    "NATIVE_LOADER_VERSION",
    "NativeLoaderIssue",
    "NativeLoaderReport",
    "NativePluginInfo",
    "PeDllInfo",
    "initialize_native_mod",
    "inspect_native_dll",
    "validate_native_mod",
]
