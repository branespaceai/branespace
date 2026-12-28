from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.extensions.plugin_runtime.composition import (
    AppPluginRuntimeObservationRecorder,
)
from branespace.app.services.extensions.runtime import (
    APP_LIFECYCLE_READY_SIGNAL,
    RuntimeRegistrationContext,
    record_plugin_runtime_observation,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from tests.support.conversations.selected import (
    PostgreSQLProvenanceFixture,
    SQLiteProvenanceFixture,
)
from tests.support.substrate.home import initialized_home


@contextmanager
def observation_storage():
    with tempfile.TemporaryDirectory() as tmpdir:
        home = initialized_home(tmpdir)
        with select_core_storage(home) as selected:
            provider = selected.conversation_storage()
            with provider.session(readonly=True) as session, session.read_snapshot():
                history = session.history.require_current(None)
                before = session.events.list_events()
            yield home, {"storage_provider": provider, "expected_history": history}, before


class SelectedRuntimeRecordingContract:
    @staticmethod
    def record(recorder):
        return recorder.record_observation(
            plugin_id="ai.branespace.fixture.observer",
            hook_id="startup",
            signal_name="app.lifecycle.ready",
            kind="ready",
            data={"detail": "prepared"},
        )

    @staticmethod
    def events(provider):
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def test_observation_preserves_abort_and_unknown_acknowledgement_without_retry(self):
        selected = self.enterContext(select_core_storage(self.home))
        provider = selected.conversation_storage()
        for uncertain in (False, True):
            with self.subTest(uncertain=uncertain):
                before, writes = self.events(provider), []

                @contextmanager
                def faulted_session(*, readonly=False, unknown=uncertain, attempts=writes):
                    with provider.session(readonly=readonly) as storage:
                        if not readonly:
                            attempts.append(True)
                            append = storage.events.append

                            def append_then_fail(**values):
                                append(**values)
                                raise LookupError("synthetic observation failure")

                            if not unknown:
                                storage.events.append = append_then_fail
                        yield storage
                        if not readonly and unknown:
                            raise TransactionCommitOutcomeUnknownError(
                                "synthetic lost acknowledgement"
                            )

                recorder = AppPluginRuntimeObservationRecorder(
                    storage_provider=SimpleNamespace(session=faulted_session)
                )
                expected = TransactionCommitOutcomeUnknownError if uncertain else LookupError
                with self.assertRaises(expected):
                    self.record(recorder)
                after = self.events(provider)
                self.assertEqual(writes, [True])
                self.assertEqual(after[: len(before)], before)
                self.assertEqual(len(after), len(before) + int(uncertain))

    def observer_source(self):
        from tests.support.extensions.runtime_artifacts import PLUGIN_ID, write_plugin_release
        from tests.support.plugins.lifecycle import install_enable_activate_once

        root = self.root / "observer-plugins"
        write_plugin_release(
            root,
            version="0.1.0",
            declared_paths=("runtime.py",),
            artifact_contents={
                "runtime.py": b"""\
async def on_ready(context):
    context.record_observation(kind='ready', data={'detail': 'native startup proof'})

def register(context):
    context.register_app_lifecycle_hook(
        hook_id='startup', signal_name='app.lifecycle.ready', handler=on_ready,
    )
"""
            },
        )
        install_enable_activate_once(self.home, PLUGIN_ID, root)
        return root

    def test_assembled_server_hook_records_in_selected_history_and_reopens(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.application import main
        from tests.support.extensions.runtime_artifacts import PLUGIN_ID

        root = self.observer_source()
        for count in (1, 2):
            with patch.object(
                main, "_generate_http_command_authority_secret", return_value="runtime-proof"
            ):
                app = main.create_server_app(app_home=self.home, plugin_source_roots=(root,))
            with TestClient(app, headers={"Authorization": "Bearer runtime-proof"}) as client:
                response = client.get("/api/v1/plugins/runtime")
                self.assertEqual(response.status_code, 200, response.text)
                delivery = response.json()["app_lifecycle_ready_delivery"]
                self.assertEqual(delivery["delivered_count"], 1, delivery)
                self.assertEqual(delivery["failed_count"], 0, delivery)
            with (
                select_core_storage(self.home) as selected,
                selected.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                events = session.events.list_events_by_type(
                    event_types=("kernel.plugin.runtime.observation.recorded",)
                )
            self.assertEqual(len(events), count)
            self.assertEqual(events[-1].actor_id, PLUGIN_ID)
            self.assertEqual(events[-1].source, "kernel.plugins.runtime")
            self.assertEqual(
                events[-1].payload,
                {
                    "plugin_id": PLUGIN_ID,
                    "hook_id": "startup",
                    "signal_name": "app.lifecycle.ready",
                    "kind": "ready",
                    "data": {"detail": "native startup proof"},
                },
            )


class SQLiteSelectedRuntimeRecordingTests(
    SelectedRuntimeRecordingContract, SQLiteProvenanceFixture
):
    pass


class PostgreSQLSelectedRuntimeRecordingTests(
    SelectedRuntimeRecordingContract, PostgreSQLProvenanceFixture
):
    pass


def register_chat_handler(context: RuntimeRegistrationContext, handler) -> None:
    context.provide_capability(
        provider_id="openai.gpt_4o.chat",
        capability_name="model.chat.infer",
        risk_class="medium",
        handler=handler,
    )


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_entrypoint_imports_use_process_local_lock(self) -> None:
        import threading

        from branespace.app.services.extensions.runtime.loading import commands

        self.assertIsInstance(commands._PLUGIN_RUNTIME_IMPORT_LOCK, type(threading.RLock()))

    def test_runtime_registration_context_does_not_expose_observation_recording(self) -> None:
        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.observer")

        self.assertFalse(hasattr(context, "record_observation"))

    def test_registration_context_rejects_duplicate_app_lifecycle_hook_ids(self) -> None:
        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        context.register_app_lifecycle_hook(
            hook_id="startup",
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
        )

        with self.assertRaises(ValueError):
            context.register_app_lifecycle_hook(
                hook_id="startup",
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
            )

        self.assertEqual(len(context.app_lifecycle_hook_descriptors), 1)

    def test_record_plugin_runtime_observation_rejects_padded_kind(self) -> None:
        self._assert_rejected_observation(kind=" ready ", data={})

    def _assert_rejected_observation(self, *, kind, data) -> None:
        with observation_storage() as (app_home, options, before):
            with self.assertRaises(ValueError):
                record_plugin_runtime_observation(
                    **options,
                    plugin_id="ai.branespace.fixture.observer",
                    hook_id="startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    kind=kind,
                    data=data,
                )

            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), before)
