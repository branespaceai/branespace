"""Real settings HTTP reads from one selected SQLite/PostgreSQL snapshot."""

import json
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.substrate_inspection.composition import AppSettingRegistryReader
from branespace.app.services.substrate_inspection.settings.queries import list_settings
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
)
from branespace.kernel.domain.substrate.settings import SettingsValidationError
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.settings import SETTINGS_READ_FAILED_REASON
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.substrate_inspection.routes import settings_router
from tests.integration.substrate.restore.native import fixture
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.home import initialized_home

PRIVATE_MARKER = "private-settings-inspection-marker"


def settings_client(home, provider):
    app = FastAPI()
    app.state.services = HttpServices(
        status_service=StaticStatusService(KernelStatus(checks=())),
        setting_registry_reader=AppSettingRegistryReader(app_home=home, storage_provider=provider),
    )
    app.include_router(settings_router)
    return TestClient(app)


class ObservedProvider:
    def __init__(self, delegate, *, snapshot_failure=False, close_failure=False, foreign=None):
        self.delegate = delegate
        self.snapshot_failure = snapshot_failure
        self.close_failure = close_failure
        self.foreign = foreign
        self.readonly_arguments = []

    def __bool__(self):
        return False

    @contextmanager
    def session(self, *, readonly=False):
        self.readonly_arguments.append(readonly)
        with self.delegate.session(readonly=readonly) as session:
            original = session.read_snapshot

            @contextmanager
            def snapshot():
                with original():
                    yield
                    if self.snapshot_failure:
                        raise TransactionRollbackOutcomeUnknownError(PRIVATE_MARKER)

            if self.foreign is not None:
                session.settings_registry = self.foreign
            with patch.object(session, "read_snapshot", snapshot):
                yield session
        if self.close_failure:
            raise OSError(PRIVATE_MARKER)


class SettingCases:
    def insert(self, key, value, *, scope_type="plugin", scope_id="Target", raw=False):
        with self.writer.session() as session, session.transaction():
            session._connection.execute(
                "INSERT INTO settings (scope_type, scope_id, key, value_json) VALUES ("
                + ", ".join([self.placeholder] * 4)
                + ")",
                (scope_type, scope_id, key, value if raw else json.dumps(value)),
            )

    def inspect(self, provider=None, **options):
        return list_settings(
            home=self.absent_home,
            storage_provider=self.provider if provider is None else provider,
            **{"scope_type": "plugin", "scope_id": "Target", **options},
        )

    def assert_unavailable(self, result):
        self.assertEqual(result.database_error, SETTINGS_READ_FAILED_REASON)
        self.assertEqual(result.settings, ())
        self.assertEqual(result.returned_count, 0)
        self.assertNotIn(PRIVATE_MARKER, repr(result))

    def test_actual_http_exact_scope_order_limit_secret_reference_and_reopen(self):
        self.insert("é", "last")
        self.insert("a", {"nested": [1, True, None]})
        self.insert("Z", {"secret_ref": "local:fixture-key"})
        self.insert("0", "wrong case", scope_id="target")
        self.insert("0", "wrong type", scope_type="Plugin")
        # Even a malformed typed document is excluded before generic decoding.
        self.insert(
            PLUGIN_SETTINGS_DOCUMENT_KEY, PRIVATE_MARKER, scope_type=PLUGIN_SETTINGS_SCOPE_TYPE
        )
        for _ in range(2):
            with settings_client(self.absent_home, self.provider) as client:
                response = client.get(
                    "/api/v1/settings",
                    params={"scope_type": "plugin", "scope_id": "Target", "limit": 2},
                )
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertIsNone(body["database_error"])
            self.assertEqual([r["key"] for r in body["settings"]], ["Z", "a"])
            self.assertEqual(body["settings"][0]["value"], {"secret_ref": "local:fixture-key"})
            self.assertNotIn(PRIVATE_MARKER, response.text)
        self.assertEqual([row.key for row in self.inspect().settings], ["Z", "a", "é"])
        self.assertFalse(self.absent_home.exists())

    def test_invalid_row_does_not_disclose_partial_results_or_raw_secret(self):
        self.insert("a", "valid")
        self.insert("api_key", PRIVATE_MARKER)
        self.assert_unavailable(self.inspect())
        self.assertEqual([r.key for r in self.inspect(limit=1).settings], ["a"])

    def test_duplicate_json_object_members_are_rejected(self):
        self.insert("value", '{"a":1,"a":2}', raw=True)
        self.assert_unavailable(self.inspect())

    def test_falsey_explicit_provider_owns_readonly_snapshot(self):
        self.insert("value", "selected")
        observed = ObservedProvider(self.provider)
        result = self.inspect(observed)
        self.assertIsNone(result.database_error)
        self.assertEqual(result.settings[0].value, "selected")
        self.assertEqual(observed.readonly_arguments, [True])
        self.assertFalse(self.absent_home.exists())

    def test_failed_snapshot_or_close_discloses_no_partial_data(self):
        self.insert("value", "selected")
        for faults in ({"snapshot_failure": True}, {"close_failure": True}):
            with self.subTest(faults=faults):
                self.assert_unavailable(self.inspect(ObservedProvider(self.provider, **faults)))

    def test_foreign_participant_and_identity_are_rejected(self):
        self.insert("value", "selected")
        with self.provider.session(readonly=True) as foreign:
            observed = ObservedProvider(self.provider, foreign=foreign.settings_registry)
            self.assert_unavailable(self.inspect(observed))
        self.assert_unavailable(self.inspect(self.foreign_pin()))

    def test_invalid_selector_and_bounds_reject_before_open(self):
        provider = Mock()
        for options in (
            {"scope_type": " plugin"},
            {"scope_id": "Target "},
            {"limit": True},
            {"limit": 0},
            {"limit": 101},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.inspect(provider, **options)
        provider.session.assert_not_called()
        with self.provider.session(readonly=True) as session:
            for limit in (True, 0, 101):
                with self.assertRaises(SettingsValidationError):
                    session.settings_registry.list_for_scope(
                        scope_type="plugin", scope_id="Target", limit=limit
                    )


class SQLiteSelectedSettingsInspectionTests(SettingCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = initialized_home(self.root)
        self.absent_home = self.root / "absent"
        selected = self.enterContext(select_core_storage(self.home))
        self.provider = selected.plugin_configuration_storage()
        self.writer = self.provider

    def foreign_pin(self):
        other = self.root / "foreign"
        initialize_selected_core(other)
        with select_core_storage(other) as selected:
            return replace(self.provider, path=selected.plugin_configuration_storage().path)

    def test_absent_and_unselected_homes_are_not_created_or_adopted(self):
        for home in (self.absent_home, self.root / "bare"):
            if home.name == "bare":
                initialize_database(home)
            with self.assertRaises(CoreStorageUnavailable):
                select_core_storage(home)
        self.assertFalse(self.absent_home.exists())

    def test_managed_service_does_not_mount_broad_settings_inspection(self):
        app = create_managed_asgi_app(endpoint=object(), public_origin="https://managed.example")
        response = TestClient(app, base_url="https://managed.example").get(
            "/api/v1/settings", params={"scope_type": "plugin", "scope_id": "Target"}
        )
        self.assertEqual(response.status_code, 404)


class PostgreSQLSelectedSettingsInspectionTests(SettingCases, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        from branespace.data_layer.postgresql.extensions.composition import (
            PostgreSQLPluginConfigurationProofProvider,
        )

        self.absent_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent"
        self.provider = PostgreSQLPluginConfigurationProofProvider(
            self.runtime, self.identity.store_id
        )
        self.writer = PostgreSQLPluginConfigurationProofProvider(
            self.operator, self.identity.store_id
        )

    def foreign_pin(self):
        return replace(self.provider, expected_store_id=str(uuid4()))
