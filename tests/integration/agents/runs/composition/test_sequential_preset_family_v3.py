from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetResult,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
)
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
    SequentialAgentRunCompositionPresetDocumentV4,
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


class SequentialAgentRunCompositionPresetFamilyV3Tests(unittest.TestCase):
    def test_nondefault_v2_cannot_transition_to_v3(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                original = _seed_preset(
                    connection,
                    preset_id=PRESET_ID,
                    document=SequentialAgentRunCompositionPresetDocumentV2(
                        **_document_values("Historical nondefault v2")
                    ),
                    revision="rev_33333333333333333333333333333333",
                    timestamp="2026-08-30T08:00:00.000Z",
                )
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
                        timestamp="2026-08-30T08:01:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )
                self.assertEqual(store.get(PRESET_ID), original)
                self.assertEqual(events.list_events(), before_events)

    def test_v1_cannot_transition_to_v3(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                original = _seed_preset(
                    connection,
                    preset_id=PRESET_ID,
                    document=SequentialAgentRunCompositionPresetDocument(
                        **{
                            key: value
                            for key, value in _document_values("Generic v1").items()
                            if not key.startswith(("image_generation_", "web_search_"))
                        }
                    ),
                    revision="rev_33333333333333333333333333333333",
                    timestamp="2026-08-30T09:00:00.000Z",
                )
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
                        timestamp="2026-08-30T09:01:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )
                self.assertEqual(store.get(PRESET_ID), original)
                self.assertEqual(events.list_events(), before_events)

    def test_v2_default_cannot_transition_to_historical_v3(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            created, original_default = _seed_historical_v2_default(
                app_home,
                revision="rev_33333333333333333333333333333333",
                created_at="2026-08-30T10:00:00.000Z",
                default_set_at="2026-08-30T10:01:00.000Z",
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection)
                before_events = events.list_events()
                service = SequentialAgentRunCompositionPresetService(
                    presets=SQLiteSequentialAgentRunCompositionPresetStore(connection),
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                    revision_factory=lambda: "rev_44444444444444444444444444444444",
                )
                with self.assertRaisesRegex(
                    SequentialAgentRunCompositionPresetRevisionConflict,
                    "requires an exact successor",
                ):
                    service.replace_family(
                        preset_id=PRESET_ID,
                        expected_revision=created.revision,
                        document=SequentialAgentRunCompositionPresetDocumentV3(
                            **_document_values("Forbidden historical v3")
                        ),
                        timestamp="2026-08-30T10:02:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )
                stored_events = events.list_events()

            reread = get_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
            )
            listing = list_sequential_agent_run_composition_presets(home=app_home)

            self.assertEqual(reread, created)
            self.assertEqual(listing.presets, (created,))
            self.assertIsNotNone(original_default)
            self.assertIsNotNone(listing.default)
            self.assertEqual(
                listing.default.preset_id,
                original_default.preset_id,
            )
            self.assertEqual(
                listing.default.preset_revision,
                original_default.preset_revision,
            )
            self.assertEqual(stored_events, before_events)

    def test_v3_default_cannot_transition_to_historical_v4(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                created = _seed_preset(
                    connection,
                    preset_id=PRESET_ID,
                    document=SequentialAgentRunCompositionPresetDocumentV3(
                        **_document_values("Historical v3")
                    ),
                    revision="rev_33333333333333333333333333333333",
                    timestamp="2026-08-30T11:00:00.000Z",
                )
                _seed_default(
                    connection,
                    preset_id=PRESET_ID,
                    preset_revision=created.revision,
                    timestamp="2026-08-30T11:01:00.000Z",
                )
                before_record = store.get(PRESET_ID)
                before_default = store.get_default()
                events = SQLiteEventStore(connection)
                before_events = events.list_events()
                service = SequentialAgentRunCompositionPresetService(
                    presets=_FailingDefaultStore(connection),
                    revision_use=SQLiteAgentSessionTurnStore(connection),
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                    revision_factory=lambda: "rev_44444444444444444444444444444444",
                )

                with self.assertRaisesRegex(
                    SequentialAgentRunCompositionPresetRevisionConflict,
                    "requires an exact successor",
                ):
                    service.replace_family(
                        preset_id=PRESET_ID,
                        expected_revision=created.revision,
                        document=SequentialAgentRunCompositionPresetDocumentV4(
                            **_document_values("Forbidden historical v4")
                        ),
                        timestamp="2026-08-30T11:02:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )

                self.assertEqual(store.get(PRESET_ID), before_record)
                self.assertEqual(store.get_default(), before_default)
                self.assertEqual(events.list_events(), before_events)

    def test_v5_default_replace_refresh_failure_rolls_back_projection_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                original = _seed_preset(
                    connection,
                    preset_id=PRESET_ID,
                    document=_v5_document("Current v5"),
                    revision="rev_33333333333333333333333333333333",
                    timestamp="2026-09-05T08:00:00.000Z",
                )
                _seed_default(
                    connection,
                    preset_id=PRESET_ID,
                    preset_revision=original.revision,
                    timestamp="2026-09-05T08:01:00.000Z",
                )
                before_default = store.get_default()
                events = SQLiteEventStore(connection)
                before_events = events.list_events()
                service = SequentialAgentRunCompositionPresetService(
                    presets=_FailingDefaultStore(connection),
                    revision_use=SQLiteAgentSessionTurnStore(connection),
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                    revision_factory=lambda: "rev_44444444444444444444444444444444",
                )

                with self.assertRaisesRegex(RuntimeError, "injected default failure"):
                    service.replace(
                        preset_id=PRESET_ID,
                        expected_revision=original.revision,
                        document=_v5_document("Updated v5"),
                        timestamp="2026-09-05T08:02:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )

                self.assertEqual(store.get(PRESET_ID), original)
                self.assertEqual(store.get_default(), before_default)
                self.assertEqual(events.list_events(), before_events)

    def test_v5_exact_no_op_rejects_a_stale_same_profile_default_pointer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                original = _seed_preset(
                    connection,
                    preset_id=PRESET_ID,
                    document=_v5_document("Current v5"),
                    revision="rev_33333333333333333333333333333333",
                    timestamp="2026-09-05T09:00:00.000Z",
                )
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


class _FailingDefaultStore(SQLiteSequentialAgentRunCompositionPresetStore):
    def set_default(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        timestamp: str,
    ) -> AgentRunCompositionPresetDefault:
        del preset_id, preset_revision, timestamp
        raise RuntimeError("injected default failure")


def _initialized_home(root: Path) -> Path:
    return initialized_home(root)


def _seed_historical_v2_default(
    app_home: Path,
    *,
    revision: str,
    created_at: str,
    default_set_at: str,
) -> tuple[SequentialAgentRunCompositionPresetResult, AgentRunCompositionPresetDefault]:
    with closing(connect_database(database_path(app_home))) as connection:
        _seed_preset(
            connection,
            preset_id=PRESET_ID,
            document=SequentialAgentRunCompositionPresetDocumentV2(
                **_document_values("Fixture preset v2")
            ),
            revision=revision,
            timestamp=created_at,
        )
        default = _seed_default(
            connection,
            preset_id=PRESET_ID,
            preset_revision=revision,
            timestamp=default_set_at,
        )
    return (
        get_sequential_agent_run_composition_preset(
            home=app_home,
            preset_id=PRESET_ID,
        ),
        default,
    )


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
