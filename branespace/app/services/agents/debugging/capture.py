"""Explicit, bounded process-local copies of prepared portable model requests.

This diagnostic owner has no execution authority and retains no live custody.
Expiry is checked on every operation; reads never renew either lifetime.
"""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock

from .values import SnapshotTooLarge, bounded_json_value, request_and_layout

TTL_SECONDS = 15 * 60
MAX_SNAPSHOT_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_SNAPSHOTS = 64
_METADATA_FIELDS = frozenset(
    (
        "preset_id",
        "preset_revision",
        "session_id",
        "turn_id",
        "job_id",
        "run_id",
        "move_id",
        "callback_ordinal",
        "execution_profile",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "binding_digest",
        "request_schema_id",
        "model_contract_id",
        "model_contract_digest",
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedCopy:
    store: AgentModelInputCaptureStore
    pair: tuple[str, str]
    lease: tuple[float, str]
    move_id: str
    deadline: float
    raw: bytes


def publish_model_input(copy):
    """Only insert an inert host copy. No observer runs after admission."""
    if type(copy) is not _PreparedCopy:
        return
    try:
        store = copy.store
        with store._lock:
            if (
                store._enabled.get(copy.pair) is copy.lease
                and copy.move_id not in store._entries
                and store._clock() < copy.lease[0]
            ):
                store._insert(copy)
    except Exception:
        pass  # Diagnostics must not change provider dispatch.


class AgentModelInputCaptureStore:
    """One server-owned buffer, disabled by default for every exact Profile revision."""

    def __init__(self, *, _clock=time.monotonic, _wall_clock=time.time):
        self._clock, self._wall_clock = _clock, _wall_clock
        self._lock = Lock()
        self._enabled = {}
        self._entries = OrderedDict()
        self._total_bytes = 0
        self._closed = False

    def enable(self, preset_id, preset_revision):
        pair = _pair(preset_id, preset_revision)
        with self._lock:
            self._expire()
            if self._closed:
                raise RuntimeError("capture store is closed")
            self._enabled[pair] = (
                self._clock() + TTL_SECONDS,
                _timestamp(self._wall_clock() + TTL_SECONDS),
            )
            return self._describe(pair)

    def disable(self, preset_id, preset_revision):
        pair = _pair(preset_id, preset_revision)
        with self._lock:
            self._expire()
            self._enabled.pop(pair, None)
            self._clear(preset_id, preset_revision)
            return self._describe(pair)

    def clear(self, preset_id, preset_revision=None):
        _pair(preset_id, "unspecified" if preset_revision is None else preset_revision)
        with self._lock:
            self._expire()
            self._clear(preset_id, preset_revision)

    def close(self):
        with self._lock:
            self._closed = True
            self._enabled.clear()
            self._entries.clear()
            self._total_bytes = 0

    def prune(self):
        """Reclaim expired entries from the server's single lifecycle cleanup timer."""
        with self._lock:
            self._expire()

    def describe(self, preset_id, preset_revision):
        pair = _pair(preset_id, preset_revision)
        with self._lock:
            self._expire()
            return self._describe(pair)

    def snapshots(self, preset_id, preset_revision=None):
        _pair(preset_id, "unspecified" if preset_revision is None else preset_revision)
        with self._lock:
            self._expire()
            return [
                _summary(json.loads(raw))
                for pair, _, raw in reversed(self._entries.values())
                if pair[0] == preset_id and (preset_revision is None or pair[1] == preset_revision)
            ]

    def snapshot(self, move_id):
        with self._lock:
            self._expire()
            entry = self._entries.get(move_id)
            return None if entry is None else json.loads(entry[2])

    def record(self, *, metadata, request, layout, defer=False):
        """Linearize copy with Clear/Disable; never enqueue or retain the arguments."""
        try:
            pair = _pair(metadata["preset_id"], metadata["preset_revision"])
            with self._lock:
                self._expire()
                if (
                    self._closed
                    or pair not in self._enabled
                    or metadata["move_id"] in self._entries
                ):
                    return
                now, wall_now = self._clock(), self._wall_clock()
                base = {key: metadata[key] for key in _METADATA_FIELDS if key in metadata}
                base.update(
                    schema_version=1,
                    stage="prepared_not_sent",
                    captured_at=_timestamp(wall_now),
                    expires_at=_timestamp(wall_now + TTL_SECONDS),
                )
                # Only bounded scalar coordinates are permitted in omission metadata.
                if any(
                    value is not None and type(value) not in (str, int) for value in base.values()
                ):
                    return
                bounded_json_value(base, [16 * 1024])
                try:
                    payload = {
                        **base,
                        "payload_state": "captured",
                        "omission_reason": None,
                        **request_and_layout(request, layout),
                    }
                    raw = _encode(payload)
                except SnapshotTooLarge:
                    raw = _encode(
                        {
                            **base,
                            "payload_state": "omitted",
                            "omission_reason": "snapshot_byte_limit",
                        }
                    )
                copy = _PreparedCopy(
                    self, pair, self._enabled[pair], metadata["move_id"], now + TTL_SECONDS, raw
                )
                if defer:
                    return copy
                self._insert(copy)
        except Exception:
            # Fixed best-effort behavior: no payload logging and no execution consequence.
            return

    def _insert(self, copy):
        while self._entries and (
            len(self._entries) >= MAX_SNAPSHOTS
            or self._total_bytes + len(copy.raw) > MAX_TOTAL_BYTES
        ):
            self._remove(next(iter(self._entries)))
        self._entries[copy.move_id] = (copy.pair, copy.deadline, copy.raw)
        self._total_bytes += len(copy.raw)

    def _describe(self, pair):
        lease = self._enabled.get(pair)
        return {
            "enabled": lease is not None,
            "enabled_until": None if lease is None else lease[1],
            "ttl_seconds": TTL_SECONDS,
            "max_snapshot_bytes": MAX_SNAPSHOT_BYTES,
            "max_total_bytes": MAX_TOTAL_BYTES,
            "max_snapshots": MAX_SNAPSHOTS,
            "captured_requests": sum(entry[0] == pair for entry in self._entries.values()),
        }

    def _expire(self):
        now = self._clock()
        for pair, (deadline, _) in tuple(self._enabled.items()):
            if deadline <= now:
                del self._enabled[pair]
        for move_id, (_, deadline, _) in tuple(self._entries.items()):
            if deadline <= now:
                self._remove(move_id)

    def _clear(self, preset_id, preset_revision):
        # Invalidate in-flight copies without extending an enabled lease.
        for pair, (deadline, expires) in self._enabled.items():
            if pair[0] == preset_id and (preset_revision is None or pair[1] == preset_revision):
                self._enabled[pair] = (deadline, expires)
        for move_id, (pair, _, _) in tuple(self._entries.items()):
            if pair[0] == preset_id and (preset_revision is None or pair[1] == preset_revision):
                self._remove(move_id)

    def _remove(self, move_id):
        self._total_bytes -= len(self._entries.pop(move_id)[2])


def _pair(preset_id, preset_revision):
    if (
        type(preset_id) is not str
        or not preset_id
        or len(preset_id) > 256
        or type(preset_revision) is not str
        or not preset_revision
        or len(preset_revision) > 256
    ):
        raise ValueError("invalid Profile capture coordinates")
    return preset_id, preset_revision


def _timestamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat().replace("+00:00", "Z")


def _encode(payload):
    raw = json.dumps(
        bounded_json_value(payload, [MAX_SNAPSHOT_BYTES]),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise SnapshotTooLarge
    return raw


def _summary(payload):
    return {key: value for key, value in payload.items() if key not in {"request", "layout"}}
