"""Optional publisher prose, read as inert data outside executable release identity."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys


def read_plugin_catalog_metadata(manifest_path: str | Path, plugin_id: str) -> dict[str, str]:
    """Missing or invalid documentation cannot block lifecycle inspection.

    The caller supplies an already discovered manifest. A source may keep its
    prose in its existing registry directory instead. Never follow a sidecar
    symlink or block on a pipe/device, and never include arbitrary files.
    """
    if any(
        type(getattr(os, name, None)) is not int or getattr(os, name) == 0
        for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK")
    ):
        return {}
    try:
        parent = os.open(Path(manifest_path).parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            try:
                descriptor = os.open("catalog.json", flags, dir_fd=parent)
            except FileNotFoundError:
                registry = os.open(
                    "registry", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
                )
                try:
                    descriptor = os.open("catalog.json", flags, dir_fd=registry)
                finally:
                    os.close(registry)
        finally:
            os.close(parent)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
                return {}
            raw = source.read(8193)
        if len(raw) > 8192:
            return {}
        value = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
        if not isinstance(value, dict) or set(value) != {
            "schema_version",
            "plugin_id",
            "summary",
            "description",
        }:
            return {}
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            return {}
        if value["plugin_id"] != plugin_id:
            return {}
        for field, bound in (("summary", 512), ("description", 4096)):
            text = value[field]
            if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > bound:
                return {}
            if any(ord(char) < 32 and char not in "\n\t" for char in text):
                return {}
        return {field: value[field].strip() for field in ("summary", "description")}
    except OSError, ValueError, UnicodeError, RecursionError, NotImplementedError:
        return {}
