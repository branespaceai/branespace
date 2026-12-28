from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.agents.sequential_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV5,
    sequential_preset_default_set_payload,
    sequential_preset_family,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.runs.composition.sequential_revision_fixtures import (
    _seed_default,
    _seed_preset,
)
from tests.support.substrate.home import initialized_home

PRESET_ID = "preset_33333333333333333333333333333333"
COMPUTER_RESOURCE = "00000000-0000-4000-8000-000000000001"
ACTOR_ID = "local.node.operator"


@contextmanager
def _seeded_preset(document, *, timestamp: str, default_at: str | None = None):
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        with closing(connect_database(database_path(app_home))) as connection:
            store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
            original = _seed_preset(
                connection,
                preset_id=PRESET_ID,
                document=document,
                revision="rev_33333333333333333333333333333333",
                timestamp=timestamp,
            )
            if default_at is not None:
                _seed_default(
                    connection,
                    preset_id=PRESET_ID,
                    preset_revision=original.revision,
                    timestamp=default_at,
                )
            yield connection, store, original


class SequentialAgentRunCompositionPresetFamilyV3Tests(unittest.TestCase):
    def test_nondefault_v2_cannot_transition_to_v3(self) -> None:
        with _seeded_preset(
            SequentialAgentRunCompositionPresetDocumentV2(
                **_document_values("Historical nondefault v2")
            ),
            timestamp="2026-08-30T08:00:00.000Z",
        ) as (connection, store, original):
            self.assert_v3_transition_rejected(
                connection, store, original, timestamp="2026-08-30T08:01:00.000Z"
            )

    def test_v1_cannot_transition_to_v3(self) -> None:
        with _seeded_preset(
            SequentialAgentRunCompositionPresetDocument(
                **{
                    key: value
                    for key, value in _document_values("Generic v1").items()
                    if not key.startswith(("image_generation_", "web_search_"))
                }
            ),
            timestamp="2026-08-30T09:00:00.000Z",
        ) as (connection, store, original):
            self.assert_v3_transition_rejected(
                connection, store, original, timestamp="2026-08-30T09:01:00.000Z"
            )

    def assert_v3_transition_rejected(self, connection, store, original, *, timestamp: str) -> None:
        events = SQLiteEventStore(connection)
        before_events = events.list_events()
        service = SequentialAgentRunCompositionPresetService(
            presets=store,
            events=events,
            transactions=SQLiteUnitOfWork(connection),
        )
        with self.assertRaisesRegex(
            SequentialAgentRunCompositionPresetRevisionConflict,
            "requires an exact successor",
        ):
            service.replace_family(
                preset_id=PRESET_ID,
                expected_revision=original.revision,
                document=SequentialAgentRunCompositionPresetDocumentV3(
                    **_document_values("Forbidden v3")
                ),
                timestamp=timestamp,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
            )
        self.assertEqual(store.get(PRESET_ID), original)
        self.assertEqual(events.list_events(), before_events)

    def test_v5_exact_no_op_rejects_a_stale_same_profile_default_pointer(self) -> None:
        with _seeded_preset(
            _v5_document("Current v5"),
            timestamp="2026-09-05T09:00:00.000Z",
        ) as (connection, store, original):
            stale_revision = "rev_22222222222222222222222222222222"
            stale_default = AgentRunCompositionPresetDefault(
                PRESET_ID,
                stale_revision,
                "2026-09-05T09:01:00.000Z",
            )
            events = SQLiteEventStore(connection)
            with SQLiteUnitOfWork(connection).transaction():
                events.append(
                    event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    actor_id=None,
                    payload=sequential_preset_default_set_payload(
                        stale_default,
                        command_origin="local.cli",
                        family=sequential_preset_family(original.document),
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO agent_run_sequential_composition_preset_default (
                        singleton, preset_id, preset_revision, set_at
                    )
                    VALUES (1, ?, ?, ?)
                    """,
                    (PRESET_ID, stale_revision, stale_default.set_at),
                )
            before_events = events.list_events()
            service = SequentialAgentRunCompositionPresetService(
                presets=store,
                revision_use=SQLiteAgentSessionTurnStore(connection),
                events=events,
                transactions=SQLiteUnitOfWork(connection),
            )

            with self.assertRaisesRegex(
                SequentialAgentRunCompositionPresetRevisionConflict,
                "default revision changed",
            ):
                service.replace(
                    preset_id=PRESET_ID,
                    expected_revision=original.revision,
                    document=original.document,
                    timestamp="2026-09-05T09:02:00.000Z",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id=ACTOR_ID,
                )

            self.assertEqual(store.get(PRESET_ID), original)
            self.assertEqual(
                store.get_default().preset_revision,
                stale_revision,
            )
            self.assertEqual(events.list_events(), before_events)


def _document_values(display_name: str) -> dict[str, str | None]:
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": "gpt-5.6-terra",
        "memory_mode": "disabled",
        "memory_plugin_id": None,
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "computer_resource_reference": COMPUTER_RESOURCE,
        "image_generation_provider_id": ("ai.branespace.provider.openai.image_generation"),
        "image_generation_provider_plugin_id": "ai.branespace.provider.openai",
        "image_generation_model_id": "gpt-image-1",
        "web_search_provider_id": "ai.branespace.provider.openai.web_search",
        "web_search_provider_plugin_id": "ai.branespace.provider.openai",
        "web_search_model_id": "gpt-5.6-terra",
    }


def _v5_document(display_name: str) -> SequentialAgentRunCompositionPresetDocumentV5:
    values = _document_values(display_name)
    values.pop("computer_resource_reference")
    return SequentialAgentRunCompositionPresetDocumentV5(
        **values,
        computer_selection_id=ComputerSelectionId("sha256:" + "1" * 64),
    )


if __name__ == "__main__":
    unittest.main()
