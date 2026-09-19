from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from threading import Lock

from branespace.app.services.agents.runs.core.terminalization import (
    read_agent_run_facts,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
    SequentialInspectionSnapshot,
)
from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
    sequential_inspection_snapshot_from_sqlite_rows,
)
from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionTurnView
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_none,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs import AgentRunFactValidationResult

_BOUND_MODEL_FAILED_REASON = "bound_model_failed"
_SEQUENTIAL_MODEL_FAILED_REASON = "model_inference_failed"
_SIGNED_64_MAX = (1 << 63) - 1
_PROVIDER_FAILURE_CACHE_CAPACITY = 512


class AgentSessionProviderFailureCodeReader:
    """Bound repeated terminal-turn diagnostics without weakening their proof."""

    __slots__ = ("_app_home", "_cache", "_lock")

    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home
        self._cache: OrderedDict[tuple[object, ...], str | None] = OrderedDict()
        self._lock = Lock()

    def __call__(self, turn: AgentSessionTurnView) -> str | None:
        if not (
            _turn_has_complete_failed_run_provenance(turn)
            or _turn_has_sequential_model_failure_provenance(turn)
        ):
            return None
        key = _provider_failure_cache_key(app_home=self._app_home, turn=turn)
        with self._lock:
            if key in self._cache:
                code = self._cache.pop(key)
                self._cache[key] = code
                return code
            code = read_agent_session_turn_provider_failure_code(
                app_home=self._app_home,
                turn=turn,
            )
            self._cache[key] = code
            if len(self._cache) > _PROVIDER_FAILURE_CACHE_CAPACITY:
                self._cache.popitem(last=False)
            return code


class _ExactSequentialInspectionSnapshotReader:
    """Present one already-read immutable snapshot to the domain inspector."""

    __slots__ = ("_snapshot",)

    def __init__(self, snapshot: SequentialInspectionSnapshot) -> None:
        if type(snapshot) is not SequentialInspectionSnapshot:
            raise TypeError("sequential inspection snapshot must be exact.")
        self._snapshot = snapshot

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot:
        del job_id, after_sequence, page_limit
        return self._snapshot


def read_agent_session_turn_provider_failure_code(
    *,
    app_home: Path,
    turn: AgentSessionTurnView,
) -> str | None:
    """Read one optional safe failure code from validated durable Agent Run facts."""

    if _turn_has_complete_failed_run_provenance(turn):
        assert turn.job_id is not None
        try:
            facts = read_agent_run_facts(app_home=app_home, job_id=turn.job_id)
        except Exception:
            # This diagnostic is optional. A failed or unavailable read must not make
            # the durable session projection unavailable or invent a classification.
            return None
        return provider_failure_code_from_validated_agent_run_facts(
            turn=turn,
            facts=facts,
        )
    if not _turn_has_sequential_model_failure_provenance(turn):
        return None
    return _read_sequential_turn_provider_failure_code(app_home=app_home, turn=turn)


def provider_failure_code_from_validated_agent_run_facts(
    *,
    turn: AgentSessionTurnView,
    facts: AgentRunFactValidationResult,
) -> str | None:
    """Project only an exact, linked, strictly validated model-terminal code."""

    if (
        type(turn) is not AgentSessionTurnView
        or type(facts) is not AgentRunFactValidationResult
        or not _turn_has_complete_failed_run_provenance(turn)
        or facts.validation_state != "failed"
        or facts.reason_code != _BOUND_MODEL_FAILED_REASON
        or facts.errors
        or facts.job is None
        or facts.run is None
        or facts.move is None
        or facts.job.id != turn.job_id
        or facts.run.id != turn.run_id
        or facts.move.id != turn.move_id
        or facts.agent_run_invocation_id != turn.agent_run_invocation_id
        or facts.child_model_invocation_id is None
    ):
        return None

    terminal = facts.terminal_event
    if (
        type(terminal) is not Event
        or terminal.event_type != MODEL_INVOCATION_FAILED_EVENT_TYPE
        or terminal.source != MODEL_INVOCATION_EVENT_SOURCE
    ):
        return None
    try:
        payload = parse_model_invocation_terminal_payload(terminal.payload)
    except ModelInvocationValidationError, TypeError, ValueError:
        return None
    if (
        payload["terminal_state"] != "failed"
        or payload["terminal_reason"] != MODEL_PROVIDER_FAILED_REASON
        or payload["provider_error_type"] != MODEL_PROVIDER_ERROR_TYPE
        or payload["response_error"] is not None
        or payload["invocation_id"] != facts.child_model_invocation_id
        or payload["selected_provider_id"] != turn.selection.model_provider_id
        or payload["selected_provider_plugin_id"] != turn.selection.model_provider_plugin_id
        or payload["selected_model_id"] != turn.selection.model_id
    ):
        return None
    return provider_failure_code_or_none(payload["provider_error_reason"])


def provider_failure_code_from_validated_sequential_inspection(
    *,
    turn: AgentSessionTurnView,
    inspection: SequentialAgentRunInspection,
    terminal_event: Event,
    trace_event: Event,
) -> str | None:
    """Project one exact code from a strictly inspected sequential failed tail."""

    event_ids = _sequential_model_failure_event_ids(turn=turn, inspection=inspection)
    if (
        event_ids is None
        or type(terminal_event) is not Event
        or type(trace_event) is not Event
        or terminal_event.id != event_ids[0]
        or trace_event.id != event_ids[1]
        or terminal_event.event_type != MODEL_INVOCATION_FAILED_EVENT_TYPE
        or terminal_event.source != MODEL_INVOCATION_EVENT_SOURCE
        or terminal_event.actor_id != turn.selection.agent_provider_plugin_id
        or trace_event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        or trace_event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
        or trace_event.actor_id != turn.selection.agent_provider_plugin_id
        or terminal_event.sequence >= trace_event.sequence
    ):
        return None
    try:
        terminal = parse_model_invocation_terminal_payload(terminal_event.payload)
        trace = parse_capability_invocation_trace_payload_union(trace_event.payload)
    except Exception:
        return None
    terminal_code = provider_failure_code_or_none(terminal["provider_error_reason"])
    trace_code = provider_failure_code_or_none(trace["provider_error_reason"])
    if (
        terminal["terminal_state"] != "failed"
        or terminal["terminal_reason"] != MODEL_PROVIDER_FAILED_REASON
        or terminal["provider_error_type"] != MODEL_PROVIDER_ERROR_TYPE
        or terminal["response_error"] is not None
        or terminal["caller_plugin_id"] != turn.selection.agent_provider_plugin_id
        or terminal["capability_name"] != MODEL_INFER_CAPABILITY_NAME
        or terminal["selected_provider_id"] != turn.selection.model_provider_id
        or terminal["selected_provider_plugin_id"] != turn.selection.model_provider_plugin_id
        or terminal["selected_model_id"] != turn.selection.model_id
        or terminal["payload_persisted"] is not False
        or terminal["response_data_persisted"] is not False
        or trace["schema_version"] != 1
        or trace["invocation_id"] != terminal["invocation_id"]
        or trace["caller_plugin_id"] != turn.selection.agent_provider_plugin_id
        or trace["capability_name"] != MODEL_INFER_CAPABILITY_NAME
        or trace["requested_provider_id"] != turn.selection.model_provider_id
        or trace["selected_provider_id"] != turn.selection.model_provider_id
        or trace["selected_provider_plugin_id"] != turn.selection.model_provider_plugin_id
        or trace["selected_capability_name"] != MODEL_INFER_CAPABILITY_NAME
        or trace["selected_risk_class"] != "high"
        or trace["invocation_state"] != "provider_failed"
        or trace["invocation_reason"] != CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON
        or trace["provider_error_type"] != CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE
        or trace["response_error"] is not None
        or trace["payload_persisted"] is not False
        or trace["response_data_persisted"] is not False
        or terminal_code is None
        or terminal_code != trace_code
    ):
        return None
    return terminal_code


def _read_sequential_turn_provider_failure_code(
    *,
    app_home: Path,
    turn: AgentSessionTurnView,
) -> str | None:
    assert turn.job_id is not None
    try:
        rows = SQLiteSequentialInspectionReader(
            database_path(app_home),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        ).read(
            job_id=turn.job_id,
            after_sequence=_SIGNED_64_MAX,
            page_limit=1,
            # This projection proves only the terminal model tail. The aggregate,
            # lifecycle root, terminal closure, outer cardinality, and exact tail
            # facts remain checked below; replaying every prior Move here would
            # make a hot session read quadratic in the Run's Move count.
            move_chunk_validator=None,
        )
        if rows is None:
            return None
        snapshot = sequential_inspection_snapshot_from_sqlite_rows(rows)
        tail = snapshot.moves.failed_tail
        move_count = snapshot.moves.observed_total
        if tail is None or move_count < 1 or tail.move.sequence != move_count:
            return None
        tail_snapshot = replace(
            snapshot,
            moves=replace(
                snapshot.moves,
                items=(tail,),
                next_after_sequence=None,
            ),
        )
        inspection = SequentialAgentRunInspector(
            _ExactSequentialInspectionSnapshotReader(tail_snapshot)
        ).inspect(
            job_id=turn.job_id,
            after_sequence=move_count - 1,
            page_limit=1,
        )
        event_ids = _sequential_model_failure_event_ids(turn=turn, inspection=inspection)
        if event_ids is None or rows.tail is None:
            return None
        matched_events = tuple(event for event in rows.tail.events if event.id in event_ids)
        events_by_id = {event.id: event for event in matched_events}
        if len(matched_events) != 2 or set(events_by_id) != set(event_ids):
            return None
        terminal_event = events_by_id[event_ids[0]]
        trace_event = events_by_id[event_ids[1]]
    except Exception:
        return None
    return provider_failure_code_from_validated_sequential_inspection(
        turn=turn,
        inspection=inspection,
        terminal_event=terminal_event,
        trace_event=trace_event,
    )


def _sequential_model_failure_event_ids(
    *,
    turn: AgentSessionTurnView,
    inspection: SequentialAgentRunInspection,
) -> tuple[str, str] | None:
    move_count = _sequential_model_failure_move_count(turn=turn, inspection=inspection)
    if move_count is None:
        return None
    assert inspection.record is not None
    record = inspection.record
    try:
        page = record["move_page"]
        items = page["items"]
        if (
            not isinstance(page, Mapping)
            or page["job_id"] != turn.job_id
            or page["run_id"] != turn.run_id
            or type(page["after_sequence"]) is not int
            or page["after_sequence"] < 0
            or page["observed_total"] != move_count
            or page["next_after_sequence"] is not None
            or not isinstance(items, Sequence)
            or isinstance(items, str | bytes)
            or not items
            or page["after_sequence"] + len(items) != move_count
        ):
            return None
        tail = items[-1]
        if (
            not isinstance(tail, Mapping)
            or tail["sequence"] != move_count
            or tail["move_type"] != SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
            or tail["state"] != "failed"
            or tail["validation_state"] != "valid"
            or tail["reason_code"] != "failed_tail"
            or (turn.move_id is not None and tail["move_id"] != turn.move_id)
            or type(tail["terminal_event_id"]) is not str
            or not tail["terminal_event_id"]
            or type(tail["trace_event_id"]) is not str
            or not tail["trace_event_id"]
        ):
            return None
    except IndexError, KeyError, TypeError:
        return None
    return tail["terminal_event_id"], tail["trace_event_id"]


def _sequential_model_failure_move_count(
    *,
    turn: AgentSessionTurnView,
    inspection: SequentialAgentRunInspection,
) -> int | None:
    if (
        type(turn) is not AgentSessionTurnView
        or type(inspection) is not SequentialAgentRunInspection
        or not _turn_has_sequential_model_failure_provenance(turn)
        or inspection.classification != "failed"
        or inspection.reason_code != _SEQUENTIAL_MODEL_FAILED_REASON
        or not isinstance(inspection.record, Mapping)
    ):
        return None
    try:
        record = inspection.record
        if (
            record["invocation_id"] != turn.agent_run_invocation_id
            or record["job_id"] != turn.job_id
            or record["run_id"] != turn.run_id
            or type(record["move_count"]) is not int
            or record["move_count"] < 1
        ):
            return None
    except KeyError, TypeError:
        return None
    return record["move_count"]


def _turn_has_complete_failed_run_provenance(turn: AgentSessionTurnView) -> bool:
    return (
        type(turn) is AgentSessionTurnView
        and turn.state == "failed"
        and turn.reason_code == _BOUND_MODEL_FAILED_REASON
        and all(
            type(value) is str and bool(value)
            for value in (
                turn.agent_run_invocation_id,
                turn.job_id,
                turn.run_id,
                turn.move_id,
            )
        )
    )


def _turn_has_sequential_model_failure_provenance(turn: AgentSessionTurnView) -> bool:
    return (
        type(turn) is AgentSessionTurnView
        and turn.state == "failed"
        and turn.reason_code == _SEQUENTIAL_MODEL_FAILED_REASON
        and all(
            type(value) is str and bool(value)
            for value in (
                turn.agent_run_invocation_id,
                turn.job_id,
                turn.run_id,
            )
        )
        and (turn.move_id is None or (type(turn.move_id) is str and bool(turn.move_id)))
    )


def _provider_failure_cache_key(
    *,
    app_home: Path,
    turn: AgentSessionTurnView,
) -> tuple[object, ...]:
    path = database_path(app_home).resolve()
    try:
        stat = path.stat()
        database_identity: tuple[object, ...] = (str(path), stat.st_dev, stat.st_ino)
    except OSError:
        database_identity = (str(path), None, None)
    selection = turn.selection
    return (
        *database_identity,
        turn.session_id,
        turn.turn_id,
        turn.revision,
        turn.latest_event_sequence,
        turn.state,
        turn.reason_code,
        turn.agent_run_invocation_id,
        turn.job_id,
        turn.run_id,
        turn.move_id,
        selection.preset_id,
        selection.preset_revision,
        selection.agent_provider_id,
        selection.agent_provider_plugin_id,
        selection.model_provider_id,
        selection.model_provider_plugin_id,
        selection.model_id,
    )


__all__ = (
    "AgentSessionProviderFailureCodeReader",
    "provider_failure_code_from_validated_agent_run_facts",
    "provider_failure_code_from_validated_sequential_inspection",
    "read_agent_session_turn_provider_failure_code",
)
