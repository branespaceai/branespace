"""Existing Settings service and HTTP inspection through selected Core sessions."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from branespace.kernel.domain.substrate.settings import (
    SETTING_EVENT_TYPE,
    SettingsValidationError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.substrate.settings.service import SettingsService
from tests.integration.substrate.persistence import test_runtime_storage as storage
from tests.integration.substrate.settings.test_selected_settings_inspection import settings_client

COORDINATE = dict(scope_type="global", scope_id="owner", key="appearance")


class SelectedSettingsService:
    def service(self, session, *, events=None):
        return SettingsService(
            settings=session.settings_registry,
            events=session.events if events is None else events,
            transactions=session,
        )

    def write(self, value, **coordinate):
        with self.reopen().session() as session:
            return self.service(session).set(
                **(COORDINATE | coordinate), value=value, actor_id="fixture.owner"
            )

    def read(self, **coordinate):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return self.service(session).get(**(COORDINATE | coordinate))

    def history(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(SETTING_EVENT_TYPE,))

    def test_write_update_reopen_and_http_read_keep_one_canonical_history(self):
        self.assertIsNone(self.read())
        first = self.write({"mode": "dark", "nested": [1, True, None]})
        changed = self.write({"mode": "light"})
        self.assertEqual(changed.created_at, first.created_at)
        self.assertEqual(self.read(), changed)
        history = self.history()
        self.assertEqual([e.payload["value"] for e in history], [first.value, changed.value])
        self.assertEqual([e.source for e in history], ["kernel.settings", "kernel.settings"])
        self.assertTrue(all(e.actor_id == "fixture.owner" for e in history))
        with settings_client(self.home, self.reopen()) as client:
            response = client.get(
                "/api/v1/settings", params={"scope_type": "global", "scope_id": "owner"}
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["settings"][0]["value"], {"mode": "light"})
        self.assertEqual(self.history(), history)

    def test_configuration_session_writes_the_same_canonical_setting_history(self):
        with self.configuration_provider().session() as session:
            written = self.service(session).set(
                **COORDINATE, value="configured", actor_id="fixture.owner"
            )
        self.assertEqual(self.read(), written)
        self.assertEqual([event.payload["value"] for event in self.history()], ["configured"])

    def test_case_sensitive_coordinates_and_secret_references_remain_distinct(self):
        self.write({"secret_ref": "local:fixture-key"}, key="api_key")
        self.write("lower", scope_id="owner")
        self.write("upper", scope_id="Owner")
        self.write("other", scope_type="Global")
        self.assertEqual(self.read().value, "lower")
        self.assertEqual(self.read(scope_id="Owner").value, "upper")
        self.assertEqual(self.read(scope_type="Global").value, "other")
        self.assertEqual(self.read(key="api_key").value, {"secret_ref": "local:fixture-key"})

    def test_invalid_values_and_typed_coordinates_create_no_rows_or_events(self):
        for value in (float("nan"), {1: "invalid"}, {"nested": {"password": "synthetic-secret"}}):
            with (
                self.subTest(value_type=type(value).__name__),
                self.assertRaises(SettingsValidationError),
            ):
                self.write(value)
        for scope_type, scope_id, key in (
            ("plugin", "fixture.plugin", "kernel.plugin_settings.document.v1"),
            ("capability_policy", "agent.run", "execution.v1"),
            ("computer.resource.shell_selection", "sha256:" + "a" * 64, "reviewed_shell"),
            ("capability_policy", "computer.execute", "run_delegated.v1"),
            ("app", "response_construction", "selection.v1"),
        ):
            coordinate = dict(scope_type=scope_type, scope_id=scope_id, key=key)
            with self.subTest(coordinate=coordinate):
                with self.assertRaises(SettingsValidationError):
                    self.write({}, **coordinate)
                with self.assertRaises(SettingsValidationError):
                    self.read(**coordinate)
        self.assertIsNone(self.read())
        self.assertEqual(self.history(), ())

    def test_failed_event_publication_rolls_back_the_setting_and_tentative_event(self):
        self.write("original")
        original = self.read()
        history = self.history()
        with self.reopen().session() as session:

            class FailedEvents:
                def append(self, **values):
                    session.events.append(**values)
                    raise RuntimeError("fixture publication failed")

            with self.assertRaisesRegex(RuntimeError, "fixture publication failed"):
                self.service(session, events=FailedEvents()).set(
                    **COORDINATE, value="tentative", actor_id="fixture.owner"
                )
        self.assertEqual(self.read(), original)
        self.assertEqual(self.history(), history)

    def test_concurrent_updates_publish_the_value_of_the_last_committed_event(self):
        barrier = Barrier(2)

        def change(value):
            barrier.wait(timeout=5)
            return self.write(value)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(change, value) for value in ("first", "second")]
            values = [f.result(timeout=15).value for f in futures]
        history = self.history()
        self.assertEqual(set(values), {"first", "second"})
        self.assertEqual(len(history), 2)
        self.assertEqual(self.read().value, history[-1].payload["value"])

    def test_foreign_session_participant_is_rejected_before_any_publication(self):
        with self.reopen().session() as current, self.reopen().session() as other:
            current.settings_registry = other.settings_registry
            with self.assertRaises(TransactionScopeError):
                self.service(current).set(**COORDINATE, value="foreign", actor_id=None)
        self.assertIsNone(self.read())
        self.assertEqual(self.history(), ())


class SQLiteSettingsServiceTests(SelectedSettingsService, unittest.TestCase):
    setUp = storage.SQLiteRuntimeStorageTests.setUp
    reopen = storage.SQLiteRuntimeStorageTests.reopen

    def configuration_provider(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        return select_core_storage(self.home).plugin_configuration_storage()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSettingsServiceTests(SelectedSettingsService, unittest.TestCase):
    setUp = storage.PostgreSQLRuntimeStorageTests.setUp
    reopen = storage.PostgreSQLRuntimeStorageTests.reopen

    def configuration_provider(self):
        from branespace.data_layer.postgresql.extensions.composition import (
            PostgreSQLPluginConfigurationProofProvider,
        )

        return PostgreSQLPluginConfigurationProofProvider(self.destination, self.store_id)
