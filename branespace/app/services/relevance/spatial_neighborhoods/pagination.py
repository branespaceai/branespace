from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import math
import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

_CURSOR_PROTOCOL = "sp2"
_CURSOR_ID_BYTES = 32
_MAX_CURSOR_BYTES = 160
_MAX_BOUND_TEXT_BYTES = 2_048
_MAX_SEMANTIC_PAGE_RESULTS = 256
_LANE_CONTRACTS = {
    "relevance_message": "relevance.query.v1",
    "message": "spatial.semantic_neighborhood.rank.v2",
    "record": "spatial.semantic_record_neighborhood.rank.v2",
}
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
DEFAULT_SEMANTIC_PAGE_SNAPSHOT_CAPACITY = 128
DEFAULT_SEMANTIC_PAGE_SNAPSHOT_TTL_SECONDS = 300.0


class SpatialSemanticPageCursorError(RuntimeError):
    """Base error for one process-local semantic page cursor."""


class SpatialSemanticPageCursorInvalid(SpatialSemanticPageCursorError):
    pass


class SpatialSemanticPageCursorExpired(SpatialSemanticPageCursorError):
    pass


class SpatialSemanticPageCursorStale(SpatialSemanticPageCursorError):
    pass


@dataclass(frozen=True, slots=True)
class SpatialSemanticProviderCoordinate:
    """Exact non-secret provider route facts pinned by one page snapshot."""

    provider_id: str
    provider_plugin_id: str
    plugin_manifest_digest: str
    runtime_artifact_revision: str
    contract_id: str
    contract_digest: str


@dataclass(frozen=True, slots=True)
class SpatialSemanticPageSnapshot:
    """Bounded validated results retained for one immutable semantic query.

    ``results`` contains only already validated public projection values. Raw
    focus text, candidate text, provider-private state and authority material
    are deliberately outside this process-local cursor custody.
    """

    lane: str
    app_home: Path
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int
    candidate_watermark: str
    provider_coordinate: SpatialSemanticProviderCoordinate
    page_size: int
    candidate_snapshot_truncated: bool
    results: tuple[Mapping[str, object], ...]


@dataclass(frozen=True, slots=True)
class SpatialSemanticPageCursor:
    snapshot_id: str
    snapshot: SpatialSemanticPageSnapshot
    offset: int

    @property
    def page(self) -> tuple[Mapping[str, object], ...]:
        return self.snapshot.results[self.offset : self.offset + self.snapshot.page_size]


@dataclass(frozen=True, slots=True)
class _RetainedSnapshot:
    snapshot: SpatialSemanticPageSnapshot
    expires_at: float
    caller_binding: bytes = field(repr=False)


class SpatialSemanticPageCursorStore:
    """Seal bounded, restart-ephemeral semantic result pages.

    A cursor contains only a random snapshot handle, an offset and a MAC. The
    retained entry is bounded by both capacity and TTL. Repeating a valid
    cursor is idempotent; entries are never consumed by reads.
    """

    __slots__ = ("_capacity", "_clock", "_entries", "_key", "_lock", "_ttl_seconds")

    def __init__(
        self,
        *,
        capacity: int = DEFAULT_SEMANTIC_PAGE_SNAPSHOT_CAPACITY,
        ttl_seconds: float = DEFAULT_SEMANTIC_PAGE_SNAPSHOT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        key: bytes | None = None,
    ) -> None:
        if type(capacity) is not int or capacity < 1:
            raise ValueError("semantic page snapshot capacity must be positive.")
        if (
            type(ttl_seconds) not in {int, float}
            or not math.isfinite(ttl_seconds)
            or ttl_seconds <= 0
        ):
            raise ValueError("semantic page snapshot TTL must be positive.")
        resolved_key = secrets.token_bytes(32) if key is None else key
        if type(resolved_key) is not bytes or len(resolved_key) < 32:
            raise ValueError("semantic page cursor key is invalid.")
        if not callable(clock):
            raise ValueError("semantic page cursor clock is invalid.")
        self._capacity = capacity
        self._ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._key = bytes(resolved_key)
        self._entries: OrderedDict[str, _RetainedSnapshot] = OrderedDict()
        self._lock = Lock()

    def retain(
        self,
        snapshot: SpatialSemanticPageSnapshot,
        *,
        caller_coordinate: str,
    ) -> str | None:
        snapshot = _frozen_validated_snapshot(snapshot)
        caller_binding = self._caller_binding(caller_coordinate)
        offset = snapshot.page_size
        if offset >= len(snapshot.results):
            return None
        now = self._now()
        with self._lock:
            self._expire_locked(now)
            for _attempt in range(8):
                snapshot_id = _token_id()
                if snapshot_id not in self._entries:
                    break
            else:
                raise SpatialSemanticPageCursorError("semantic page cursor could not be retained.")
            self._entries[snapshot_id] = _RetainedSnapshot(
                snapshot=snapshot,
                expires_at=now + self._ttl_seconds,
                caller_binding=caller_binding,
            )
            self._entries.move_to_end(snapshot_id)
            while len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
        return self._seal(snapshot_id=snapshot_id, offset=offset)

    def next_cursor(self, cursor: SpatialSemanticPageCursor) -> str | None:
        if type(cursor) is not SpatialSemanticPageCursor:
            raise SpatialSemanticPageCursorInvalid("semantic page cursor is invalid.")
        now = self._now()
        with self._lock:
            self._expire_locked(now)
            retained = self._entries.get(cursor.snapshot_id)
            if retained is None or retained.snapshot is not cursor.snapshot:
                raise SpatialSemanticPageCursorExpired("semantic page cursor has expired.")
            if (
                cursor.offset < cursor.snapshot.page_size
                or cursor.offset >= len(cursor.snapshot.results)
                or cursor.offset % cursor.snapshot.page_size != 0
            ):
                raise SpatialSemanticPageCursorInvalid("semantic page cursor offset is invalid.")
            offset = cursor.offset + cursor.snapshot.page_size
            if offset >= len(cursor.snapshot.results):
                return None
            self._entries.move_to_end(cursor.snapshot_id)
        return self._seal(snapshot_id=cursor.snapshot_id, offset=offset)

    def resolve(
        self,
        token: str,
        *,
        caller_coordinate: str,
        lane: str,
        app_home: Path,
        focus_session_id: str,
        focus_turn_id: str | None,
        conversation_watermark: int,
        candidate_watermark: str,
        provider_coordinate: SpatialSemanticProviderCoordinate,
    ) -> SpatialSemanticPageCursor:
        try:
            caller_binding = self._caller_binding(caller_coordinate)
            _validate_lookup(
                lane=lane,
                app_home=app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                candidate_watermark=candidate_watermark,
                provider_coordinate=provider_coordinate,
            )
        except ValueError:
            raise SpatialSemanticPageCursorInvalid(
                "semantic page cursor request is invalid."
            ) from None
        snapshot_id, offset = self._unseal(token)
        now = self._now()
        with self._lock:
            self._expire_locked(now)
            retained = self._entries.get(snapshot_id)
            if retained is None:
                raise SpatialSemanticPageCursorExpired("semantic page cursor has expired.")
            snapshot = retained.snapshot
            if not hmac.compare_digest(retained.caller_binding, caller_binding):
                raise SpatialSemanticPageCursorInvalid(
                    "semantic page cursor does not match the requested caller."
                )
            if (
                snapshot.lane != lane
                or snapshot.app_home != app_home
                or snapshot.focus_session_id != focus_session_id
                or snapshot.focus_turn_id != focus_turn_id
            ):
                raise SpatialSemanticPageCursorInvalid(
                    "semantic page cursor does not match the requested focus."
                )
            if (
                snapshot.conversation_watermark != conversation_watermark
                or snapshot.candidate_watermark != candidate_watermark
                or snapshot.provider_coordinate != provider_coordinate
            ):
                self._entries.pop(snapshot_id, None)
                raise SpatialSemanticPageCursorStale("semantic page cursor is stale.")
            if (
                offset < snapshot.page_size
                or offset >= len(snapshot.results)
                or offset % snapshot.page_size != 0
            ):
                raise SpatialSemanticPageCursorInvalid("semantic page cursor offset is invalid.")
            self._entries.move_to_end(snapshot_id)
        return SpatialSemanticPageCursor(
            snapshot_id=snapshot_id,
            snapshot=snapshot,
            offset=offset,
        )

    def close(self, cursor: SpatialSemanticPageCursor) -> None:
        if type(cursor) is not SpatialSemanticPageCursor:
            return
        with self._lock:
            retained = self._entries.get(cursor.snapshot_id)
            if retained is not None and retained.snapshot is cursor.snapshot:
                self._entries.pop(cursor.snapshot_id, None)

    def _seal(self, *, snapshot_id: str, offset: int) -> str:
        offset_text = format(offset, "x")
        body = f"{_CURSOR_PROTOCOL}.{snapshot_id}.{offset_text}"
        mac = hmac.digest(self._key, body.encode("ascii"), hashlib.sha256).hex()
        return f"{body}.{mac}"

    def _unseal(self, token: object) -> tuple[str, int]:
        if type(token) is not str or not token:
            raise SpatialSemanticPageCursorInvalid("semantic page cursor is invalid.")
        try:
            token_bytes = token.encode("ascii")
            if len(token_bytes) > _MAX_CURSOR_BYTES:
                raise ValueError
            protocol, snapshot_id, offset_text, supplied_mac = token.split(".")
            offset = int(offset_text, 16)
            decoded_id = base64.b64decode(
                snapshot_id + "=" * (-len(snapshot_id) % 4),
                altchars=b"-_",
                validate=True,
            )
            canonical_id = base64.urlsafe_b64encode(decoded_id).rstrip(b"=").decode("ascii")
            body = f"{protocol}.{snapshot_id}.{offset_text}"
            expected_mac = hmac.digest(
                self._key,
                body.encode("ascii"),
                hashlib.sha256,
            ).hex()
        except binascii.Error, UnicodeEncodeError, ValueError:
            raise SpatialSemanticPageCursorInvalid("semantic page cursor is invalid.") from None
        if (
            protocol != _CURSOR_PROTOCOL
            or len(decoded_id) != _CURSOR_ID_BYTES
            or snapshot_id != canonical_id
            or not offset_text
            or offset_text != format(offset, "x")
            or len(supplied_mac) != 64
            or not hmac.compare_digest(supplied_mac, expected_mac)
        ):
            raise SpatialSemanticPageCursorInvalid("semantic page cursor is invalid.")
        return snapshot_id, offset

    def _caller_binding(self, caller_coordinate: str) -> bytes:
        _validate_bound_text("caller_coordinate", caller_coordinate)
        return hmac.digest(
            self._key,
            b"semantic-page-caller\x00" + caller_coordinate.encode("utf-8"),
            hashlib.sha256,
        )

    def _now(self) -> float:
        try:
            now = self._clock()
        except Exception as exc:
            raise SpatialSemanticPageCursorError(
                "semantic page cursor clock is unavailable."
            ) from exc
        if type(now) not in {int, float} or not math.isfinite(now):
            raise SpatialSemanticPageCursorError("semantic page cursor clock is unavailable.")
        return float(now)

    def _expire_locked(self, now: float) -> None:
        expired = tuple(
            snapshot_id
            for snapshot_id, retained in self._entries.items()
            if retained.expires_at <= now
        )
        for snapshot_id in expired:
            self._entries.pop(snapshot_id, None)


def _frozen_validated_snapshot(
    snapshot: SpatialSemanticPageSnapshot,
) -> SpatialSemanticPageSnapshot:
    _validate_snapshot(snapshot)
    try:
        results = tuple(freeze_json_like(to_json_compatible(result)) for result in snapshot.results)
    except JsonValueValidationError as exc:
        raise ValueError("semantic page snapshot is invalid.") from exc
    return SpatialSemanticPageSnapshot(
        lane=snapshot.lane,
        app_home=snapshot.app_home,
        focus_session_id=snapshot.focus_session_id,
        focus_turn_id=snapshot.focus_turn_id,
        conversation_watermark=snapshot.conversation_watermark,
        candidate_watermark=snapshot.candidate_watermark,
        provider_coordinate=snapshot.provider_coordinate,
        page_size=snapshot.page_size,
        candidate_snapshot_truncated=snapshot.candidate_snapshot_truncated,
        results=results,
    )


def _validate_snapshot(snapshot: SpatialSemanticPageSnapshot) -> None:
    if (
        type(snapshot) is not SpatialSemanticPageSnapshot
        or snapshot.lane not in _LANE_CONTRACTS
        or not isinstance(snapshot.app_home, Path)
        or not snapshot.app_home.is_absolute()
        or not _is_bound_text(snapshot.focus_session_id)
        or (snapshot.focus_turn_id is not None and not _is_bound_text(snapshot.focus_turn_id))
        or type(snapshot.conversation_watermark) is not int
        or snapshot.conversation_watermark < 0
        or not _is_bound_text(snapshot.candidate_watermark)
        or not _is_provider_coordinate(snapshot.provider_coordinate)
        or snapshot.provider_coordinate.contract_id != _LANE_CONTRACTS[snapshot.lane]
        or type(snapshot.page_size) is not int
        or not 1 <= snapshot.page_size <= 24
        or type(snapshot.candidate_snapshot_truncated) is not bool
        or type(snapshot.results) is not tuple
        or not snapshot.results
        or len(snapshot.results) > _MAX_SEMANTIC_PAGE_RESULTS
        or not all(isinstance(result, Mapping) for result in snapshot.results)
    ):
        raise ValueError("semantic page snapshot is invalid.")


def _validate_lookup(
    *,
    lane: str,
    app_home: Path,
    focus_session_id: str,
    focus_turn_id: str | None,
    conversation_watermark: int,
    candidate_watermark: str,
    provider_coordinate: SpatialSemanticProviderCoordinate,
) -> None:
    probe = SpatialSemanticPageSnapshot(
        lane=lane,
        app_home=app_home,
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        conversation_watermark=conversation_watermark,
        candidate_watermark=candidate_watermark,
        provider_coordinate=provider_coordinate,
        page_size=1,
        candidate_snapshot_truncated=False,
        results=({},),
    )
    _validate_snapshot(probe)


def _is_provider_coordinate(value: object) -> bool:
    return (
        type(value) is SpatialSemanticProviderCoordinate
        and _is_bound_text(value.provider_id)
        and _is_bound_text(value.provider_plugin_id)
        and _is_sha256(value.plugin_manifest_digest)
        and _is_sha256(value.runtime_artifact_revision)
        and _is_bound_text(value.contract_id)
        and _is_sha256(value.contract_digest)
    )


def _is_sha256(value: object) -> bool:
    return type(value) is str and _SHA256_PATTERN.fullmatch(value) is not None


def _is_bound_text(value: object) -> bool:
    return (
        type(value) is str and bool(value) and len(value.encode("utf-8")) <= _MAX_BOUND_TEXT_BYTES
    )


def _validate_bound_text(field_name: str, value: object) -> None:
    if not _is_bound_text(value):
        raise ValueError(f"{field_name} is invalid.")


def _token_id() -> str:
    return (
        base64.urlsafe_b64encode(secrets.token_bytes(_CURSOR_ID_BYTES)).rstrip(b"=").decode("ascii")
    )


__all__ = (
    "SpatialSemanticPageCursor",
    "SpatialSemanticPageCursorError",
    "SpatialSemanticPageCursorExpired",
    "SpatialSemanticPageCursorInvalid",
    "SpatialSemanticPageCursorStale",
    "SpatialSemanticPageCursorStore",
    "SpatialSemanticPageSnapshot",
    "SpatialSemanticProviderCoordinate",
)
