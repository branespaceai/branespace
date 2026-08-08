"""Bounded canonical primitives for the evidence transaction marker."""

from __future__ import annotations

import hashlib
import json
import os


def canonical_marker_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate marker key")
        value[key] = item
    return value


def status_snapshot(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
    )


def sha256(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


def stage_name(transaction_id: str, gate_id: str) -> str:
    return f".four-role-evidence-{transaction_id}-{gate_id}.stage"


def next_marker_name(transaction_id: str) -> str:
    return f".four-role-acceptance-transaction.next-{transaction_id}"


def write_all(descriptor: int, contents: bytes) -> None:
    view = memoryview(contents)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:
            raise OSError("short evidence transaction marker write")
        view = view[written:]
