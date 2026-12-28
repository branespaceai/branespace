"""Actual selected install/enable/activate and canonical registration readback."""

import copy
import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle import selected_activation
from branespace.app.services.extensions.management.lifecycle.commands import (
    PluginActivationCommandError,
)
from branespace.app.services.extensions.management.lifecycle.queries import preflight_plugins
from branespace.kernel.domain.extensions.plugins import PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
from branespace.kernel.services.connections.oauth._journals.registration_events import (
    REGISTRATION_EVENTS,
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
    def test_implicit_plugin_lifecycle_uses_selected_core_without_private_migrations(self):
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
        data["runtime_artifacts"] = ["fixture_runtime.py", "migrations/0001_fixture.sql"]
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
    assert not migrations, [e.event_type for e in before]
    assert any(e.event_type=='kernel.plugin.activation.succeeded' for e in before)
    assert any('client_registration' in e.event_type for e in before)
assert not (home/'data'/'plugins'/data['id']/'plugin.sqlite3').exists()
assert disable_plugin(**args).state=='disabled'
assert enable_plugin(**args).enabled
reactivated=activate_plugin(**args)
assert reactivated.activated, reactivated
with select_core_storage(home).conversation_storage().runtime_session(
    readonly=True
) as session,session.read_snapshot():
    after=session.events.list_events()
    assert not any(e.event_type=='kernel.plugin.migration.succeeded' for e in after)
    assert session.lifecycle.get(data['id']).state.value=='enabled'
""")
