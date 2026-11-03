"""Disposable stores and an inert connection-owning plugin; no credentials."""

import json
from dataclasses import replace

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.authorizations.registration.plugins import (
    registration_from_declaration,
    validate_plugin_registration_declarations,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.extensions.authorization.registration.test_plugin_registrations import (
    fixture_manifest,
)
from tests.integration.substrate.persistence import test_conversation_storage as storage
from tests.integration.substrate.persistence import test_runtime_storage as runtime


class RegistrationFixture:
    def arrange(self):
        self.source = self.home / "sources" / "registration"
        self.source.mkdir(parents=True)
        self.data = fixture_manifest()
        self.write()
        self.args = dict(
            home=self.home,
            plugin_id=self.data["id"],
            plugin_source_roots=(self.source.parent,),
            command_origin="local.cli",
            storage_provider=self.provider,
        )

    def write(self):
        (self.source / "plugin.json").write_text(json.dumps(self.data))

    def candidate(self, registration_id):
        manifest = PluginManifest.from_mapping(self.data)
        declaration = validate_plugin_registration_declarations(manifest)[0]
        return registration_from_declaration(manifest, declaration, registration_id)

    def install(self):
        install_plugin(**self.args)
        enable_plugin(**self.args)

    def activate(self):
        return activate_plugin(**self.args)

    def sqlite_setup(self):
        runtime.SQLiteRuntimeStorageTests.setUp(self)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        # Match the running Core's captured storage admission. A deferred
        # phase must not discover its own expected database identity.
        self.reopen = lambda: replace(
            storage.SQLiteConversationStorageTests.reopen(self),
            expected_identity=history.identity, expected_history=history,
        )
        self.provider = self.reopen()
        self.arrange()

    def postgres_setup(self):
        storage.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.reopen = lambda: replace(
            storage.PostgreSQLConversationStorageTests.reopen(self), expected_history=history,
        )
        self.provider = self.reopen()
        self.arrange()

    def inspection(self, session):
        return session.registration_store(require_origin_current=self.deny_admission)

    def deny_admission(self, *_):
        self.fail("readback cannot admit a registration")
