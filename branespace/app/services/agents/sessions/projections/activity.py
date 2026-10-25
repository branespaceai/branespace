from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import RLock, get_ident
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

AGENT_ACTIVITY_KINDS = frozenset(
    {
        "status",
        "output_text_delta",
        "output_text_snapshot",
        "reasoning_summary",
        "tool_started",
        "tool_progress",
        "tool_completed",
        "tool_failed",
        "context_compaction",
    }
)
AGENT_ACTIVITY_SOURCE_CLASSES = frozenset({"core", "agent", "model", "tool"})
MAX_AGENT_ACTIVITY_ITEMS_PER_TURN = 512
MAX_AGENT_ACTIVITY_ITEM_BYTES = 16 * 1024
MAX_AGENT_ACTIVITY_BYTES_PER_TURN = 1024 * 1024
MAX_AGENT_ACTIVITY_TRACKED_TURNS = 128


class AgentSessionActivityError(ValueError):
    """Raised when transient Agent activity violates the bounded contract."""


@dataclass(frozen=True, slots=True)
class AgentSessionActivityItem:
    session_id: str
    turn_id: str
    sequence: int
    timestamp: str
    kind: str
    source_class: str
    payload: Mapping[str, Any]


@dataclass(slots=True)
class _TurnActivity:
    session_id: str
    next_sequence: int
    total_bytes: int
    items: deque[tuple[AgentSessionActivityItem, int]]


class AgentSessionActivityHub:
    """Process-local bounded fan-out for non-canonical live Agent activity.

    Durable turn state remains authoritative. This hub intentionally survives
    browser disconnects but not process restarts, and losing its contents never
    changes or cancels the owning turn.
    """

    def __init__(self) -> None:
        self._lock = RLock()
        self._turns: dict[str, _TurnActivity] = {}
        self._turn_order: deque[str] = deque()

    def publish(
        self,
        *,
        session_id: str,
        turn_id: str,
        kind: str,
        source_class: str,
        payload: Mapping[str, Any],
    ) -> AgentSessionActivityItem:
        normalized_payload, encoded_size = _validated_activity(
            kind=kind,
            source_class=source_class,
            payload=payload,
        )
        with self._lock:
            activity = self._turns.get(turn_id)
            if activity is None:
                self._evict_old_turns_if_needed()
                activity = _TurnActivity(
                    session_id=session_id,
                    next_sequence=1,
                    total_bytes=0,
                    items=deque(),
                )
                self._turns[turn_id] = activity
                self._turn_order.append(turn_id)
            elif activity.session_id != session_id:
                raise AgentSessionActivityError("activity turn belongs to another session.")

            item = AgentSessionActivityItem(
                session_id=session_id,
                turn_id=turn_id,
                sequence=activity.next_sequence,
                timestamp=_activity_timestamp(),
                kind=kind,
                source_class=source_class,
                payload=normalized_payload,
            )
            activity.next_sequence += 1
            activity.items.append((item, encoded_size))
            activity.total_bytes += encoded_size
            while activity.items and (
                len(activity.items) > MAX_AGENT_ACTIVITY_ITEMS_PER_TURN
                or activity.total_bytes > MAX_AGENT_ACTIVITY_BYTES_PER_TURN
            ):
                _removed, removed_size = activity.items.popleft()
                activity.total_bytes -= removed_size
            return item

    def snapshot(
        self,
        *,
        session_id: str,
        after_by_turn: Mapping[str, int],
    ) -> tuple[AgentSessionActivityItem, ...]:
        cursors = dict(after_by_turn)
        if any(
            not isinstance(turn_id, str) or type(sequence) is not int or sequence < 0
            for turn_id, sequence in cursors.items()
        ):
            raise AgentSessionActivityError("activity cursor is invalid.")
        with self._lock:
            result: list[AgentSessionActivityItem] = []
            for turn_id in self._turn_order:
                activity = self._turns.get(turn_id)
                if activity is None or activity.session_id != session_id:
                    continue
                after = cursors.get(turn_id, 0)
                result.extend(item for item, _size in activity.items if item.sequence > after)
            return tuple(result)

    def sink_for(
        self,
        *,
        session_id: str,
        turn_id: str,
        default_source_class: str,
    ) -> Callable[[str, Mapping[str, Any]], None]:
        if default_source_class not in AGENT_ACTIVITY_SOURCE_CLASSES:
            raise AgentSessionActivityError("activity source class is unsupported.")

        def emit(kind: str, payload: Mapping[str, Any]) -> None:
            if kind == "output_text_snapshot":
                raise AgentSessionActivityError("answer snapshots are Core-owned.")
            self.publish(
                session_id=session_id,
                turn_id=turn_id,
                kind=kind,
                source_class=_source_class_for_kind(
                    kind=kind,
                    default_source_class=default_source_class,
                ),
                payload=payload,
            )

        return emit

    def answer_snapshot_publisher_for(self, *, session_id: str, turn_id: str):
        """Mint a private one-use publisher, never exposed to provider contexts."""
        return _AgentSessionAnswerSnapshotPublisher(self, session_id, turn_id)

    def _evict_old_turns_if_needed(self) -> None:
        while len(self._turns) >= MAX_AGENT_ACTIVITY_TRACKED_TURNS:
            oldest = self._turn_order.popleft()
            self._turns.pop(oldest, None)


class _AgentSessionAnswerSnapshotPublisher:
    __slots__ = ("_hub", "_session_id", "_turn_id", "_thread_id", "_active")

    def __init__(self, hub, session_id, turn_id):
        self._hub, self._session_id, self._turn_id = hub, session_id, turn_id
        self._thread_id, self._active = get_ident(), True

    def require_turn(self, *, session_id, turn_id):
        if (
            not self._active
            or get_ident() != self._thread_id
            or session_id != self._session_id
            or turn_id != self._turn_id
        ):
            raise AgentSessionActivityError("answer snapshot publisher is unavailable.")

    def publish(self, text_blocks):
        self.require_turn(session_id=self._session_id, turn_id=self._turn_id)
        self._active = False
        if type(text_blocks) not in (list, tuple):
            raise AgentSessionActivityError("answer snapshot payload is invalid.")
        self._hub.publish(
            session_id=self._session_id,
            turn_id=self._turn_id,
            kind="output_text_snapshot",
            source_class="core",
            payload={"text_blocks": list(text_blocks)},
        )

    def close(self):
        self._active = False

    def __reduce_ex__(self, _protocol):
        raise TypeError("answer snapshot publishers are process-local.")


def _validated_activity(
    *,
    kind: str,
    source_class: str,
    payload: Mapping[str, Any],
) -> tuple[Mapping[str, Any], int]:
    if type(kind) is not str or kind not in AGENT_ACTIVITY_KINDS:
        raise AgentSessionActivityError("activity kind is unsupported.")
    if type(source_class) is not str or source_class not in AGENT_ACTIVITY_SOURCE_CLASSES:
        raise AgentSessionActivityError("activity source class is unsupported.")
    expected_source_class = _fixed_source_class_for_kind(kind)
    if expected_source_class is not None and source_class != expected_source_class:
        raise AgentSessionActivityError("activity source class does not match its kind.")
    if not isinstance(payload, Mapping):
        raise AgentSessionActivityError("activity payload must be an object.")
    try:
        compatible = to_json_compatible(payload)
    except JsonValueValidationError as exc:
        raise AgentSessionActivityError("activity payload must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise AgentSessionActivityError("activity payload must be an object.")
    _validate_kind_payload(kind=kind, payload=compatible)
    try:
        encoded = json.dumps(
            compatible,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, UnicodeEncodeError, ValueError) as exc:
        raise AgentSessionActivityError("activity payload is invalid.") from exc
    if len(encoded) > MAX_AGENT_ACTIVITY_ITEM_BYTES:
        raise AgentSessionActivityError("activity payload exceeds the item limit.")
    return freeze_json_like(compatible), len(encoded)


def _validate_kind_payload(*, kind: str, payload: dict[str, Any]) -> None:
    if kind == "context_compaction":
        from branespace.kernel.domain.model_context.compaction import CompactionProgress

        try:
            CompactionProgress(**payload)
        except TypeError, ValueError:
            raise AgentSessionActivityError("context compaction progress is invalid") from None
        return
    if kind == "output_text_snapshot":
        blocks = payload.get("text_blocks")
        if (
            set(payload) != {"text_blocks"}
            or type(blocks) is not list
            or not blocks
            or any(type(block) is not str for block in blocks)
            or not any(blocks)
        ):
            raise AgentSessionActivityError("answer snapshot payload is invalid.")
        return
    if kind == "status":
        _require_exact_activity_strings(payload, ("message",))
        return
    if kind == "output_text_delta":
        _require_exact_activity_strings(
            payload,
            ("text",),
            allow_whitespace_only=True,
        )
        return
    if kind == "reasoning_summary":
        _require_exact_activity_strings(payload, ("summary",))
        return
    _require_exact_activity_strings(payload, ("tool_name", "summary"))


def _require_exact_activity_strings(
    payload: dict[str, Any],
    fields: tuple[str, ...],
    *,
    allow_whitespace_only: bool = False,
) -> None:
    if set(payload) != set(fields):
        raise AgentSessionActivityError("activity payload fields are invalid.")
    for field in fields:
        value = payload[field]
        if type(value) is not str or not value or (not allow_whitespace_only and not value.strip()):
            raise AgentSessionActivityError("activity payload text is invalid.")


def _fixed_source_class_for_kind(kind: str) -> str | None:
    if kind in {"output_text_snapshot", "context_compaction"}:
        return "core"
    if kind == "output_text_delta":
        return "model"
    if kind == "reasoning_summary":
        return "agent"
    if kind.startswith("tool_"):
        return "tool"
    return None


def _source_class_for_kind(*, kind: str, default_source_class: str) -> str:
    return _fixed_source_class_for_kind(kind) or default_source_class


def _activity_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
