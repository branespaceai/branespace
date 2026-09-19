from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.onboarding.provider_catalog import (
    LOCAL_COMPUTER_PLUGIN_ID,
    LOCAL_COMPUTER_PROVIDER_ID,
)
from branespace.app.services.sequential_agent_run_composition_presets.legacy_computer_selection import (
    LegacyV4ComputerSelectionLineageUnavailable,
    resolve_legacy_v4_computer_selection_from_managed_lineage,
)
from branespace.app.services.sequential_agent_run_composition_presets.managed_standard_identity import (
    standard_sequential_preset_id,
)
from branespace.data_layer.sqlite.substrate.events.store import EventReadResult
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
    AgentRunCompositionPresetStatus,
    preset_snapshot_payload,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetRecord,
    sequential_preset_default_set_payload,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    derive_computer_selection_id,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Job,
    JobState,
)
from branespace.kernel.domain.substrate.events import Event

MODULE = (
    "branespace.app.services.sequential_agent_run_composition_presets.legacy_computer_selection"
)
_HOME = Path("/tmp/branespace-legacy-lineage-test")
_REFERENCE = "11111111-1111-4111-8111-111111111111"
_INFERENCE_ID = f"preset_{'1' * 32}"
_MANAGED_ID = standard_sequential_preset_id(_INFERENCE_ID)
_CUSTOM_ID = f"preset_{'2' * 32}"
_MANAGED_REVISION = f"rev_{'1' * 32}"
_CUSTOM_REVISION = f"rev_{'2' * 32}"
_PROVIDER_RESOURCE_ID = "local_macos.current_user"
_TIMESTAMP = "2026-09-05T10:00:00.000Z"


class LegacyComputerSelectionTests(TestCase):
    def test_qwen_profile_sharing_exact_managed_reference_resolves_exact_binding(self) -> None:
        events = _qualifying_events()

        selection = _resolve(events)

        self.assertEqual(
            selection,
            derive_computer_selection_id(
                provider_plugin_id=LOCAL_COMPUTER_PLUGIN_ID,
                provider_id=LOCAL_COMPUTER_PROVIDER_ID,
                provider_resource_id=_PROVIDER_RESOURCE_ID,
            ),
        )

    def test_lineage_after_more_than_two_pages_of_unrelated_events_is_found(self) -> None:
        noise = tuple(_foreign_event(sequence) for sequence in range(1, 301))
        events = noise + _qualifying_events(first_sequence=301)
        read_calls: list[tuple[int, int]] = []

        selection = _resolve(events, read_calls=read_calls)

        self.assertEqual(selection.value[:7], "sha256:")
        self.assertGreaterEqual(len(read_calls), 3)
        self.assertEqual(read_calls[0], (0, 128))
        self.assertEqual(read_calls[1], (128, 128))

    def test_matching_managed_snapshot_without_exact_default_revision_is_rejected(self) -> None:
        events = list(_qualifying_events())
        events[2] = _default_event(
            sequence=3,
            preset_id=_MANAGED_ID,
            revision=f"rev_{'f' * 32}",
        )

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(tuple(events))

    def test_foreign_provider_binding_is_rejected(self) -> None:
        events = list(_qualifying_events())
        events[-1] = _job_event(
            sequence=5,
            reference=_REFERENCE,
            provider_plugin_id="example.foreign.computer",
            provider_id="example.foreign.computer.default",
            provider_resource_id="foreign.resource",
        )

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(tuple(events))

    def test_conflicting_exact_binding_tuples_are_rejected(self) -> None:
        events = _qualifying_events() + (
            _job_event(
                sequence=6,
                reference=_REFERENCE,
                provider_plugin_id=LOCAL_COMPUTER_PLUGIN_ID,
                provider_id=LOCAL_COMPUTER_PROVIDER_ID,
                provider_resource_id="local_macos.other_user",
            ),
        )

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events)

    def test_matching_job_event_without_mirrored_row_is_rejected(self) -> None:
        events = _qualifying_events()

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events, mirrored_job_overrides={"job-5": None})

    def test_mirrored_job_payload_divergent_from_creation_event_is_rejected(self) -> None:
        events = _qualifying_events()
        divergent = Job(
            id="job-5",
            job_type="agent.run.v1",
            state=JobState.QUEUED,
            payload={"different": "payload"},
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
        )

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events, mirrored_job_overrides={"job-5": divergent})

    def test_duplicate_creation_event_for_same_job_is_rejected(self) -> None:
        events = _qualifying_events() + (
            _job_event(sequence=6, job_id="job-5", reference=_REFERENCE),
        )

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events)

    def test_mirrored_terminal_state_requires_exact_durable_lifecycle(self) -> None:
        events = _qualifying_events() + (
            _job_state_event(
                sequence=6,
                job_id="job-5",
                from_state=JobState.QUEUED,
                to_state=JobState.RUNNING,
            ),
            _job_state_event(
                sequence=7,
                job_id="job-5",
                from_state=JobState.RUNNING,
                to_state=JobState.COMPLETED,
            ),
        )
        creation = events[4]
        completed = _mirrored_job_from_event(creation, state=JobState.COMPLETED)

        selection = _resolve(
            events,
            mirrored_job_overrides={"job-5": completed},
        )

        self.assertEqual(selection.value[:7], "sha256:")

    def test_state_change_before_creation_event_is_rejected(self) -> None:
        events = (
            _job_state_event(
                sequence=9,
                job_id="job-14",
                from_state=JobState.QUEUED,
                to_state=JobState.RUNNING,
            ),
            *_qualifying_events(first_sequence=10),
        )
        creation = events[-1]
        running = _mirrored_job_from_event(creation, state=JobState.RUNNING)

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events, mirrored_job_overrides={"job-14": running})

    def test_malformed_matching_recorded_job_binding_is_rejected(self) -> None:
        events = _qualifying_events()

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events, recorded_job_validator=ValueError("malformed"))

    def test_managed_lineage_without_recorded_job_binding_is_rejected(self) -> None:
        events = _qualifying_events()[:-1]

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events)

    def test_custom_snapshot_and_job_binding_without_managed_lineage_are_rejected(self) -> None:
        events = (
            _model_event(1),
            _sequential_event(
                sequence=2,
                preset_id=_CUSTOM_ID,
                revision=_CUSTOM_REVISION,
                reference=_REFERENCE,
                display_name="local qwen3.8 27b mxfp8",
            ),
            _job_event(sequence=3, reference=_REFERENCE),
        )

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events)

    def test_missing_exact_custom_revision_snapshot_is_rejected(self) -> None:
        events = _qualifying_events()

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events, preset_revision=f"rev_{'e' * 32}")

    def test_event_history_over_hard_bound_is_rejected(self) -> None:
        events = tuple(_foreign_event(sequence) for sequence in range(1, 4_098))

        with self.assertRaises(LegacyV4ComputerSelectionLineageUnavailable):
            _resolve(events)


def _resolve(
    events: Sequence[Event],
    *,
    preset_revision: str = _CUSTOM_REVISION,
    read_calls: list[tuple[int, int]] | None = None,
    recorded_job_validator: Exception | None = None,
    mirrored_job_overrides: Mapping[str, Job | None] | None = None,
):
    ordered = tuple(sorted(events, key=lambda event: event.sequence))
    overrides = dict(mirrored_job_overrides or {})

    def read_page(
        path: Path,
        *,
        event_types: tuple[str, ...],
        after_sequence: int,
        limit: int,
    ) -> tuple[EventReadResult, ...]:
        del path, event_types
        if read_calls is not None:
            read_calls.append((after_sequence, limit))
        page = tuple(event for event in ordered if event.sequence > after_sequence)[:limit]
        return tuple(_read_result(event) for event in page)

    def validate_recorded_job(payload):
        if recorded_job_validator is not None:
            raise recorded_job_validator
        return payload

    creation_events = {
        event.payload["job_id"]: event
        for event in ordered
        if event.source == RUNTIME_EVENT_SOURCE
        and event.event_type == JOB_CREATED_EVENT_TYPE
        and isinstance(event.payload.get("job_id"), str)
    }

    def read_mirrored_jobs(
        path: Path,
        *,
        job_ids: Sequence[str],
    ) -> tuple[Job | None, ...]:
        del path
        return tuple(
            overrides.get(job_id, _mirrored_job_from_event(creation_events[job_id]))
            for job_id in job_ids
        )

    with (
        patch(f"{MODULE}.read_event_results_by_types_after", side_effect=read_page),
        patch(f"{MODULE}._read_mirrored_jobs", side_effect=read_mirrored_jobs),
        patch(
            f"{MODULE}.validate_recorded_sequential_agent_run_job_metadata",
            side_effect=validate_recorded_job,
        ),
    ):
        return resolve_legacy_v4_computer_selection_from_managed_lineage(
            home=_HOME,
            preset_id=_CUSTOM_ID,
            preset_revision=preset_revision,
            computer_resource_reference=_REFERENCE,
        )


def _qualifying_events(*, first_sequence: int = 1) -> tuple[Event, ...]:
    return (
        _model_event(first_sequence),
        _sequential_event(
            sequence=first_sequence + 1,
            preset_id=_MANAGED_ID,
            revision=_MANAGED_REVISION,
            reference=_REFERENCE,
            display_name="Managed default",
        ),
        _default_event(
            sequence=first_sequence + 2,
            preset_id=_MANAGED_ID,
            revision=_MANAGED_REVISION,
        ),
        _sequential_event(
            sequence=first_sequence + 3,
            preset_id=_CUSTOM_ID,
            revision=_CUSTOM_REVISION,
            reference=_REFERENCE,
            display_name="local qwen3.8 27b mxfp8",
            model_id="qwen3.8:27b-mxfp8",
        ),
        _job_event(sequence=first_sequence + 4, reference=_REFERENCE),
    )


def _model_event(sequence: int) -> Event:
    record = AgentRunCompositionPresetRecord(
        preset_id=_INFERENCE_ID,
        document=AgentRunCompositionPresetDocument(
            display_name="Inference default",
            agent_provider_id="example.agent",
            agent_provider_plugin_id="example.agent.plugin",
            model_provider_id="example.model",
            model_provider_plugin_id="example.model.plugin",
            model_id="example-model",
        ),
        revision=f"rev_{'a' * 32}",
        status=AgentRunCompositionPresetStatus.ACTIVE,
        created_at=_TIMESTAMP,
        updated_at=_TIMESTAMP,
    )
    return _event(
        sequence=sequence,
        event_type=AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
        source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
        payload=preset_snapshot_payload(record, command_origin="local.http"),
    )


def _sequential_event(
    *,
    sequence: int,
    preset_id: str,
    revision: str,
    reference: str,
    display_name: str,
    model_id: str = "example-model",
) -> Event:
    record = SequentialAgentRunCompositionPresetRecord(
        preset_id=preset_id,
        document=SequentialAgentRunCompositionPresetDocumentV4(
            display_name=display_name,
            agent_provider_id="example.sequential.agent",
            agent_provider_plugin_id="example.sequential.agent.plugin",
            model_provider_id="example.model",
            model_provider_plugin_id="example.model.plugin",
            model_id=model_id,
            memory_mode="disabled",
            memory_plugin_id=None,
            memory_recall_provider_id=None,
            memory_observe_provider_id=None,
            memory_scope_id=None,
            computer_resource_reference=reference,
            image_generation_provider_id=None,
            image_generation_provider_plugin_id=None,
            image_generation_model_id=None,
            web_search_provider_id=None,
            web_search_provider_plugin_id=None,
            web_search_model_id=None,
        ),
        revision=revision,
        status=AgentRunCompositionPresetStatus.ACTIVE,
        created_at=_TIMESTAMP,
        updated_at=_TIMESTAMP,
    )
    return _event(
        sequence=sequence,
        event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
        source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
        payload=sequential_preset_snapshot_payload(record, command_origin="local.http"),
    )


def _default_event(
    *,
    sequence: int,
    preset_id: str,
    revision: str,
) -> Event:
    default = AgentRunCompositionPresetDefault(
        preset_id=preset_id,
        preset_revision=revision,
        set_at=_TIMESTAMP,
    )
    return _event(
        sequence=sequence,
        event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
        source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
        payload=sequential_preset_default_set_payload(
            default,
            command_origin="local.cli",
            family=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
        ),
    )


def _job_event(
    *,
    sequence: int,
    reference: str,
    job_id: str | None = None,
    provider_plugin_id: str = LOCAL_COMPUTER_PLUGIN_ID,
    provider_id: str = LOCAL_COMPUTER_PROVIDER_ID,
    provider_resource_id: str = _PROVIDER_RESOURCE_ID,
) -> Event:
    actor_id = "local.node.operator"
    metadata = {
        "initiator": {"kind": "local_operator", "actor_id": actor_id},
        "binding": {
            "computer_binding": {
                "resource_reference": reference,
                "provider_plugin_id": provider_plugin_id,
                "provider_id": provider_id,
                "provider_resource_id": provider_resource_id,
            }
        },
    }
    return _event(
        sequence=sequence,
        event_type=JOB_CREATED_EVENT_TYPE,
        source=RUNTIME_EVENT_SOURCE,
        actor_id=actor_id,
        payload={
            "job_id": job_id or f"job-{sequence}",
            "job_type": "agent.run.v1",
            "state": "queued",
            "payload": metadata,
        },
    )


def _job_state_event(
    *,
    sequence: int,
    job_id: str,
    from_state: JobState,
    to_state: JobState,
) -> Event:
    return _event(
        sequence=sequence,
        event_type=JOB_STATE_CHANGED_EVENT_TYPE,
        source=RUNTIME_EVENT_SOURCE,
        payload={
            "job_id": job_id,
            "from_state": from_state.value,
            "to_state": to_state.value,
        },
    )


def _mirrored_job_from_event(
    event: Event,
    *,
    state: JobState = JobState.QUEUED,
) -> Job:
    return Job(
        id=event.payload["job_id"],
        job_type=event.payload["job_type"],
        state=state,
        payload=event.payload["payload"],
        created_at=_TIMESTAMP,
        updated_at=_TIMESTAMP,
    )


def _foreign_event(sequence: int) -> Event:
    return _event(
        sequence=sequence,
        event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
        source="example.foreign.source",
        payload={},
    )


def _event(
    *,
    sequence: int,
    event_type: str,
    source: str,
    payload: Mapping[str, object],
    actor_id: str | None = None,
) -> Event:
    return Event(
        sequence=sequence,
        id=f"event-{sequence}",
        event_type=event_type,
        actor_id=actor_id,
        source=source,
        payload=payload,
        created_at=_TIMESTAMP,
    )


def _read_result(event: Event) -> EventReadResult:
    return EventReadResult(
        sequence=event.sequence,
        event_id=event.id,
        event_type=event.event_type,
        created_at=event.created_at,
        event=event,
        error=None,
    )
