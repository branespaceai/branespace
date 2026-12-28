from __future__ import annotations

import json
from collections.abc import Mapping

from branespace.kernel.domain.substrate.json_values import to_json_compatible


def print_json_map(label: str, values: object) -> None:
    if not isinstance(values, Mapping) or not values:
        print(f"{label}: none")
        return

    print(f"{label}:")
    for key in sorted(values, key=lambda item: str(item)):
        print(f"  {format_cli_value(str(key))}: {format_cli_value(values[key])}")


def format_cli_value(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(to_json_compatible(value), sort_keys=True, separators=(",", ":"))


def yes_no(value: bool) -> str:
    return "yes" if value else "no"


def yes_no_unknown(value: bool | None) -> str:
    return "unknown" if value is None else yes_no(value)


def record_word(count: int) -> str:
    return "record" if count == 1 else "records"


def sanitized_output_value(value: object | None) -> str:
    if value is None:
        return "none"
    rendered = str(value)
    if not rendered or rendered != rendered.strip() or not rendered.isprintable():
        return "invalid"
    return rendered


def print_sanitized_fields(result: object, *fields: str) -> None:
    """Print only the explicitly named result fields in their display order."""
    for name in fields:
        print(f"{name}: {sanitized_output_value(getattr(result, name))}")
