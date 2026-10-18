"""Personal selected Oracle backup through real native export and host archive custody."""

import hashlib
import os
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.backup_archive import read_retained_manifest
from branespace.app.runtime.storage.backup_configuration import verify_configuration
from branespace.app.runtime.storage.managed_history import HistoryBoundStorage
from branespace.app.runtime.storage.selection import (
    _initialize_admitted_core,
    admitted_provider,
    select_core_storage,
)
from branespace.app.services.agents.conversations import create_text_message
from branespace.app.services.backups import personal
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.destination import OracleCoreDestination
from branespace.data_layer.oracle.database.schema import _initialization_lock
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.runtime import archive
from branespace.data_layer.oracle.runtime import personal as adapter
from branespace.data_layer.oracle.runtime.objects import capture_object_roster
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
)
from tests.integration.substrate.restore.custody.test_personal_backup import (
    PhysicalArtifactBackupContract,
)
from tests.integration.substrate.restore.oracle.test_record_lifecycle import disposable_profile
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.substrate.oracle import ORACLE_AVAILABLE
from tests.support.substrate.oracle_identity import initialize_fixture

NATIVE_AVAILABLE = bool(
    ORACLE_AVAILABLE and os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY")
)


@unittest.skipUnless(NATIVE_AVAILABLE, "requires disposable Oracle and Data Pump directory")
class OraclePersonalBackupTests(PhysicalArtifactBackupContract, unittest.TestCase):
    native_archive = archive
    native_roster = staticmethod(capture_object_roster)
    native_execute = staticmethod(execute)
    artifact_binds = (":1", ":2", ":3")

    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)
        self.operator, self.runtime = self.native.owner, self.native.runtime
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(self.root / "home")
        self.target = OracleCoreDestination(
            host=self.operator.host,
            port=self.operator.port,
            namespace=self.operator.namespace,
            runtime_user=self.runtime.user,
            operator_user=self.operator.user,
            runtime_secret_ref="env:TEST_RUNTIME",
            operator_secret_ref="env:TEST_OPERATOR",
            service_name=self.operator.service_name,
            transport="local-tcp",
            backup_directory=self.operator.backup_directory,
        )
        passwords = {"TEST_RUNTIME": self.runtime.password, "TEST_OPERATOR": self.operator.password}
        self.vault = SimpleNamespace(
            require_home=lambda home: self.assertEqual(home, self.home),
            read_secret=lambda ref: SimpleNamespace(reveal=passwords[ref.name]),
        )
        with personal_storage_runtime(self.home):
            _initialize_admitted_core(
                self.home,
                admitted_provider(engine="oracle"),
                destination=self.target.to_bytes(),
                vault=self.vault,
            )
        self.selected = self.select()
        self.message = create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="Synthetic personal Oracle message",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.directory, self.external = self.root / "archive", self.root / "admission"
        disposable_profile(self)

    def select(self):
        selected = select_core_storage(self.home, vault=self.vault)
        provider = selected.conversation_storage()
        if isinstance(provider, HistoryBoundStorage):
            provider = provider.native
        self.addCleanup(provider.close)
        return selected

    def create(self):
        return personal.create_personal_backup(
            home=self.home,
            directory=self.directory,
            admission_directory=self.external,
            native_tool_directory=None,
            vault=self.vault,
        )

    def verify_completion(self, manifest):
        binding = read_history_binding(self.home, self.selected.binding.identity)
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=binding) as anchor,
        ):
            self.assertEqual(read_retained_manifest(self.directory, anchor), manifest)
        configuration = verify_configuration(
            self.directory, manifest.configuration, manifest.revision
        )
        self.assertEqual(configuration.destination, self.target.to_bytes())
        self.assertEqual(configuration.binding, self.selected.binding)
        with (self.directory / "core.dump").open("rb") as stream:
            self.assertEqual(
                hashlib.file_digest(stream, "sha256").hexdigest(), manifest.archive_digest
            )
        current = self.select()
        with (
            current.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.admitted_history, manifest.fingerprint.history)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                row(connection, "SELECT COUNT(*) AS n FROM managed_namespace_history")["n"], 0
            )
        return current

    def test_capture_excludes_writers_and_schema_changes_and_retains_native_archive(self):
        export = archive.export_core

        def inspected(snapshot, *args, **kwargs):
            with (
                open_connection(self.runtime) as connection,
                self.assertRaises(TransactionAdmissionBusy),
                OracleUnitOfWork(connection).transaction(defer_unstarted=True),
            ):
                self.fail("Native writer crossed backup custody.")
            with (
                open_connection(self.operator) as connection,
                self.assertRaises(CoreStorageUnavailable),
                _initialization_lock(connection, self.operator.namespace),
            ):
                self.fail("Schema maintenance crossed backup custody.")
            return export(snapshot, *args, **kwargs)

        with patch.object(archive, "export_core", side_effect=inspected):
            manifest = self.create()
        self.verify_completion(manifest)
        self.assertEqual(manifest.objects.reference_count, 0)
        raw = (self.directory / "core.dump").read_bytes()
        with zipfile.ZipFile(self.directory / "core.dump") as packed:
            self.assertIn("core.dmp", packed.namelist())
        self.assertFalse(
            any(
                secret().encode() in raw
                for secret in (self.operator.password, self.runtime.password)
            ),
            "Database archive exposed a credential value.",
        )

    def test_capture_failure_publishes_no_completion_and_releases_native_exclusion(self):
        with (
            patch.object(
                archive,
                "export_core",
                side_effect=CoreStorageUnavailable("Synthetic export failure."),
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.create()
        self.assertFalse((self.directory / "manifest.json").exists())
        selected = self.select()
        with selected.conversation_storage().session() as session, session.transaction():
            session.events.append(
                event_type="test.backup.after_failure", source="test", actor_id=None, payload={}
            )

    def test_writer_custody_loss_after_capture_cannot_publish_completion(self):
        observed = []
        require_open = adapter._PersonalCaptureLease._require_open
        capture_configuration = personal.capture_configuration

        def inspect(lease):
            observed[:] = [lease]
            return require_open(lease)

        def lose_writer(*args, **kwargs):
            result = capture_configuration(*args, **kwargs)
            observed[0]._transactions._connection.rollback()
            return result

        with (
            patch.object(adapter._PersonalCaptureLease, "_require_open", inspect),
            patch.object(personal, "capture_configuration", side_effect=lose_writer),
            self.assertRaises((CoreStorageUnavailable, TransactionError)),
        ):
            self.create()
        binding = read_history_binding(self.home, self.selected.binding.identity)
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=binding) as anchor,
            self.assertRaises(CoreStorageUnavailable),
        ):
            read_retained_manifest(self.directory, anchor)

    def test_changed_history_revision_or_managed_namespace_refuses_personal_capture(self):
        from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace
        from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment

        backup = self.selected._services.backup
        history = backup.enroll_anchor(
            CoreAnchorEnrollment(self.selected.binding.identity, str(uuid4()), "a" * 64)
        )

        def capture(expected):
            return backup.capture(
                expected_history=expected,
                native_tool_directory=None,
                archive_path=self.directory,
            )

        with (
            self.assertRaises(CoreStorageUnavailable),
            capture(replace(history, anchor_digest="b" * 64)),
        ):
            self.fail("Foreign history was admitted.")
        with (
            patch.object(backup, "_revision", replace(backup._revision, revision=2)),
            self.assertRaises(CoreStorageUnavailable),
            capture(history),
        ):
            self.fail("Foreign selection revision was admitted.")
        namespace = OracleManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.selected.binding.store_id,
            expected_identity=self.selected.binding.identity,
            expected_revision=self.selected.binding.admitted_revision,
            expected_history=history,
        )
        namespace.provision()
        with self.assertRaisesRegex(CoreStorageUnavailable, "Managed Core"), capture(history):
            self.fail("Personal capture bypassed managed lifecycle.")
        self.assertFalse(self.directory.exists())

    def pending_command(self):
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from tests.support.substrate.structured_content import create_managed_command

        provider = self.selected.conversation_storage()
        with provider.session() as session, session.transaction() as scope:
            profile = create_managed_command(session, scope)
        queue = PendingInputs(self.home, execution=PersonalExecutionStorage(provider))
        command = {
            "family": "ordinary",
            "submission": {
                "preset_id": profile.preset_id,
                "preset_revision": profile.preset_revision,
                "goal": [{"type": "text", "text": "Held command before backup"}],
            },
        }
        first = queue.enqueue(
            session_id=self.message.conversation_id,
            input_id=str(uuid4()),
            mode="queue",
            command=command,
        )
        edited = queue.edit(
            session_id=first.session_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Edited held command 🧠",
        )
        return queue, first, edited, queue.command(edited)

    def test_pending_personal_commands_and_edits_are_captured_without_replay(self):
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )

        _queue, first, edited, expected = self.pending_command()
        current = self.verify_completion(self.create())
        reopened = PendingInputs(
            self.home, execution=PersonalExecutionStorage(current.conversation_storage())
        )
        self.assertEqual(reopened.command(edited), expected)
        with reopened.transaction() as store:
            retained = store.get(first.input_id)
        self.assertEqual(retained.state, "pending")

    def test_personal_command_with_managed_lineage_cannot_publish_backup(self):
        from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CAPTURE_EVENT

        _queue, _first, edited, _expected = self.pending_command()
        with self.selected.conversation_storage().session() as session, session.transaction():
            session.events.append(
                event_type=CAPTURE_EVENT,
                source="test.conflicting.capture",
                actor_id=None,
                payload={"input_id": edited.input_id},
            )
        with self.assertRaisesRegex(CoreStorageUnavailable, "conflicting managed lineage"):
            self.create()
        self.assertFalse((self.directory / "manifest.json").exists())
