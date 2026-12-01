"""Disposable stores and an inert connection-owning plugin; no credentials."""

import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.authorizations.registration.plugins import (
    registration_from_declaration,
    validate_plugin_registration_declarations,
)
from branespace.data_layer.common.authorization_journal.ceremony.acquisition import current
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OPERATION_RESERVED_EVENT,
)
from tests.integration.extensions.authorization.registration.test_plugin_registrations import (
    fixture_manifest,
)
from tests.integration.substrate.persistence import test_conversation_storage as storage
from tests.integration.substrate.persistence import test_runtime_storage as runtime

__all__ = (
    "RegistrationFixture",
    "missing_operation_reservation",
    "prepare_native_selected_store",
    "runtime",
    "storage",
)


@contextmanager
def missing_operation_reservation(removed):
    """Withhold the selected operation's sole reservation witness from the final decoder."""
    decode = current.decode_current_records

    def omit(records, **kwargs):
        rows = tuple(records)
        operation_id = kwargs["parameters"]["operation_id"]
        (operation,) = (
            row for row in rows if row["record_role"] == "p1" and row["record_key"] == operation_id
        )
        event_id = operation["p1_reservation_event_id"]
        (witness,) = (
            row
            for row in rows
            if row["record_role"] in ("event", "tail") and row["record_key"] == event_id
        )
        if (
            witness["record_role"] != "event"
            or witness["event_event_type"] != OPERATION_RESERVED_EVENT
        ):
            raise AssertionError("Expected the operation reservation to precede the current tail")
        removed.append("reservation")
        return decode(tuple(row for row in rows if row is not witness), **kwargs)

    with patch.object(current, "decode_current_records", omit):
        yield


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
            runtime.SQLiteRuntimeStorageTests.reopen(self),
            expected_identity=history.identity,
            expected_history=history,
        )
        self.provider = self.reopen()
        self.arrange()

    def postgres_setup(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        native = PostgreSQLRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.destination, self.store_id = native.runtime, native.identity.store_id
        self.native_operator_destination = native.operator
        # Select the DML runtime once before consumers mount. The separate
        # operator is reserved for explicit fixture corruption, never Core work.
        selected = select_initialized_native_provider(
            self,
            native.provider(),
            engine="postgresql",
            identity=native.identity,
        )
        self.provider = selected
        self.reopen = lambda: selected
        self.arrange()

    def native_setup(self):
        prepare_native_selected_store(self)
        self.arrange()

    def inspection(self, session):
        return session.registration_store(require_origin_current=self.deny_admission)

    def deny_admission(self, *_):
        self.fail("readback cannot admit a registration")


def prepare_native_selected_store(case):
    """Use a disposable adapter's actual enrolled revision and captured history."""
    from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

    native = case.fixture_type()
    case.addCleanup(native.doCleanups)
    native.setUp()
    case.native_operator_destination = native.operator
    case.home = Path(case.enterContext(TemporaryDirectory())) / "home"
    case.addCleanup(restore_fixture_runtime_artifact_acls, case.home)
    provider = native.provider()
    with provider.session(readonly=True) as reader, reader.read_snapshot():
        history = reader.history.current()
    if case.dialect == "mysql":
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

        resources = MySQLRuntimeConnections(
            provider.destination,
            expected_revision=provider.expected_revision,
            expected_history=history,
        )
        case.addCleanup(resources.close)
        provider = replace(provider, resources=resources)
    case.provider = replace(provider, expected_history=history)
    case.reopen = lambda: case.provider
