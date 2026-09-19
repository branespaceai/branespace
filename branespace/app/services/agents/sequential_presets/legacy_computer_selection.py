from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import UUID

from branespace.app.services.onboarding.provider_catalog import (
    LOCAL_COMPUTER_PLUGIN_ID,
    LOCAL_COMPUTER_PROVIDER_ID,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import (
    EventReadResult,
    read_event_results_by_types_after,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
    preset_snapshot_payload,
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetRecord,
    sequential_preset_default_set_payload,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    derive_computer_selection_id,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Job,
    JobState,
    require_non_empty,
    validate_job_transition,
)
from branespace.kernel.domain.substrate.events import Event

from .managed_standard_identity import standard_sequential_preset_id

_EVENT_PAGE_SIZE = 128
_MAX_LINEAGE_EVENTS = 4_096
_LINEAGE_EVENT_TYPES = (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
)


class LegacyV4ComputerSelectionLineageUnavailable(RuntimeError):
    """Raised when ADR-163 cannot prove one legacy computer selection."""


def resolve_legacy_v4_computer_selection_from_managed_lineage(
    *,
    home: Path | None,
    preset_id: str,
    preset_revision: str,
    computer_resource_reference: str,
) -> ComputerSelectionId:
    """Resolve only ADR-163's closed managed-default historical proof.

    Canonical managed-default provenance and fully validated historical Job
    binding evidence for the same reference are both required. Every matching
    binding must yield one exact provider-owned identity. The returned stable
    selector still must resolve uniquely to a current ready mount; it never
    revives the generation-local reference or grants operation authority.
    """

    try:
        exact_preset_id = validate_preset_id(preset_id)
        exact_revision = validate_preset_revision(preset_revision)
        exact_reference = _canonical_resource_reference(computer_resource_reference)
        path = database_path(resolve_home(home))
        events = _read_bounded_lineage_events(path)
        if not _has_exact_v4_snapshot(
            events,
            preset_id=exact_preset_id,
            preset_revision=exact_revision,
            computer_resource_reference=exact_reference,
        ):
            raise LegacyV4ComputerSelectionLineageUnavailable
        if exact_reference not in _managed_default_resource_references(events):
            raise LegacyV4ComputerSelectionLineageUnavailable
        provider_plugin_id, provider_id, provider_resource_id = (
            _exact_historical_computer_binding_identity(
                events,
                path=path,
                computer_resource_reference=exact_reference,
            )
        )
        return derive_computer_selection_id(
            provider_plugin_id=provider_plugin_id,
            provider_id=provider_id,
            provider_resource_id=provider_resource_id,
        )
    except LegacyV4ComputerSelectionLineageUnavailable:
        raise LegacyV4ComputerSelectionLineageUnavailable(
            "legacy v4 computer selection lineage is unavailable."
        ) from None
    except Exception:
        raise LegacyV4ComputerSelectionLineageUnavailable(
            "legacy v4 computer selection lineage is unavailable."
        ) from None


def _read_bounded_lineage_events(path: Path) -> tuple[Event, ...]:
    events: list[Event] = []
    after_sequence = 0
    while True:
        remaining_with_overflow_witness = _MAX_LINEAGE_EVENTS + 1 - len(events)
        page = read_event_results_by_types_after(
            path,
            event_types=_LINEAGE_EVENT_TYPES,
            after_sequence=after_sequence,
            limit=min(_EVENT_PAGE_SIZE, remaining_with_overflow_witness),
        )
        if not page:
            return tuple(events)
        _append_exact_page(events, page, after_sequence=after_sequence)
        if len(events) > _MAX_LINEAGE_EVENTS:
            raise LegacyV4ComputerSelectionLineageUnavailable
        after_sequence = events[-1].sequence
        if len(page) < _EVENT_PAGE_SIZE:
            return tuple(events)


def _append_exact_page(
    events: list[Event],
    page: Sequence[EventReadResult],
    *,
    after_sequence: int,
) -> None:
    previous_sequence = after_sequence
    for result in page:
        event = result.event
        if (
            result.error is not None
            or event is None
            or event.sequence != result.sequence
            or event.id != result.event_id
            or event.event_type != result.event_type
            or event.created_at != result.created_at
            or event.sequence <= previous_sequence
        ):
            raise LegacyV4ComputerSelectionLineageUnavailable
        events.append(event)
        previous_sequence = event.sequence


def _has_exact_v4_snapshot(
    events: Sequence[Event],
    *,
    preset_id: str,
    preset_revision: str,
    computer_resource_reference: str,
) -> bool:
    for event in events:
        if (
            event.source != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
            or event.event_type
            not in {
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
            }
            or event.payload.get("family") != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4
        ):
            continue
        record = _v4_record_from_snapshot_event(event)
        if (
            record.preset_id == preset_id
            and record.revision == preset_revision
            and record.document.computer_resource_reference == computer_resource_reference
        ):
            return True
    return False


def _managed_default_resource_references(events: Sequence[Event]) -> frozenset[str]:
    inference_preset_sequences: dict[str, int] = {}
    for event in events:
        if event.source == AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE and event.event_type in {
            AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
            AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
        }:
            record = _model_record_from_snapshot_event(event)
            inference_preset_sequences.setdefault(record.preset_id, event.sequence)

    managed_origins: dict[str, tuple[str, int]] = {}
    for inference_preset_id, first_sequence in inference_preset_sequences.items():
        managed_id = standard_sequential_preset_id(inference_preset_id)
        existing = managed_origins.get(managed_id)
        if existing is not None and existing[0] != inference_preset_id:
            raise LegacyV4ComputerSelectionLineageUnavailable
        managed_origins[managed_id] = (inference_preset_id, first_sequence)

    latest_revision: dict[str, str] = {}
    pending_reference: dict[tuple[str, str], str] = {}
    proven_references: set[str] = set()
    for event in events:
        if event.source != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE:
            continue
        if event.event_type in {
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
        }:
            preset_id = validate_preset_id(event.payload.get("preset_id"))
            revision = validate_preset_revision(event.payload.get("revision"))
            managed_origin = managed_origins.get(preset_id)
            if managed_origin is None:
                continue
            latest_revision[preset_id] = revision
            if event.payload.get("family") != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4:
                continue
            record = _v4_record_from_snapshot_event(event)
            if managed_origin[1] >= event.sequence:
                continue
            pending_reference[(preset_id, revision)] = record.document.computer_resource_reference
            continue
        if (
            event.event_type != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE
            or event.payload.get("family") != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4
        ):
            continue
        preset_id, revision = _v4_default_identity(event.payload)
        if latest_revision.get(preset_id) != revision:
            continue
        reference = pending_reference.get((preset_id, revision))
        if reference is not None:
            proven_references.add(reference)
    return frozenset(proven_references)


def _model_record_from_snapshot_event(event: Event) -> AgentRunCompositionPresetRecord:
    payload = event.payload
    record = AgentRunCompositionPresetRecord(
        preset_id=payload["preset_id"],
        document=AgentRunCompositionPresetDocument(
            display_name=payload["display_name"],
            agent_provider_id=payload["agent_provider_id"],
            agent_provider_plugin_id=payload["agent_provider_plugin_id"],
            model_provider_id=payload["model_provider_id"],
            model_provider_plugin_id=payload["model_provider_plugin_id"],
            model_id=payload["model_id"],
        ),
        revision=payload["revision"],
        status=payload["status"],
        created_at=payload["created_at"],
        updated_at=payload["updated_at"],
        deleted_at=payload["deleted_at"],
    )
    expected = preset_snapshot_payload(
        record,
        command_origin=payload["command_origin"],
    )
    if dict(expected) != dict(payload):
        raise LegacyV4ComputerSelectionLineageUnavailable
    return record


def _v4_record_from_snapshot_event(
    event: Event,
) -> SequentialAgentRunCompositionPresetRecord:
    payload = event.payload
    document = SequentialAgentRunCompositionPresetDocumentV4(
        display_name=payload["display_name"],
        agent_provider_id=payload["agent_provider_id"],
        agent_provider_plugin_id=payload["agent_provider_plugin_id"],
        model_provider_id=payload["model_provider_id"],
        model_provider_plugin_id=payload["model_provider_plugin_id"],
        model_id=payload["model_id"],
        memory_mode=payload["memory_mode"],
        memory_plugin_id=payload["memory_plugin_id"],
        memory_recall_provider_id=payload["memory_recall_provider_id"],
        memory_observe_provider_id=payload["memory_observe_provider_id"],
        memory_scope_id=payload["memory_scope_id"],
        computer_resource_reference=payload["computer_resource_reference"],
        image_generation_provider_id=payload["image_generation_provider_id"],
        image_generation_provider_plugin_id=(payload["image_generation_provider_plugin_id"]),
        image_generation_model_id=payload["image_generation_model_id"],
        web_search_provider_id=payload["web_search_provider_id"],
        web_search_provider_plugin_id=payload["web_search_provider_plugin_id"],
        web_search_model_id=payload["web_search_model_id"],
    )
    record = SequentialAgentRunCompositionPresetRecord(
        preset_id=payload["preset_id"],
        document=document,
        revision=payload["revision"],
        status=payload["status"],
        created_at=payload["created_at"],
        updated_at=payload["updated_at"],
        deleted_at=payload["deleted_at"],
    )
    expected = sequential_preset_snapshot_payload(
        record,
        command_origin=payload["command_origin"],
    )
    if dict(expected) != dict(payload):
        raise LegacyV4ComputerSelectionLineageUnavailable
    return record


def _v4_default_identity(payload: Mapping[str, Any]) -> tuple[str, str]:
    default = AgentRunCompositionPresetDefault(
        preset_id=payload["preset_id"],
        preset_revision=payload["preset_revision"],
        set_at=payload["set_at"],
    )
    expected = sequential_preset_default_set_payload(
        default,
        command_origin=payload["command_origin"],
        family=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    )
    if dict(expected) != dict(payload):
        raise LegacyV4ComputerSelectionLineageUnavailable
    return default.preset_id, default.preset_revision


def _exact_historical_computer_binding_identity(
    events: Sequence[Event],
    *,
    path: Path,
    computer_resource_reference: str,
) -> tuple[str, str, str]:
    candidates: list[tuple[Event, Mapping[str, Any]]] = []
    for event in events:
        if event.event_type != JOB_CREATED_EVENT_TYPE or event.source != RUNTIME_EVENT_SOURCE:
            continue
        raw_metadata = event.payload.get("payload")
        raw_computer = _raw_computer_binding(raw_metadata)
        if raw_computer.get("resource_reference") != computer_resource_reference:
            continue
        metadata = validate_recorded_sequential_agent_run_job_metadata(raw_metadata)
        if (
            set(event.payload) != {"job_id", "job_type", "state", "payload"}
            or require_non_empty("job_id", event.payload["job_id"]) != event.payload["job_id"]
            or event.payload["job_type"] != SEQUENTIAL_AGENT_RUN_JOB_TYPE
            or event.payload["state"] != JobState.QUEUED.value
            or event.actor_id != metadata["initiator"]["actor_id"]
        ):
            raise LegacyV4ComputerSelectionLineageUnavailable
        candidates.append((event, metadata))

    if not candidates:
        raise LegacyV4ComputerSelectionLineageUnavailable

    candidate_job_ids: set[str] = set()
    for event, _metadata in candidates:
        job_id = event.payload["job_id"]
        if job_id in candidate_job_ids:
            raise LegacyV4ComputerSelectionLineageUnavailable
        candidate_job_ids.add(job_id)
        matching_creation_events = tuple(
            candidate
            for candidate in events
            if candidate.source == RUNTIME_EVENT_SOURCE
            and candidate.event_type == JOB_CREATED_EVENT_TYPE
            and candidate.payload.get("job_id") == job_id
        )
        if len(matching_creation_events) != 1:
            raise LegacyV4ComputerSelectionLineageUnavailable

    ordered_job_ids = tuple(event.payload["job_id"] for event, _metadata in candidates)
    mirrored_jobs = _read_mirrored_jobs(path, job_ids=ordered_job_ids)
    if len(mirrored_jobs) != len(candidates):
        raise LegacyV4ComputerSelectionLineageUnavailable

    identities: set[tuple[str, str, str]] = set()
    for (event, event_metadata), job in zip(candidates, mirrored_jobs, strict=True):
        if job is None:
            raise LegacyV4ComputerSelectionLineageUnavailable
        _validate_mirrored_job(
            events,
            event=event,
            event_metadata=event_metadata,
            job=job,
        )
        computer = event_metadata["binding"]["computer_binding"]
        identities.add(
            (
                computer["provider_plugin_id"],
                computer["provider_id"],
                computer["provider_resource_id"],
            )
        )
    if len(identities) != 1:
        raise LegacyV4ComputerSelectionLineageUnavailable
    identity = next(iter(identities))
    if identity[:2] != (LOCAL_COMPUTER_PLUGIN_ID, LOCAL_COMPUTER_PROVIDER_ID):
        raise LegacyV4ComputerSelectionLineageUnavailable
    return identity


def _read_mirrored_jobs(
    path: Path,
    *,
    job_ids: Sequence[str],
) -> tuple[Job | None, ...]:
    with closing(connect_readonly_database(path)) as connection:
        store = SQLiteRuntimeStore(connection)
        return tuple(store.get_job(job_id) for job_id in job_ids)


def _validate_mirrored_job(
    events: Sequence[Event],
    *,
    event: Event,
    event_metadata: Mapping[str, Any],
    job: Job,
) -> None:
    job_id = event.payload["job_id"]
    if (
        job.id != job_id
        or job.job_type != event.payload["job_type"]
        or job.payload != event.payload["payload"]
    ):
        raise LegacyV4ComputerSelectionLineageUnavailable
    row_metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    if row_metadata != event_metadata:
        raise LegacyV4ComputerSelectionLineageUnavailable

    current_state = JobState.QUEUED
    lifecycle_events = tuple(
        candidate
        for candidate in events
        if candidate.source == RUNTIME_EVENT_SOURCE
        and candidate.event_type == JOB_STATE_CHANGED_EVENT_TYPE
        and candidate.payload.get("job_id") == job_id
    )
    for lifecycle_event in lifecycle_events:
        if lifecycle_event.sequence <= event.sequence or set(lifecycle_event.payload) != {
            "job_id",
            "from_state",
            "to_state",
        }:
            raise LegacyV4ComputerSelectionLineageUnavailable
        from_state = JobState(lifecycle_event.payload["from_state"])
        to_state = JobState(lifecycle_event.payload["to_state"])
        if from_state is not current_state:
            raise LegacyV4ComputerSelectionLineageUnavailable
        validate_job_transition(from_state, to_state)
        current_state = to_state
    if current_state is not job.state:
        raise LegacyV4ComputerSelectionLineageUnavailable


def _raw_computer_binding(metadata: Any) -> Mapping[str, Any]:
    if not isinstance(metadata, Mapping):
        return {}
    binding = metadata.get("binding")
    if not isinstance(binding, Mapping):
        return {}
    computer = binding.get("computer_binding")
    return computer if isinstance(computer, Mapping) else {}


def _canonical_resource_reference(value: Any) -> str:
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("computer_resource_reference must be a canonical UUID.")
    return value


__all__ = (
    "LegacyV4ComputerSelectionLineageUnavailable",
    "resolve_legacy_v4_computer_selection_from_managed_lineage",
)
