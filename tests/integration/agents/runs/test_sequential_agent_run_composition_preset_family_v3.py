from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetResult,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.composition_presets import (
    AgentRunCompositionPresetDefault,
)
from branespace.kernel.domain.agents.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV3,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
    SequentialAgentRunCompositionPresetService,
)

PRESET_ID = "preset_33333333333333333333333333333333"
COMPUTER_RESOURCE = "00000000-0000-4000-8000-000000000001"
ACTOR_ID = "local.node.operator"


class SequentialAgentRunCompositionPresetFamilyV3Tests(unittest.TestCase):
    def test_nondefault_v2_cannot_transition_to_v3(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                original = store.create(
                    preset_id=PRESET_ID,
                    document=SequentialAgentRunCompositionPresetDocumentV2(
                        **_document_values("Historical nondefault v2")
                    ),
                    revision="rev_33333333333333333333333333333333",
                    timestamp="2026-08-30T08:00:00.000Z",
                )
                connection.commit()
                events = SQLiteEventStore(connection)
                service = SequentialAgentRunCompositionPresetService(
                    presets=store,
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                )
                with self.assertRaisesRegex(
                    SequentialAgentRunCompositionPresetRevisionConflict,
                    "exact current default",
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
                self.assertEqual(events.list_events(), ())

    def test_v1_cannot_transition_to_v3(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                original = store.create(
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
                connection.commit()
                events = SQLiteEventStore(connection)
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
                self.assertEqual(events.list_events(), ())

    def test_v2_default_is_cas_replaced_by_v3_with_canonical_events(self) -> None:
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
                service = SequentialAgentRunCompositionPresetService(
                    presets=SQLiteSequentialAgentRunCompositionPresetStore(connection),
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                    revision_factory=lambda: "rev_44444444444444444444444444444444",
                )
                replaced_record = service.replace_family(
                    preset_id=PRESET_ID,
                    expected_revision=created.revision,
                    document=SequentialAgentRunCompositionPresetDocumentV3(
                        **_document_values("Fixture preset v3")
                    ),
                    timestamp="2026-08-30T10:02:00.000Z",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id=ACTOR_ID,
                ).record
                with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
                    service.replace_family(
                        preset_id=PRESET_ID,
                        expected_revision=created.revision,
                        document=SequentialAgentRunCompositionPresetDocumentV3(
                            **_document_values("Stale replacement")
                        ),
                        timestamp="2026-08-30T10:03:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )
                stored_events = events.list_events()

            replaced = get_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
            )
            listing = list_sequential_agent_run_composition_presets(home=app_home)

            self.assertEqual(
                created.family,
                "agent.run.composition_preset.sequential_trusted_host.v2",
            )
            self.assertEqual(
                created.execution_profile,
                "agent.run.sequential.conversation_tools_trusted_host.v3",
            )
            self.assertEqual(replaced.preset_id, created.preset_id)
            self.assertEqual(replaced.revision, replaced_record.revision)
            self.assertEqual(replaced.created_at, created.created_at)
            self.assertNotEqual(replaced.revision, created.revision)
            self.assertEqual(
                replaced.family,
                "agent.run.composition_preset.sequential_trusted_host.v3",
            )
            self.assertEqual(
                replaced.execution_profile,
                "agent.run.sequential.conversation_tools_trusted_host.v4",
            )
            self.assertEqual(listing.presets, (replaced,))
            self.assertIsNotNone(original_default)
            self.assertEqual(original_default.preset_revision, created.revision)
            self.assertIsNotNone(listing.default)
            self.assertEqual(listing.default.preset_id, PRESET_ID)
            self.assertEqual(listing.default.preset_revision, replaced.revision)
            self.assertEqual(listing.default.set_at, "2026-08-30T10:02:00.000Z")

            self.assertEqual(
                tuple(event.event_type for event in stored_events),
                (
                    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                ),
            )
            replacement_event, default_event = stored_events[-2:]
            self.assertEqual(replacement_event.payload["preset_id"], PRESET_ID)
            self.assertEqual(replacement_event.payload["revision"], replaced.revision)
            self.assertEqual(replacement_event.payload["family"], replaced.family)
            self.assertEqual(
                replacement_event.payload["execution_profile"],
                replaced.execution_profile,
            )
            self.assertEqual(default_event.payload["preset_id"], PRESET_ID)
            self.assertEqual(default_event.payload["preset_revision"], replaced.revision)
            self.assertEqual(default_event.payload["family"], replaced.family)
            self.assertEqual(
                {replacement_event.actor_id, default_event.actor_id},
                {ACTOR_ID},
            )
            self.assertEqual(
                {
                    replacement_event.payload["command_origin"],
                    default_event.payload["command_origin"],
                },
                {LOCAL_CLI_COMMAND_ORIGIN},
            )

            self.assertEqual(
                get_sequential_agent_run_composition_preset(
                    home=app_home,
                    preset_id=PRESET_ID,
                ),
                replaced,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), stored_events)

    def test_default_refresh_failure_rolls_back_family_projection_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            created, _ = _seed_historical_v2_default(
                app_home,
                revision="rev_33333333333333333333333333333333",
                created_at="2026-08-30T11:00:00.000Z",
                default_set_at="2026-08-30T11:01:00.000Z",
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                before_record = store.get(PRESET_ID)
                before_default = store.get_default()
                events = SQLiteEventStore(connection)
                before_events = events.list_events()
                service = SequentialAgentRunCompositionPresetService(
                    presets=_FailingDefaultStore(connection),
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                    revision_factory=lambda: "rev_44444444444444444444444444444444",
                )

                with self.assertRaisesRegex(RuntimeError, "injected default failure"):
                    service.replace_family(
                        preset_id=PRESET_ID,
                        expected_revision=created.revision,
                        document=SequentialAgentRunCompositionPresetDocumentV3(
                            **_document_values("Fixture preset v3")
                        ),
                        timestamp="2026-08-30T11:02:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )

                self.assertEqual(store.get(PRESET_ID), before_record)
                self.assertEqual(store.get_default(), before_default)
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
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def _seed_historical_v2_default(
    app_home: Path,
    *,
    revision: str,
    created_at: str,
    default_set_at: str,
) -> tuple[SequentialAgentRunCompositionPresetResult, AgentRunCompositionPresetDefault]:
    with closing(connect_database(database_path(app_home))) as connection:
        store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
        store.create(
            preset_id=PRESET_ID,
            document=SequentialAgentRunCompositionPresetDocumentV2(
                **_document_values("Fixture preset v2")
            ),
            revision=revision,
            timestamp=created_at,
        )
        default = store.set_default(
            preset_id=PRESET_ID,
            preset_revision=revision,
            timestamp=default_set_at,
        )
        connection.commit()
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


if __name__ == "__main__":
    unittest.main()
