from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import suppress
from dataclasses import (
    dataclass,
    field,
)
from pathlib import Path
from uuid import UUID

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    revalidate_prepared_memory_observe_plan,
    revalidate_prepared_memory_recall_plan,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)

__all__: tuple[str, ...] = ()

_RECALL_FANOUT_REASONS = {
    "succeeded": "Memory recall fan-out succeeded.",
    "failed": "Memory recall fan-out failed.",
    "authority_denied": "Memory recall fan-out authority denied.",
    "unavailable": "Memory recall fan-out unavailable.",
    "outcome_unknown": "Memory recall fan-out outcome is unknown.",
}
_OBSERVE_FANOUT_REASONS = {
    "completed": "Memory observe fan-out completed.",
    "authority_denied": "Memory observe fan-out authority denied.",
    "unavailable": "Memory observe fan-out unavailable.",
    "outcome_unknown": "Memory observe fan-out outcome is unknown.",
}
_RECALL_LANE_STATES = frozenset(
    {"contributed", "valid_empty", "optional_failed", "failed", "unattempted"}
)
_OBSERVE_LANE_STATES = frozenset(
    {"observed", "persistence_denied", "failed", "outcome_unknown", "unattempted"}
)
_RECALL_INVOCATION_STATES = frozenset(
    {
        "succeeded",
        "authority_denied",
        "unavailable",
        "request_invalid",
        "provider_failed",
        "response_invalid",
        "reveal_denied",
        "outcome_unknown",
    }
)
_OBSERVE_INVOCATION_STATES = frozenset(
    {
        "succeeded",
        "persistence_denied",
        "authority_denied",
        "unavailable",
        "request_invalid",
        "provider_failed",
        "response_invalid",
        "outcome_unknown",
    }
)
_COMMAND_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
_OUTER_AUTHORITY_DENIED = "authority_denied"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallAttributedItem:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    lane_operation_id: str
    item_ordinal: int
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        if (
            not _valid_identity(self.provider_id)
            or not _valid_identity(self.provider_plugin_id)
            or type(self.participant_ordinal) is not int
            or self.participant_ordinal < 0
            or not _is_canonical_uuid(self.lane_operation_id)
            or type(self.item_ordinal) is not int
            or self.item_ordinal < 0
            or type(self.text) is not str
            or not self.text
        ):
            raise ValueError("Memory recall attributed item unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallFanoutLaneResult:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    lane_state: str
    invocation_state: str | None
    lane_operation_id: str | None
    item_count: int

    def __post_init__(self) -> None:
        attempted = self.lane_state != "unattempted"
        if (
            not _valid_identity(self.provider_id)
            or not _valid_identity(self.provider_plugin_id)
            or type(self.participant_ordinal) is not int
            or self.participant_ordinal < 0
            or type(self.participant_required) is not bool
            or type(self.lane_state) is not str
            or self.lane_state not in _RECALL_LANE_STATES
            or type(self.item_count) is not int
            or self.item_count < 0
            or (
                attempted
                and (
                    type(self.invocation_state) is not str
                    or self.invocation_state not in _RECALL_INVOCATION_STATES
                    or not _is_canonical_uuid(self.lane_operation_id)
                )
            )
            or (
                not attempted
                and (
                    self.invocation_state is not None
                    or self.lane_operation_id is not None
                    or self.item_count != 0
                )
            )
            or (
                self.lane_state == "contributed"
                and (self.invocation_state != "succeeded" or self.item_count < 1)
            )
            or (
                self.lane_state == "valid_empty"
                and (self.invocation_state != "succeeded" or self.item_count != 0)
            )
            or (
                self.lane_state == "optional_failed"
                and (
                    self.participant_required
                    or self.invocation_state == "succeeded"
                    or self.item_count != 0
                )
            )
            or (
                self.lane_state == "failed"
                and (self.invocation_state == "succeeded" or self.item_count != 0)
            )
        ):
            raise ValueError("Memory recall fan-out lane unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallFanoutResult:
    fanout_state: str
    fanout_reason: str
    lanes: tuple[_MemoryRecallFanoutLaneResult, ...]
    items: tuple[_MemoryRecallAttributedItem, ...] = field(repr=False)

    def __post_init__(self) -> None:
        expected_reason = (
            _RECALL_FANOUT_REASONS.get(self.fanout_state)
            if type(self.fanout_state) is str
            else None
        )
        if (
            expected_reason is None
            or type(self.fanout_reason) is not str
            or self.fanout_reason != expected_reason
            or type(self.lanes) is not tuple
            or any(type(lane) is not _MemoryRecallFanoutLaneResult for lane in self.lanes)
            or type(self.items) is not tuple
            or any(type(item) is not _MemoryRecallAttributedItem for item in self.items)
            or (self.fanout_state != "succeeded" and self.items)
            or (
                self.fanout_state == "succeeded"
                and any(lane.lane_state in {"failed", "unattempted"} for lane in self.lanes)
            )
            or (
                self.fanout_state == "succeeded"
                and not _recall_items_match_lanes(self.lanes, self.items)
            )
        ):
            raise ValueError("Memory recall fan-out unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveFanoutLaneResult:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    lane_state: str
    invocation_state: str | None
    lane_operation_id: str | None
    disposition: str | None

    def __post_init__(self) -> None:
        attempted = self.lane_state != "unattempted"
        if (
            not _valid_identity(self.provider_id)
            or not _valid_identity(self.provider_plugin_id)
            or type(self.participant_ordinal) is not int
            or self.participant_ordinal < 0
            or type(self.participant_required) is not bool
            or type(self.lane_state) is not str
            or self.lane_state not in _OBSERVE_LANE_STATES
            or (
                attempted
                and (
                    type(self.invocation_state) is not str
                    or self.invocation_state not in _OBSERVE_INVOCATION_STATES
                    or not _is_canonical_uuid(self.lane_operation_id)
                )
            )
            or (
                not attempted
                and (
                    self.invocation_state is not None
                    or self.lane_operation_id is not None
                    or self.disposition is not None
                )
            )
            or (
                self.lane_state == "observed"
                and (
                    self.invocation_state != "succeeded"
                    or self.disposition not in {"retained", "declined"}
                )
            )
            or (
                self.lane_state == "persistence_denied"
                and (self.invocation_state != "persistence_denied" or self.disposition is not None)
            )
            or (
                self.lane_state == "outcome_unknown"
                and (self.invocation_state != "outcome_unknown" or self.disposition is not None)
            )
            or (
                self.lane_state == "failed"
                and (
                    self.invocation_state in {"succeeded", "persistence_denied", "outcome_unknown"}
                    or self.disposition is not None
                )
            )
        ):
            raise ValueError("Memory observe fan-out lane unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveFanoutResult:
    fanout_state: str
    fanout_reason: str
    lanes: tuple[_MemoryObserveFanoutLaneResult, ...]

    def __post_init__(self) -> None:
        expected_reason = (
            _OBSERVE_FANOUT_REASONS.get(self.fanout_state)
            if type(self.fanout_state) is str
            else None
        )
        if (
            expected_reason is None
            or type(self.fanout_reason) is not str
            or self.fanout_reason != expected_reason
            or type(self.lanes) is not tuple
            or any(type(lane) is not _MemoryObserveFanoutLaneResult for lane in self.lanes)
            or (
                self.fanout_state == "completed"
                and any(
                    lane.lane_state in {"outcome_unknown", "unattempted"} for lane in self.lanes
                )
            )
            or (
                self.fanout_state == "outcome_unknown"
                and not any(lane.lane_state == "outcome_unknown" for lane in self.lanes)
            )
        ):
            raise ValueError("Memory observe fan-out unavailable.")


class _MemoryPlanFlowGate:
    """Sticky exact-plan and owning-flow revalidation for one fan-out."""

    __slots__ = (
        "_app_home",
        "_failure_state",
        "_mounted_runtime",
        "_outer_revalidation",
        "_plan",
        "_plugin_source_roots",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        outer_revalidation: Callable[[], str | None],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = plugin_source_roots
        self._mounted_runtime = mounted_runtime
        self._plan = plan
        self._outer_revalidation = outer_revalidation
        self._failure_state: str | None = None

    @property
    def failure_state(self) -> str | None:
        return self._failure_state

    def __call__(self) -> str | None:
        if self._failure_state is not None:
            return self._failure_state
        try:
            self._revalidate_plan()
            outer_state = self._inspect_outer()
            if outer_state is not None:
                self._failure_state = outer_state
                return outer_state
            self._revalidate_plan()
        except Exception:
            self._failure_state = "unavailable"
        return self._failure_state

    def _revalidate_plan(self) -> None:
        runtime_snapshot = self._mounted_runtime.loading_result
        if type(self._plan) is PreparedMemoryRecallPlan:
            current = revalidate_prepared_memory_recall_plan(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                prepared=self._plan,
            )
        elif type(self._plan) is PreparedMemoryObservePlan:
            current = revalidate_prepared_memory_observe_plan(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                prepared=self._plan,
            )
        else:
            raise ValueError
        if current != self._plan:
            raise ValueError

    def _inspect_outer(self) -> str | None:
        try:
            state = self._outer_revalidation()
        except Exception:
            return "unavailable"
        if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
            _close_escaped_callback_result(state)
            return "unavailable"
        if state is None:
            return None
        if type(state) is str and state == _OUTER_AUTHORITY_DENIED:
            return "authority_denied"
        return "unavailable"

    def __repr__(self) -> str:
        return "<Memory plan flow gate>"


class _MemoryProfileOuterFlowGate:
    """Sticky outer-flow checkpoint that never rederives a profile Memory plan."""

    __slots__ = ("_failure_state", "_outer_revalidation")

    def __init__(self, outer_revalidation: Callable[[], str | None]) -> None:
        if not callable(outer_revalidation):
            raise ValueError("Memory profile fan-out unavailable.")
        self._outer_revalidation = outer_revalidation
        self._failure_state: str | None = None

    @property
    def failure_state(self) -> str | None:
        return self._failure_state

    def __call__(self) -> str | None:
        if self._failure_state is not None:
            return self._failure_state
        try:
            state = self._outer_revalidation()
        except Exception:
            self._failure_state = "unavailable"
            return self._failure_state
        if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
            _close_escaped_callback_result(state)
            self._failure_state = "unavailable"
        elif state is None:
            return None
        elif type(state) is str and state == _OUTER_AUTHORITY_DENIED:
            self._failure_state = "authority_denied"
        else:
            self._failure_state = "unavailable"
        return self._failure_state

    def __repr__(self) -> str:
        return "<Memory profile outer-flow gate>"


def _recall_items_match_lanes(
    lanes: tuple[_MemoryRecallFanoutLaneResult, ...],
    items: tuple[_MemoryRecallAttributedItem, ...],
) -> bool:
    expected = tuple(
        (
            lane.provider_id,
            lane.provider_plugin_id,
            lane.participant_ordinal,
            lane.lane_operation_id,
            item_ordinal,
        )
        for lane in lanes
        if lane.lane_state == "contributed"
        for item_ordinal in range(lane.item_count)
    )
    actual = tuple(
        (
            item.provider_id,
            item.provider_plugin_id,
            item.participant_ordinal,
            item.lane_operation_id,
            item.item_ordinal,
        )
        for item in items
    )
    return actual == expected


def _valid_identity(value: object) -> bool:
    return type(value) is str and bool(value) and value == value.strip()


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError, AttributeError, TypeError:
        return False


def _close_escaped_callback_result(result: object) -> None:
    if inspect.isasyncgen(result):
        pending_close = result.aclose()
        try:
            pending_close.send(None)
        except StopIteration:
            pass
        except Exception:
            pass
        finally:
            close = getattr(pending_close, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()
        return
    if inspect.iscoroutine(result) or inspect.isgenerator(result):
        with suppress(Exception):
            result.close()
