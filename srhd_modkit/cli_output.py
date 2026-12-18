from __future__ import annotations

import json
from typing import Any


def human_size(value: int) -> str:
    units = ("Б", "КБ", "МБ", "ГБ", "ТБ")
    number = float(value)
    for unit in units:
        if abs(number) < 1024 or unit == units[-1]:
            return f"{number:.2f} {unit}" if unit != "Б" else f"{int(number)} {unit}"
        number /= 1024
    return f"{value} Б"


def parse_size(value: str) -> int:
    raw = value.strip().casefold().replace("ib", "b")
    multipliers = {"k": 1024, "kb": 1024, "m": 1024**2, "mb": 1024**2, "g": 1024**3, "gb": 1024**3}
    for suffix in sorted(multipliers, key=len, reverse=True):
        if raw.endswith(suffix):
            return int(float(raw[: -len(suffix)].strip()) * multipliers[suffix])
    return int(raw)


def print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))
