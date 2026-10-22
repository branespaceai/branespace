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
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.backups import personal
from branespace.app.services.backups.personal_restore import (
    apply_personal_restore,
    inspect_personal_restore,
    prepare_personal_restore,
    reconcile_personal_restore,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.history import exclusive_history, read_history_binding
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.destination import OracleCoreDestination
from branespace.data_layer.oracle.database.schema import _initialization_lock
from branespace.data_layer.oracle.database.snapshot import OracleSnapshot
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.runtime import archive
from branespace.data_layer.oracle.runtime import personal as adapter
from branespace.data_layer.oracle.runtime.objects import capture_object_roster
from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
from branespace.data_layer.oracle.runtime.restoration import OraclePersonalRestoreLease
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectId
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


@unittest.skipUnless(NATIVE_AVAILABLE, "requires disposable Oracle and Data Pump directory")
class OraclePersonalRestoreTests(unittest.TestCase):
    setUp = OraclePersonalBackupTests.setUp
    select = OraclePersonalBackupTests.select
    create = OraclePersonalBackupTests.create
    artifact = PhysicalArtifactBackupContract.artifact

    def later_message(self):
        self.selected = self.select()
        return create_text_message(
            home=self.home,
            storage_provider=self.selected.conversation_storage(),
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="Synthetic later Oracle message",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def prepare(self):
        return prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "safety",
            vault=self.vault,
            clock=lambda: 1792340000,
        )

    def apply(self, record):
        return apply_personal_restore(
            home=self.home,
            restore_id=record.intent.restore_id,
            review_digest=record.intent.review_ack_digest,
            vault=self.vault,
        )

    def reconcile(self, record):
        return reconcile_personal_restore(
            home=self.home, restore_id=record.intent.restore_id, vault=self.vault
        )

    def assert_phase(self, record, phase):
        self.assertEqual(
            inspect_personal_restore(
                home=self.home, restore_id=record.intent.restore_id, vault=self.vault
            )["phase"],
            phase,
        )
        with self.assertRaises(CoreStorageUnavailable):
            self.select()

    def test_native_database_and_files_restore_with_new_history_and_fresh_writes(self):
        content = b"Synthetic physical Oracle backup file\0" * 50_000
        artifact = self.artifact(content)
        backup = self.create()
        later = self.later_message()
        record = self.prepare()
        self.assertEqual(record.phase, "prepared")
        with self.assertRaises(CoreStorageUnavailable):
            self.select()
        objects = LocalObjectStore(root=self.home / "objects")
        objects.delete(ObjectId(artifact.content_object_id))
        finished = self.apply(record)
        self.assertEqual(finished.phase, "settled")
        selected = self.select()
        self.assertEqual(selected.binding.identity, backup.revision.identity)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.history.current(), finished.admission)
            self.assertNotEqual(
                finished.admission.history_id, backup.fingerprint.history.history_id
            )
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.assertEqual(objects.get(ObjectId(artifact.content_object_id)), content)
        self.later_message()
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            self.assertEqual(
                row(connection, "SELECT COUNT(*) AS n FROM managed_namespace_history")["n"], 0
            )
        self.assertEqual(self.reconcile(record), finished)

    def _restore_after_code_update(self, *, lost_ack=False):
        from dataclasses import replace

        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )
        from branespace.app.runtime.storage.selection import admitted_provider
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        earlier = self.message
        backup = self.create()
        candidate = replace(admitted_provider(engine="oracle"), artifact_digest="4" * 64)

        def provider(*, engine):
            self.assertEqual(engine, "oracle")
            return candidate

        provider.__wrapped__ = provider
        with patch("branespace.app.runtime.storage.selection.admitted_provider", new=provider):
            with personal_storage_maintenance(self.home) as custody:
                updated = maintain_selected_core_under_maintenance(
                    self.home, custody=custody, vault=self.vault
                )
            self.assertEqual(updated.applied_count, 0)
            current = self.select().binding
            later = self.later_message()
            record = self.prepare()
            self.assertEqual(record.intent.recovery.source, backup.revision)
            self.assertEqual(record.intent.recovery.target, current.admitted_revision)
            if lost_ack:
                original = archive.PreparedNativeReplacement.replace
                dispatched = []

                def lost(prepared):
                    original(prepared)
                    dispatched.append(record.intent.backup.fingerprint_digest)
                    raise RuntimeError("Synthetic lost native acknowledgement")

                with (
                    patch.object(archive.PreparedNativeReplacement, "replace", lost),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    self.apply(record)
                self.assertEqual(dispatched, [record.intent.backup.fingerprint_digest])
                self.assert_phase(record, "entered")
                with (
                    patch.object(
                        archive.PreparedNativeReplacement,
                        "replace",
                        side_effect=AssertionError("Replay"),
                    ),
                    patch.object(archive._Pump, "run", side_effect=AssertionError("Replay")),
                ):
                    finished = self.reconcile(record)
            else:
                finished = self.apply(record)
            self.assertEqual(finished.phase, "settled")
            selected = self.select()
            self.assertEqual(selected.binding, current)
            with (
                selected.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertEqual(session.history.current(), finished.admission)
                self.assertIsNotNone(session.branes.get_brane(earlier.message_id))
                self.assertIsNone(session.branes.get_brane(later.message_id))
            self.later_message()
            self.assertEqual(self.reconcile(record), finished)

    def test_code_only_update_restores_older_native_archive_at_current_revision(self):
        self._restore_after_code_update()

    def test_code_only_recovery_reconciles_lost_native_ack_without_replay(self):
        self._restore_after_code_update(lost_ack=True)

    def test_writer_commit_rollback_and_same_owner_maintenance_custody(self):
        def maintenance_available():
            with (
                open_connection(self.operator) as owner,
                _initialization_lock(owner, self.operator.namespace) as lease,
            ):
                lease.require_held()

        with open_connection(self.runtime) as writer:
            transactions = OracleUnitOfWork(writer)
            with (
                transactions.transaction(),
                open_connection(self.operator) as owner,
                self.assertRaises(CoreStorageUnavailable),
                _initialization_lock(owner, self.operator.namespace),
            ):
                self.fail("Maintenance entered during an ordinary writer")
            maintenance_available()
            with (
                self.assertRaisesRegex(ValueError, "synthetic rollback"),
                transactions.transaction(),
            ):
                raise ValueError("synthetic rollback")
            maintenance_available()
        with (
            open_connection(self.operator) as owner,
            _initialization_lock(owner, self.operator.namespace) as lease,
        ):
            transactions = OracleUnitOfWork(owner)
            with transactions.transaction():
                pass
            lease.require_held()
            with (
                self.assertRaisesRegex(ValueError, "synthetic rollback"),
                transactions.transaction(),
            ):
                raise ValueError("synthetic rollback")
            lease.require_held()
            with (
                open_connection(self.runtime) as writer,
                self.assertRaises(TransactionAdmissionBusy),
                OracleUnitOfWork(writer).transaction(defer_unstarted=True),
            ):
                self.fail("Owner publication released exclusive session custody")
        self.later_message()

    def test_writer_exclusion_survives_native_table_replacement(self):
        self.create()
        self.later_message()
        record = self.prepare()
        replace = archive.PreparedNativeReplacement.replace
        observations = []

        def excluded():
            with (
                open_connection(self.runtime) as other,
                self.assertRaises(TransactionAdmissionBusy),
                OracleUnitOfWork(other).transaction(defer_unstarted=True),
            ):
                self.fail("Writer entered while personal replacement owns exclusion")
            observations.append(1)

        def observed(prepared):
            excluded()
            result = replace(prepared)
            excluded()
            return result

        with patch.object(archive.PreparedNativeReplacement, "replace", observed):
            self.assertEqual(self.apply(record).phase, "settled")
        self.assertEqual(observations, [1, 1])
        self.later_message()

    def test_completed_replacement_lost_ack_reconciles_without_replay(self):
        self.create()
        self.later_message()
        record = self.prepare()
        dispatched = []

        def lose_ack(lease, fingerprint, **options):
            dispatched.append(fingerprint.digest)
            raise OSError("Synthetic lost acknowledgement after native replacement")

        with (
            patch.object(OraclePersonalRestoreLease, "confirm_replacement", lose_ack),
            self.assertRaises(CoreStorageUnavailable) as failure,
        ):
            self.apply(record)
        self.assertEqual(
            dispatched, [record.intent.backup.fingerprint_digest], str(failure.exception)
        )
        self.assert_phase(record, "entered")
        fingerprint, stale = OracleSnapshot.fingerprint, []

        def stale_once(snapshot):
            if not stale:
                stale.append(1466)
                raise archive.oracledb.DatabaseError(SimpleNamespace(code=1466))
            return fingerprint(snapshot)

        with patch.object(archive._Pump, "run", side_effect=AssertionError("replay")):
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
            with patch.object(OracleSnapshot, "fingerprint", stale_once):
                self.assertEqual(self.reconcile(record).phase, "settled")
        self.assertEqual(stale, [1466])
        self.later_message()

    def test_review_archive_guards_and_unconfirmed_replacement_stay_closed(self):
        self.create()
        later = self.later_message()
        record = self.prepare()
        path = self.directory / "core.dump"
        original = path.read_bytes()
        with patch.object(
            archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
        ):
            with self.assertRaises(CoreStorageUnavailable):
                apply_personal_restore(
                    home=self.home,
                    restore_id=record.intent.restore_id,
                    review_digest="0" * 64,
                    vault=self.vault,
                )
            path.write_bytes(b"Invalid Oracle archive")
            with self.assertRaises(CoreStorageUnavailable):
                self.apply(record)
        self.assert_phase(record, "prepared")
        path.write_bytes(original)
        with (
            patch.object(
                archive.PreparedNativeReplacement, "replace", side_effect=OSError("interrupted")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "entered")
        with (
            patch.object(archive._Pump, "run", side_effect=AssertionError("replay")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.reconcile(record)
        self.assert_phase(record, "entered")
        with open_connection(self.operator) as connection:
            self.assertIsNotNone(
                row(connection, "SELECT id FROM branes WHERE id=:1", (later.message_id,))
            )

    def test_intervening_native_write_keeps_replacement_unentered(self):
        self.create()
        self.later_message()
        record = self.prepare()
        with open_connection(self.operator) as connection:
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                OracleEventStore(connection, transactions).append(
                    event_type="test.out_of_band", source="test", actor_id=None, payload={}
                )
        with (
            patch.object(
                archive.PreparedNativeReplacement, "replace", side_effect=AssertionError("dispatch")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.apply(record)
        self.assert_phase(record, "prepared")

    def test_later_permanent_deletion_remains_hidden_after_native_restore(self):
        def service():
            return AgentSessionService(
                app_home=self.home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                storage_provider=self.select().conversation_storage(),
            )

        arguments = dict(command_origin=LOCAL_CLI_COMMAND_ORIGIN, authority_scope="test:restore")
        doomed = service().create_session(**arguments, idempotency_key="create").session.session_id
        self.create()
        service().archive_session(**arguments, session_id=doomed, idempotency_key="archive")
        service().delete_archived_session(**arguments, session_id=doomed, idempotency_key="delete")
        self.apply(self.prepare())
        with (
            self.select().conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            identity = session.local_identity.read()
            scope = PrincipalScope(identity.principal_id, identity.private_space_id)
            self.assertIsNone(session.conversations.get_private_session(doomed, scope))
            self.assertIsNone(session.ownership.get_owned(doomed, scope))
