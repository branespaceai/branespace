"""Seeded sequential preset revisions, defaults and active runs for HTTP tests."""

from __future__ import annotations

from branespace.data_layer.sqlite.agents.sequential_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SequentialAgentRunCompositionPresetRecord,
    sequential_preset_snapshot_payload,
)


def _seed_preset(connection, *, preset_id, document, revision, timestamp):
    """Represent historical setup through a complete canonical fact and projection."""
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

    record = SequentialAgentRunCompositionPresetRecord(
        preset_id=preset_id,
        document=document,
        revision=revision,
        status="active",
        created_at=timestamp,
        updated_at=timestamp,
    )
    with SQLiteUnitOfWork(connection).transaction():
        SQLiteEventStore(connection).append(
            event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
            actor_id=None,
            source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
            payload=sequential_preset_snapshot_payload(record, command_origin="local.cli"),
        )
        return SQLiteSequentialAgentRunCompositionPresetStore(connection).create(
            preset_id=preset_id,
            document=document,
            revision=revision,
            timestamp=timestamp,
        )


def _seed_default(connection, *, preset_id, preset_revision, timestamp):
    """A retained historical default fact; current commands refuse creating one."""
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
    from branespace.kernel.domain.agents.presets.composition_presets import (
        AgentRunCompositionPresetDefault,
    )
    from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
        sequential_preset_default_set_payload,
        sequential_preset_family,
    )

    store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
    with SQLiteUnitOfWork(connection).transaction():
        record = store.get(preset_id)
        default = AgentRunCompositionPresetDefault(preset_id, preset_revision, timestamp)
        SQLiteEventStore(connection).append(
            event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
            source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
            actor_id=None,
            payload=sequential_preset_default_set_payload(
                default,
                command_origin="local.cli",
                family=sequential_preset_family(record.document),
            ),
        )
        return store.set_default(
            preset_id=preset_id, preset_revision=preset_revision, timestamp=timestamp
        )


def _seed_busy_revision(home, preset_id):
    from dataclasses import asdict
    from datetime import UTC, datetime
    from uuid import uuid4

    from branespace.app.runtime.storage.selection import select_core_storage
    from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
    from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
        sequential_preset_execution_profile,
    )
    from branespace.kernel.domain.agents.sessions.session_run_limits import (
        accepted_turn_event_payload,
    )
    from branespace.kernel.domain.agents.sessions.session_turns import (
        AGENT_SESSION_TURN_EVENT_SOURCE,
        AgentSessionTurnRecord,
        AgentSessionTurnSelection,
    )
    from branespace.kernel.services.branes.service import BraneRegistryService

    with select_core_storage(home) as selected:
        provider = selected.conversation_storage()
        conversation_id = create_session(
            app_home=home,
            storage_provider=provider,
            clock=lambda: datetime(2026, 10, 6, 12, tzinfo=UTC),
            authority_scope="preset-revision-fixture",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
        ).session.session_id
        with provider.session() as session, session.transaction() as scope:
            preset = session.sequential_presets.get(preset_id)
            doc = preset.document
            graph = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session,
            )
            ids = (conversation_id,) + tuple(
                graph.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=kind,
                    actor_id="local.node.operator",
                ).id
                for kind in ("core.conversation.turn", "core.message")
            )
            selection = AgentSessionTurnSelection(
                preset.preset_id,
                preset.revision,
                doc.display_name,
                doc.agent_provider_id,
                doc.agent_provider_plugin_id,
                doc.model_provider_id,
                doc.model_provider_plugin_id,
                doc.model_id,
            )
            profile = sequential_preset_execution_profile(doc)
            common = dict(
                turn_id=ids[1],
                conversation_id=ids[0],
                submitted_message_id=ids[2],
                submitted_content_object_id="a" * 64,
                command_origin="local.http",
                execution_profile=profile,
                web_presenter_session_id=str(uuid4()),
            )
            payload = {
                **common,
                **{k: v for k, v in asdict(selection).items() if k != "preset_display_name"},
            }
            event = session.events.append(
                event_type="kernel.conversation.turn.accepted",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=accepted_turn_event_payload(payload),
            )
            record = AgentSessionTurnRecord(
                **common,
                selection=selection,
                state="queued",
                revision=1,
                accepted_event_id=event.id,
                accepted_event_sequence=event.sequence,
                latest_event_id=event.id,
                latest_event_sequence=event.sequence,
                reason_code="accepted",
                reason="Synthetic queued fixture.",
                created_at="2026-10-06T12:00:00.000Z",
                updated_at="2026-10-06T12:00:00.000Z",
            )
            return session.turns.insert_queued(record)


def _cancel_busy_revision(home, record):
    from branespace.app.runtime.storage.selection import select_core_storage
    from branespace.kernel.domain.agents.sessions.session_turns import (
        AGENT_SESSION_TURN_EVENT_SOURCE,
        turn_event_payload,
    )

    with (
        select_core_storage(home) as selected,
        selected.conversation_storage().session() as session,
        session.transaction(),
    ):
        event = session.events.append(
            event_type="kernel.conversation.turn.cancelled",
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=turn_event_payload(
                {
                    "turn_id": record.turn_id,
                    "conversation_id": record.conversation_id,
                    "previous_revision": record.revision,
                    "reason_code": "operator_cancelled",
                }
            ),
        )
        return session.turns.mark_cancelled(
            turn_id=record.turn_id,
            expected_revision=record.revision,
            expected_state=record.state,
            event_id=event.id,
            event_sequence=event.sequence,
            timestamp="2026-10-06T12:00:01.000Z",
        )
