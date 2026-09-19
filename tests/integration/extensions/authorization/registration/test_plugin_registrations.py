"""Real administrative activation of an inert owning-plugin OAuth registration."""

from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import (
    PluginActivationCommandError,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.authorizations.registration.plugins import (
    PluginRegistrationUnavailable,
    current_registration_manifest,
    registration_from_declaration,
    validate_plugin_registration_declarations,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registrations import (
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_PUBLISHED_EVENT,
)
from tests.contract.authorization.registrations.test_client_registrations import declaration_payload
from tests.contract.extensions.catalogs.manifests.test_plugin_connection_types_manifest import (
    manifest_data,
    valid_connection_type,
)


def fixture_manifest():
    connection_type = valid_connection_type()
    connection_type["secret_requirements"] = {}
    connection_type["settings_schema"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"endpoint_url": {"type": "string", "maxLength": 2048}},
        "required": ["endpoint_url"],
    }
    data = manifest_data(connection_types=[connection_type])
    data["entrypoints"] = {}
    manifest = PluginManifest.from_mapping(data)
    declaration = {
        **declaration_payload(),
        "declaring_plugin_id": manifest.id,
        "release_coordinate": manifest.version,
        "connection_type_id": connection_type["id"],
        "connection_type_declaration_digest": connection_type_digest(manifest.connection_types[0]),
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "callback_uri": "http://127.0.0.1:8181/api/v1/oauth/callback",
    }
    data["connection_authorization_declarations"] = [declaration]
    return data


class PluginRegistrationActivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-inert-oauth-registration-")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.base = cls.root / "base"
        initialize_database(cls.base)

    def setUp(self):
        self.home = self.root / str(uuid4())
        path = database_path(self.home)
        path.parent.mkdir(parents=True)
        shutil.copyfile(database_path(self.base), path)
        self.source = self.home / "sources" / "fixture"
        self.source.mkdir(parents=True)
        self.path = self.source / "plugin.json"
        self.data = fixture_manifest()
        self.write()
        self.args = {
            "home": self.home,
            "plugin_id": self.data["id"],
            "plugin_source_roots": (self.source.parent,),
            "command_origin": "local.cli",
        }

    def write(self):
        self.path.write_text(json.dumps(self.data))

    def store(self, database):
        return SQLiteAuthorizationRegistrationStore(
            database,
            transactions=SQLiteUnitOfWork(database),
            require_origin_current=lambda *_: self.fail("inspection cannot admit registration"),
        )

    def expected(self):
        manifest = PluginManifest.from_mapping(self.data)
        (declaration,) = validate_plugin_registration_declarations(manifest)
        return registration_from_declaration(manifest, declaration, str(uuid4()))

    def install(self):
        install_plugin(**self.args)
        enable_plugin(**self.args)

    def test_discovery_is_inert_and_activation_publishes_once_without_runtime_or_network(self):
        expected = self.expected()
        discovery = discover_source_plugins((self.source.parent,))
        self.assertEqual(len(discovery.records), 1)
        self.assertEqual(discovery.records[0].manifest.entrypoints, {})
        with closing(connect_existing_database(database_path(self.home))) as database:
            self.assertIsNone(self.store(database).get_current(expected.payload["slot_digest"]))
        self.install()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")),
            patch(
                "branespace.app.services.extensions.runtime.load_plugin_runtime_providers",
                side_effect=AssertionError("unexpected runtime loading"),
            ),
        ):
            first = activate_plugin(**self.args)
            self.assertTrue(first.activated)
            with closing(connect_existing_database(database_path(self.home))) as database:
                before = self.store(database).get_current(expected.payload["slot_digest"])
            second = activate_plugin(**self.args)
        self.assertTrue(second.already_activated)
        with closing(connect_existing_database(database_path(self.home))) as database:
            store = self.store(database)
            self.assertEqual(store.get_current(expected.payload["slot_digest"]), before)
            self.assertEqual(store.get_slot(expected.payload["slot_digest"]).revision, 1)
            events = SQLiteEventStore(database).list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    REGISTRATION_PUBLISHED_EVENT,
                )
            )
            self.assertEqual(
                [item.event_type for item in events],
                [
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    REGISTRATION_PUBLISHED_EVENT,
                ],
            )
        disable_plugin(**self.args)
        with closing(connect_existing_database(database_path(self.home))) as database:
            with self.assertRaises(PluginRegistrationUnavailable):
                current_registration_manifest(
                    database=database,
                    plugin_source_roots=(self.source.parent,),
                    plugin_id=self.data["id"],
                )
            self.assertEqual(
                self.store(database).get_current(expected.payload["slot_digest"]), before
            )

    def test_invalid_owner_release_type_profile_callback_and_endpoint_never_activate(self):
        self.install()
        good = copy.deepcopy(self.data)
        for changes in (
            {"declaring_plugin_id": "fixture.other"},
            {"release_coordinate": "99.0.0"},
            {"connection_type_declaration_digest": "sha256:" + "f" * 64},
            {"authorization_profile_digest": "sha256:" + "f" * 64},
            {"callback_uri": "http://127.0.0.1:8181/other"},
            {"endpoint_setting_field": "other"},
            {"private_client_secret": "synthetic-forbidden"},
        ):
            with self.subTest(changes=tuple(changes)):
                self.data = copy.deepcopy(good)
                self.data["connection_authorization_declarations"][0].update(changes)
                self.write()
                with self.assertRaisesRegex(
                    PluginActivationCommandError, "plugin_registration_unavailable"
                ):
                    activate_plugin(**self.args)
        with closing(connect_existing_database(database_path(self.home))) as database:
            self.assertEqual(
                SQLiteEventStore(database).list_events_by_type(
                    event_types=(
                        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        REGISTRATION_PUBLISHED_EVENT,
                    )
                ),
                (),
            )

    def test_retirement_is_not_revived_and_failed_publication_can_be_completed_explicitly(self):
        self.install()
        with (
            patch(
                "branespace.app.services.governance.authorizations.registration.plugins.SQLiteAuthorizationRegistrationStore.publish",
                side_effect=PluginRegistrationUnavailable,
            ),
            self.assertRaises(PluginActivationCommandError),
        ):
            activate_plugin(**self.args)
        self.assertTrue(activate_plugin(**self.args).already_activated)
        expected = self.expected()
        with closing(connect_existing_database(database_path(self.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteAuthorizationRegistrationStore(
                database,
                transactions=transactions,
                require_origin_current=lambda *_: None,
            )
            slot = store.get_slot(expected.payload["slot_digest"])
            with transactions.transaction() as scope:
                retired = store.retire(scope=scope, expected=slot, actor_id="local.node.operator")
        with self.assertRaises(PluginActivationCommandError):
            activate_plugin(**self.args)
        with closing(connect_existing_database(database_path(self.home))) as database:
            self.assertEqual(self.store(database).get_slot(retired.slot_digest), retired)


class InertRegistrationManifestTests(unittest.TestCase):
    def test_optional_field_preserves_legacy_digest_and_seals_declaration_outside_type(self):
        data = fixture_manifest()
        nonempty = PluginManifest.from_mapping(data)
        declaration = validate_plugin_registration_declarations(nonempty)[0]
        data.pop("connection_authorization_declarations")
        absent = PluginManifest.from_mapping(data)
        data["connection_authorization_declarations"] = []
        empty = PluginManifest.from_mapping(data)
        self.assertEqual(manifest_contract_digest(absent), manifest_contract_digest(empty))
        self.assertNotIn("connection_authorization_declarations", manifest_contract_payload(empty))
        self.assertNotEqual(manifest_contract_digest(nonempty), manifest_contract_digest(empty))
        self.assertEqual(nonempty.connection_types, empty.connection_types)
        self.assertEqual(
            declaration.payload["connection_type_declaration_digest"],
            connection_type_digest(empty.connection_types[0]),
        )
        with self.assertRaises(TypeError):
            nonempty.connection_authorization_declarations[0]["client_id"] = "changed"

    def test_manifest_bounds_reject_before_activation(self):
        for invalid in (
            {},
            [None],
            [{}] * 65,
            [{"text": "x" * 16385}],
            [{"text": "x" * 16300}] * 17,
        ):
            with self.subTest(kind=type(invalid).__name__):
                data = fixture_manifest()
                data["connection_authorization_declarations"] = invalid
                with self.assertRaises(PluginManifestValidationError):
                    PluginManifest.from_source_mapping(data)
