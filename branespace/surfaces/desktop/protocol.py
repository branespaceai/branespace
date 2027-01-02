"""Closed presentation protocol and environment helpers for native desktop controls."""

from __future__ import annotations

import json
import os
import re
import stat
import time
from collections.abc import Callable, Mapping
from pathlib import Path

STATES = frozenset(
    {
        "setup_required",
        "foreground",
        "prepared",
        "running",
        "starting",
        "stopped",
        "needs_attention",
        "app_update_required",
        "update_review_required",
        "opened",
        "pairing_opened",
        "paired",
        "pairing_pending",
        "verified",
        "package_update_repair_ready",
        "updated",
    }
)
SESSION_ENV = frozenset(
    {
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XAUTHORITY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_CURRENT_DESKTOP",
        "XDG_SESSION_TYPE",
        "DESKTOP_SESSION",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "LANG",
        "LANGUAGE",
        "LC_ALL",
        "LC_CTYPE",
    }
)
ACTIONS = frozenset(
    {
        "status",
        "check-updates",
        "open",
        "enable",
        "disable",
        "resume",
        "stop",
        "pair",
        "pairing-status",
        "storage-review",
        "update-review",
        "origin-rebind",
        "package-repair-plan",
        "package-repair",
    }
)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Ambiguous desktop document")
        result[key] = value
    return result


def clean_desktop_reply(
    raw: bytes,
    *,
    messages: Mapping[str, str],
    clean_update_reply: Callable[[dict], dict],
) -> dict:
    """Only the closed native UI protocol crosses into presentation."""
    failure = {"state": "needs_attention", "reason": "operation_unverified"}
    if len(raw) > 8192:
        return failure
    try:
        value = json.loads(raw, object_pairs_hook=unique_object)
    except ValueError, RecursionError:
        return failure
    if type(value) is dict and value.get("state") == "update_check":
        return clean_update_reply(value)
    if (
        not isinstance(value, dict)
        or type(value.get("state")) is not str
        or value["state"] not in STATES
    ):
        return failure
    result = {"state": value["state"], "reason": "operation_failed"}
    reason = value.get("reason", "")
    if reason == "" or (isinstance(reason, str) and reason in messages):
        result["reason"] = reason
    for field in ("start_at_login", "background_registered"):
        if type(value.get(field)) is bool:
            result[field] = value[field]
    digest = value.get("expected_update")
    if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
        result["expected_update"] = digest
    return result


def read_response(process, deadline: float) -> bytes:
    """A bounded nonblocking pipe works on Windows and POSIX (Python 3.14)."""
    raw = bytearray()
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        try:
            block = os.read(descriptor, 8193 - len(raw))
        except BlockingIOError:
            time.sleep(min(0.02, remaining))
            continue
        if not block:
            return bytes(raw)
        raw.extend(block)
        if len(raw) > 8192:
            raise ValueError("Oversized native response")


def linux_browser_data_dirs(configured: str) -> str:
    """Preserve the login's system desktop registries for the default browser handoff."""
    selected = []
    for value in configured.split(":"):
        root = Path(value)
        if root.anchor != "/" or root == root.parent or ".." in root.parts:
            continue
        registry = root / "applications"
        try:
            for path in (*reversed(registry.parents), registry):
                info = path.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                    break
            else:
                selected.append(str(root))
        except OSError:
            continue
    return ":".join(dict.fromkeys(selected))
