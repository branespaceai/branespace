"""Actual selected install/enable/activate and canonical registration readback."""

import copy
import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle import selected_activation
from branespace.app.services.extensions.management.lifecycle.commands import (
    PluginActivationCommandError,
    disable_plugin,
)
from branespace.app.services.extensions.management.lifecycle.queries import preflight_plugins
from branespace.app.services.governance.authorizations.registration.clients import (
    inspect_oauth_client_registration,
)
from branespace.app.services.governance.authorizations.registration.plugins import (
    PluginRegistrationUnavailable,
    current_registration_manifest,
)
from branespace.kernel.domain.extensions.plugins import PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENTS,
    REGISTRATION_PUBLISHED_EVENT,
)
from tests.integration.extensions.authorization.registration_storage.fixture import (
    RegistrationFixture,
    storage,
)
from tests.integration.substrate.runtime import test_managed_storage_bootstrap as tls


class ActivationContract(RegistrationFixture):
    def saved(self):
        candidate = self.candidate(str(uuid4()))
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return self.inspection(session).get_current(candidate.payload["slot_digest"])

    def facts(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=REGISTRATION_EVENTS)

    def test_activation_publishes_registration_through_selected_provider(self):
        self.install()
        self.assertTrue(self.activate().activated)
        candidate = self.candidate(str(uuid4()))
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = self.inspection(session)
            saved = store.get_current(candidate.payload["slot_digest"])
            self.assertIsNotNone(saved)
            self.assertEqual(saved, self.candidate(saved.payload["registration_id"]))
            self.assertEqual(store.get_slot(saved.payload["slot_digest"]).revision, 1)
        self.assertEqual(
            inspect_oauth_client_registration(
                home=self.home,
                registration_id=saved.payload["registration_id"],
                storage_provider=self.reopen(),
            ),
            saved,
        )
        self.assertTrue(self.activate().already_activated)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                self.inspection(session).get_current(saved.payload["slot_digest"]), saved
            )

    def test_discovery_and_preflight_do_not_publish_or_load_runtime(self):
        self.assertEqual(len(discover_source_plugins((self.source.parent,)).records), 1)
        self.assertEqual(self.facts(), ())
        self.install()
        preflight = preflight_plugins(
            home=self.home,
            plugin_source_roots=(self.source.parent,),
            storage_provider=self.provider,
        )
        self.assertEqual(preflight.eligible_count, 1)
        self.assertEqual(self.facts(), ())
        with patch(
            "branespace.app.services.extensions.runtime.load_plugin_runtime_providers",
            side_effect=AssertionError("inert registration cannot load runtime"),
        ):
            self.assertTrue(self.activate().activated)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            facts = session.events.list_events_by_type(
                event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE, REGISTRATION_PUBLISHED_EVENT)
            )
        self.assertEqual(
            [fact.event_type for fact in facts],
            [PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE, REGISTRATION_PUBLISHED_EVENT],
        )

    def test_source_roots_iterable_remains_available_for_publication_revalidation(self):
        self.install()
        with patch.dict(self.args, plugin_source_roots=iter((self.source.parent,))):
            self.assertTrue(self.activate().activated)
        self.assertIsNotNone(self.saved())

    def test_invalid_declarations_fail_preflight_and_activation_without_publication(self):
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
            with self.subTest(fields=tuple(changes)):
                self.data = copy.deepcopy(good)
                self.data["connection_authorization_declarations"][0].update(changes)
                self.write()
                preflight = preflight_plugins(
                    home=self.home,
                    plugin_source_roots=(self.source.parent,),
                    storage_provider=self.provider,
                )
                self.assertEqual(preflight.blocked_count, 1)
                with self.assertRaisesRegex(
                    PluginActivationCommandError, "plugin_registration_unavailable"
                ):
                    self.activate()
        self.assertEqual(self.facts(), ())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,)
                ),
                (),
            )

    def test_release_replacement_preserves_history_and_changes_one_current_slot(self):
        self.install()
        self.activate()
        first = self.saved()
        self.data["version"] = "99.0.0"
        self.data["connection_authorization_declarations"][0]["release_coordinate"] = "99.0.0"
        self.write()
        self.install()
        self.activate()
        second = self.saved()
        self.assertNotEqual(first, second)
        self.assertEqual(first.payload["slot_digest"], second.payload["slot_digest"])
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = self.inspection(session)
            self.assertEqual(store.get_slot(second.payload["slot_digest"]).revision, 2)
            self.assertEqual(store.get_registration(first.payload["registration_id"]), first)
        self.assertEqual(len(self.facts()), 2)

    def test_disable_revokes_current_origin_and_preserves_historical_metadata(self):
        self.install()
        self.activate()
        saved = self.saved()
        disable_plugin(**self.args)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(PluginRegistrationUnavailable):
                current_registration_manifest(
                    storage=session,
                    plugin_source_roots=(self.source.parent,),
                    plugin_id=self.data["id"],
                )
            self.assertEqual(
                self.inspection(session).get_registration(saved.payload["registration_id"]), saved
            )

    def test_source_change_after_activation_prevents_registration_publication(self):
        self.install()
        publish = selected_activation.publish_activated_registrations

        def changed(**kwargs):
            self.data["connection_authorization_declarations"][0]["client_id"] = "changed-client"
            self.write()
            return publish(**kwargs)

        with (
            patch.object(selected_activation, "publish_activated_registrations", changed),
            self.assertRaises(PluginActivationCommandError),
        ):
            self.activate()
        self.assertEqual(self.facts(), ())

    def test_retired_slot_cannot_be_revived_by_repeated_activation(self):
        self.install()
        self.activate()
        saved = self.saved()
        with self.provider.session() as session, session.transaction() as scope:
            store = self.inspection(session)
            retired = store.retire(
                scope=scope,
                expected=store.get_slot(saved.payload["slot_digest"]),
                actor_id="local.node.operator",
            )
        with self.assertRaises(PluginActivationCommandError):
            self.activate()
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = self.inspection(session)
            self.assertEqual(store.get_slot(retired.slot_digest), retired)
            self.assertIsNone(store.get_current(retired.slot_digest))
            self.assertEqual(store.get_registration(saved.payload["registration_id"]), saved)

    def test_lost_publication_acknowledgement_is_unknown_and_explicit_retry_keeps_identity(self):
        self.install()
        provider = self.provider

        class LostAcknowledgement:
            @contextmanager
            def runtime_session(self, *, readonly=False):
                with provider.runtime_session(readonly=readonly) as session:
                    original, completed = session.transaction, 0

                    @contextmanager
                    def transaction():
                        nonlocal completed
                        with original() as scope:
                            yield scope
                        completed += 1
                        if completed == 2:
                            raise TransactionCommitOutcomeUnknownError("synthetic_lost_ack")

                    with patch.object(session, "transaction", transaction):
                        yield session

        with (
            patch.dict(self.args, storage_provider=LostAcknowledgement()),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.activate()
        saved = self.saved()
        self.assertIsNotNone(saved)
        self.assertEqual(len(self.facts()), 1)
        self.assertTrue(self.activate().already_activated)
        self.assertEqual(self.saved(), saved)
        self.assertEqual(len(self.facts()), 1)

    def test_all_declarations_rollback_together_then_explicit_activation_can_complete(self):
        second = copy.deepcopy(self.data["connection_authorization_declarations"][0])
        second["declaration_id"] = "second"
        self.data["connection_authorization_declarations"].append(second)
        self.write()
        self.install()
        provider = self.provider
        calls = []

        class FailSecondPublication:
            @contextmanager
            def runtime_session(self, *, readonly=False):
                with provider.runtime_session(readonly=readonly) as session:
                    factory = session.registration_store

                    def registrations(**kwargs):
                        store = factory(**kwargs)
                        original = store.publish

                        def publish(**command):
                            calls.append(command["registration"].payload["registration_id"])
                            if len(calls) == 2:
                                raise RegistrationPersistenceUnavailable
                            return original(**command)

                        store.publish = publish
                        return store

                    with patch.object(session, "registration_store", registrations):
                        yield session

        with (
            patch.dict(self.args, storage_provider=FailSecondPublication()),
            self.assertRaises(PluginActivationCommandError),
        ):
            self.activate()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.facts(), ())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            for registration_id in calls:
                self.assertIsNone(session.branes.get_brane(registration_id))
        self.assertTrue(self.activate().already_activated)
        self.assertEqual(len(self.facts()), 2)


class SQLiteRegistrationActivationTests(ActivationContract, unittest.TestCase):
    setUp = RegistrationFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLRegistrationActivationTests(ActivationContract, unittest.TestCase):
    setUp = RegistrationFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"),
    "requires disposable TLS PostgreSQL fixture",
)
class PersonalPostgreSQLActivationStartupTests(tls.PostgreSQLTLSFixture, unittest.TestCase):
    def test_implicit_plugin_lifecycle_uses_selected_core_and_keeps_private_migrations(self):
        from tests.integration.extensions.authorization.registration.test_plugin_registrations import (
            fixture_manifest,
        )

        self.python("""
import subprocess,sys
result=subprocess.run(
    [sys.executable,'-B','-m','branespace','init','--storage-engine','postgresql',
     '--home',sys.argv[1],'--destination',sys.argv[2]],
    capture_output=True,text=True,timeout=45,
)
assert result.returncode==0,result.stdout+result.stderr
""")
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        source = self.home / "sources" / "fixture"
        source.mkdir(parents=True)
        data = fixture_manifest()
        data["entrypoints"] = {"python": "fixture_runtime:register"}
        data["runtime_artifacts"] = ["fixture_runtime.py"]
        data["migrations"] = ["migrations/0001_fixture.sql"]
        (source / "plugin.json").write_text(json.dumps(data))
        (source / "fixture_runtime.py").write_text(
            "raise RuntimeError('Activation must not execute the plugin runtime.')\n"
        )
        self.python("""
import json,sys
from contextlib import closing
from pathlib import Path
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    install_plugin,enable_plugin,activate_plugin,disable_plugin,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    list_plugins,preflight_plugins,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    connect_plugin_database,plugin_database_path,
)
home=Path(sys.argv[1])
source=home/'sources'/'fixture'
data=json.loads((source/'plugin.json').read_text())
(source/'migrations').mkdir()
(source/'migrations'/'0001_fixture.sql').write_text(
    'CREATE TABLE fixture_content (value TEXT NOT NULL);'
    "INSERT INTO fixture_content VALUES ('private retained content');"
)
args=dict(home=home,plugin_id=data['id'],plugin_source_roots=(source.parent,),
          command_origin='local.cli')
assert not install_plugin(**args).already_installed
assert enable_plugin(**args).enabled
inspection=dict(home=home,plugin_source_roots=(source.parent,))
preflight=preflight_plugins(**inspection)
assert preflight.lifecycle_error is None, preflight
assert preflight.eligible_count==1, preflight
activated=activate_plugin(**args)
assert activated.activated, activated
assert activate_plugin(**args).already_activated
listed=list_plugins(**inspection)
assert listed.lifecycle_error is None and listed.activation_error is None, listed
assert len(listed.entries)==1 and listed.entries[0].activated, listed
with select_core_storage(home).conversation_storage().runtime_session(
    readonly=True
) as session,session.read_snapshot():
    lifecycle=session.lifecycle.get(data['id'])
    assert lifecycle.state.value=='enabled'
    before=session.events.list_events()
    migrations=[e for e in before if e.event_type=='kernel.plugin.migration.succeeded']
    assert len(migrations)==1, [e.event_type for e in before]
    assert any(e.event_type=='kernel.plugin.activation.succeeded' for e in before)
    assert any('client_registration' in e.event_type for e in before)
with closing(connect_plugin_database(plugin_database_path(home,plugin_id=data['id']))) as private:
    assert private.execute('SELECT value FROM fixture_content').fetchone()[0]=='private retained content'
assert disable_plugin(**args).state=='disabled'
assert enable_plugin(**args).enabled
reactivated=activate_plugin(**args)
assert reactivated.activated, reactivated
with select_core_storage(home).conversation_storage().runtime_session(
    readonly=True
) as session,session.read_snapshot():
    after=session.events.list_events()
    assert sum(e.event_type=='kernel.plugin.migration.succeeded' for e in after)==1
    assert session.lifecycle.get(data['id']).state.value=='enabled'
""")
