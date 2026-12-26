from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.plugins.artifacts import (
    snapshot_plugin_runtime_artifact_stage,
    stage_plugin_runtime_artifacts,
)
from branespace.app.runtime.plugins.snapshot_imports import runtime_entrypoint_target
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.files import CURRENT_FILENAME, STAGED_FILENAME, read_bindings
from branespace.bootstrap.storage.maintenance import MAINTENANCE_FILENAME
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.extensions.configuration.composition import (
    SQLitePluginConfigurationProvider,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import (
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
from tests.integration.substrate.runtime import test_managed_storage_bootstrap as tls


class CoreStorageMaintenanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        shutil.copytree(
            Path(__file__).resolve().parents[4] / "branespace",
            self.source / "branespace",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        self.home = self.root / "home"
        self.cli("init")
        self.before = read_bindings(self.home)[1]

    def cli(self, command, *arguments, expected=0):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "branespace",
                command,
                *arguments,
                "--home",
                str(self.home),
            ],
            cwd=self.source,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def python(self, source, *, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-c", source, str(self.home)],
            cwd=self.source,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def upgrade(self, *, migration=True):
        module = self.source / "branespace" / "__init__.py"
        module.write_text(module.read_text() + "\n# Disposable artifact maintenance revision.\n")
        if migration:
            script = (
                self.source
                / "branespace/data_layer/sqlite/migrations/substrate/9999_maintenance_probe.sql"
            )
            script.write_text("CREATE TABLE maintenance_probe (value TEXT NOT NULL);\n")

    def assert_settled(self, *, revision=2):
        staged, after = read_bindings(self.home)
        self.assertEqual(staged, self.before)
        self.assertEqual(after.identity, self.before.identity)
        self.assertEqual(after.selection_revision, revision)
        self.assertNotEqual(after.artifact_digest, self.before.artifact_digest)
        self.cli("init")
        with closing(connect_existing_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
                ).fetchone()[0],
                revision - 1,
            )
        return after

    def test_real_cli_forward_upgrade_keeps_identity_conversations_and_initial_receipt(self):
        arguments = (
            "create",
            "--idempotency-key",
            "maintenance-proof",
            "--plugin-source-root",
            str(Path(__file__).resolve().parents[4] / "plugins"),
        )
        created = self.cli("agent-sessions", *arguments)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            baseline = tuple(
                connection.execute("SELECT id, payload_json FROM events ORDER BY sequence")
            )
        self.upgrade()
        self.cli("init", expected=1)
        result = self.cli("storage-maintain")
        self.assertIn("Forward migrations applied this run: 1", result.stdout)
        after = self.assert_settled()
        repeated = self.cli("agent-sessions", *arguments)
        self.assertIn("duplicate: yes", repeated.stdout)
        self.assertIn(created.stdout.split("session_id: ")[-1].splitlines()[0], repeated.stdout)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            self.assertEqual(
                tuple(
                    connection.execute(
                        "SELECT id, payload_json FROM events ORDER BY sequence LIMIT ?",
                        (len(baseline),),
                    )
                ),
                baseline,
            )
            self.assertIsNotNone(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='maintenance_probe'"
                ).fetchone()
            )
        self.cli("storage-maintain")
        self.assertEqual(read_bindings(self.home)[1], after)

    def test_partial_schema_crash_is_resumed_without_reverting_provider_or_migration(self):
        self.upgrade()
        self.python(
            """
import os, sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.maintenance import maintain_selected_core
from branespace.data_layer.sqlite.runtime.provider_selection import run_migrations
def crash(connection, migrations):
    run_migrations(connection, migrations)
    os._exit(87)
with patch('branespace.data_layer.sqlite.runtime.provider_selection.run_migrations', crash):
    maintain_selected_core(Path(sys.argv[1]))
""",
            expected=87,
        )
        self.assertEqual(read_bindings(self.home)[1], self.before)
        self.cli("init", expected=1)
        # Reinstalling the previous bytes cannot erase the forward DDL or
        # authorize the previous binding while the target intent is pending.
        module = self.source / "branespace/__init__.py"
        revised = module.read_text()
        module.write_text(revised.removesuffix("\n# Disposable artifact maintenance revision.\n"))
        script = (
            self.source
            / "branespace/data_layer/sqlite/migrations/substrate/9999_maintenance_probe.sql"
        )
        migration = script.read_text()
        script.unlink()
        self.cli("init", expected=1)
        self.cli("storage-maintain", expected=1)
        module.write_text(revised)
        script.write_text(migration)
        self.cli("storage-maintain")
        self.assert_settled()

    def test_old_retained_provider_and_reader_cannot_reopen_after_admission(self):
        values = dict(
            expected_identity=self.before.identity, expected_revision=self.before.admitted_revision
        )
        conversations = SQLiteConversationStorageProvider(database_path(self.home), **values)
        settings = SQLitePluginConfigurationProvider(database_path(self.home), **values)
        reader = settings.preparation_reader()
        self.addCleanup(reader.close)
        cursor = reader.read().cursor
        self.upgrade(migration=False)
        self.cli("storage-maintain")
        with self.assertRaises(ConversationStorageError), conversations.session():
            self.fail("old conversation selection reopened after provider replacement")
        with self.assertRaises(PluginConfigurationStorageError), settings.session():
            self.fail("old settings selection reopened after provider replacement")
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read(cursor=cursor)
        self.assert_settled()

    def test_actual_commit_with_unknown_ack_is_reconciled_without_duplicate_admission(self):
        self.upgrade()
        self.python(
            """
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.maintenance import maintain_selected_core
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
original = SQLiteUnitOfWork.transaction
@contextmanager
def lost(self):
    with original(self) as scope:
        yield scope
    raise TransactionCommitOutcomeUnknownError('disposable lost acknowledgement')
with patch.object(SQLiteUnitOfWork, 'transaction', lost):
    maintain_selected_core(Path(sys.argv[1]))
""",
            expected=1,
        )
        self.assertEqual(read_bindings(self.home)[1], self.before)
        self.cli("storage-maintain")
        self.assert_settled()

    def test_process_death_after_current_publication_recovers_exact_revision(self):
        self.upgrade()
        self.python(
            """
import os, sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.maintenance import maintain_selected_core
rename = os.rename
def crash(source, destination, **kwargs):
    rename(source, destination, **kwargs)
    if destination == 'core-storage.json':
        os._exit(87)
with patch('branespace.bootstrap.storage.files.os.rename', crash):
    maintain_selected_core(Path(sys.argv[1]))
""",
            expected=87,
        )
        self.assertEqual((self.home / "config" / CURRENT_FILENAME).stat().st_nlink, 1)
        self.cli("storage-maintain")
        self.assert_settled()

    def test_live_personal_custody_refuses_maintenance_before_intent_or_schema(self):
        self.upgrade()
        with personal_storage_runtime(self.home):
            result = self.cli("storage-maintain", expected=1)
            self.assertIn("runtime or maintenance is active", result.stderr)
        self.assertFalse((self.home / "config" / MAINTENANCE_FILENAME).exists())
        self.assertEqual(read_bindings(self.home)[1], self.before)
        self.cli("storage-maintain")
        self.assert_settled()

    def test_managed_namespace_cannot_use_personal_maintenance_shortcut(self):
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.data_layer.sqlite.runtime.namespace import SQLiteManagedNamespace
home = Path(sys.argv[1])
selected = select_core_storage(home)
SQLiteManagedNamespace(home / selected.binding.destination,
    expected_store_id=selected.binding.store_id).provision()
""")
        self.upgrade()
        result = self.cli("storage-maintain", expected=1)
        self.assertIn("namespace drain and barrier", result.stderr)
        self.assertFalse((self.home / "config" / MAINTENANCE_FILENAME).exists())
        self.assertEqual(read_bindings(self.home)[1], self.before)

    def test_changed_applied_migration_is_rejected_before_intent(self):
        script = next((self.source / "branespace/data_layer/sqlite/migrations").rglob("0001_*.sql"))
        script.write_text(script.read_text() + "\n-- changed applied history\n")
        self.cli("storage-maintain", expected=1)
        self.assertFalse((self.home / "config" / MAINTENANCE_FILENAME).exists())
        self.assertEqual(read_bindings(self.home)[1], self.before)

    def test_fifo_binding_records_fail_without_waiting_for_a_writer(self):
        for name in (CURRENT_FILENAME, STAGED_FILENAME, MAINTENANCE_FILENAME):
            with self.subTest(name=name):
                path = self.home / "config" / name
                previous = path.read_bytes() if path.exists() else None
                path.unlink(missing_ok=True)
                os.mkfifo(path, 0o600)
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "branespace", "init", "--home", str(self.home)],
                    cwd=self.source,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("custody is invalid", result.stderr)
                path.unlink()
                if previous is not None:
                    path.write_bytes(previous)
                    path.chmod(0o600)

    def test_successive_revisions_preserve_identity_and_reject_corrupt_predecessor(self):
        self.upgrade(migration=False)
        self.cli("storage-maintain")
        self.upgrade(migration=False)
        self.cli("storage-maintain")
        self.assert_settled(revision=3)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            # Simulate corrupt persisted history outside admitted append-only operations.
            connection.execute("DROP TRIGGER events_no_update")
            connection.execute(
                "UPDATE events SET payload_json=json_set(payload_json, '$.previous_binding_digest', ?) "
                "WHERE event_type='kernel.storage.provider_admitted.v1' "
                "AND json_extract(payload_json, '$.revision')=2",
                ("f" * 64,),
            )
        self.cli("init", expected=1)
        self.cli("storage-maintain", expected=1)

    def test_native_exclusion_survives_each_forward_migration_commit(self):
        self.upgrade()
        self.python("""
import sqlite3, sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.maintenance import maintain_selected_core
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime.provider_selection import run_migrations
home = Path(sys.argv[1])
def inspect_after_commits(connection, migrations):
    result = run_migrations(connection, migrations)
    with closing(sqlite3.connect(database_path(home), timeout=0, isolation_level=None)) as other:
        for sql in ('SELECT count(*) FROM events', 'BEGIN IMMEDIATE'):
            try:
                other.execute(sql)
            except sqlite3.OperationalError as error:
                assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
            else:
                raise AssertionError('Native maintenance exclusion was released across commit')
    return result
with patch('branespace.data_layer.sqlite.runtime.provider_selection.run_migrations', inspect_after_commits):
    maintain_selected_core(home)
""")
        self.assert_settled()


def copy_storage_package(source: Path, engine="sqlite") -> Path:
    package = source / "packaged_storage"
    package.mkdir(parents=True)
    data_layer = Path(__file__).resolve().parents[4] / "branespace/data_layer"
    components = (
        engine,
        "common/authorization_journal",
        "common/agent_custody",
        "common/domain_record_fields",
        "common/relevance",
        "common/memory_corpus",
        "common/transactions",
        "common/native_files",
        "common/runtime",
        "common/sequential",
        "common/tool_results",
    )
    if engine != "sqlite":
        components += ("common/transport",)
    for name in components:
        shutil.copytree(
            data_layer / name,
            package / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    for folder in (package, *(path for path in package.rglob("*") if path.is_dir())):
        (folder / "__init__.py").touch(exist_ok=True)
    for path in package.rglob("*.py"):
        content = path.read_text()
        content = content.replace("branespace.data_layer.", "packaged_storage.")
        path.write_text(content)
    return package


class PackagedStorageFactoryTests(unittest.TestCase):
    """Real adapter code and migrations, independently captured in an artifact.

    This exercises the factory, not native provider admission or feature activation.
    """

    def test_packaged_adapter_initializes_retains_data_and_applies_forward_migration(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as owners:
            root = Path(directory)
            source = root / "source"
            package = copy_storage_package(source)
            home = ensure_home(root / "home")
            destination = home / "data/packaged.sqlite3"
            identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)

            def capture():
                artifact = stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id="fixture.storage.sqlite",
                    source_root=source,
                    artifact_paths=tuple(
                        str(path.relative_to(source))
                        for path in source.rglob("*")
                        if path.is_file()
                    ),
                )
                return snapshot_plugin_runtime_artifact_stage(
                    app_home=home,
                    plugin_id=artifact.plugin_id,
                    runtime_artifact_revision=artifact.runtime_artifact_revision,
                )

            class NoCredentials:
                def read_secret(self, _):
                    raise AssertionError("Local adapter requested a credential")

            def compose(snapshot, revision):
                with runtime_entrypoint_target(
                    "packaged_storage.sqlite.runtime.provider:compose_core_storage",
                    manifest_path=str(snapshot.root_path / "storage-provider.json"),
                    runtime_artifact_snapshot=snapshot,
                ) as (factory, _):
                    services = factory(CoreStorageContext(revision, destination, NoCredentials()))
                    owners.callback(services.close)
                    return services

            original = capture()
            before = CoreStorageRevision(
                identity, 1, original.runtime_artifact_revision.removeprefix("sha256:"), "a" * 64
            )
            first = compose(original, before)
            self.assertFalse(destination.exists())
            with personal_storage_maintenance(home):
                self.assertGreater(first.bootstrap.initialize(identity), 0)
            first.bootstrap.require_ready(identity)
            first.require_revision()
            with first.conversations.session() as session, session.transaction():
                fact = session.events.append(
                    event_type="test.storage.package", actor_id=None, source="fixture", payload={}
                )
            migration = package / "sqlite/migrations/substrate/9999_package_probe.sql"
            migration.write_text("CREATE TABLE package_probe (value TEXT NOT NULL);\n")
            replacement = capture()
            after = CoreStorageRevision(
                identity, 2, replacement.runtime_artifact_revision.removeprefix("sha256:"), "b" * 64
            )
            self.assertNotEqual(before.artifact_digest, after.artifact_digest)
            maintenance = compose(replacement, before)
            with personal_storage_maintenance(home):
                maintenance.require_maintenance_target()
                self.assertEqual(
                    maintenance.maintain(before, after, maintenance.migration_digest()), 1
                )
            reopened = compose(replacement, after)
            reopened.bootstrap.require_ready(identity)
            reopened.require_revision()
            with reopened.conversations.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.events.get_event(fact.id), fact)
            with self.assertRaises(CoreStorageUnavailable):
                first.require_revision()


class NativeStoragePackageFixture:
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "home"
        self.source = self.root / "package"
        self.package = copy_storage_package(self.source)
        self.marker = self.root / "factory-imported"
        factory = self.package / "sqlite/runtime/provider.py"
        factory.write_text(
            factory.read_text() + f"\nPath({str(self.marker)!r}).write_text('imported')\n"
        )
        host = json.loads(self.cli("storage-provider", "host", home=False).stdout)
        self.manifest = {
            "schema": "branespace.core-storage-package.v1",
            "provider_id": "fixture.storage.sqlite",
            "engine": "sqlite",
            "profile": "personal-core.v1",
            "contract_id": host["contract_id"],
            "api_digest": host["api_digest"],
            "factory": "packaged_storage.sqlite.runtime.provider:compose_core_storage",
            "destination_kind": "local-path",
            "destination": "data/external.sqlite3",
            "artifacts": [],
            "dependencies": {},
        }

    def cli(self, *arguments, expected=0, home=True):
        command = [sys.executable, "-B", "-m", "branespace", *arguments]
        if home:
            command.extend(("--home", str(self.home)))
        result = subprocess.run(command, capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def inspect(self):
        self.manifest["artifacts"] = sorted(
            str(path.relative_to(self.source))
            for path in self.source.rglob("*")
            if path.is_file() and path.name != "storage-provider.json"
        )
        (self.source / "storage-provider.json").write_text(json.dumps(self.manifest) + "\n")
        return json.loads(
            self.cli(
                "storage-provider", "inspect", "--package", str(self.source), home=False
            ).stdout
        )["artifact_digest"]

    def admit(self, digest, *, expected=0):
        return self.cli(
            "storage-provider",
            "admit",
            "--package",
            str(self.source),
            "--artifact",
            digest,
            expected=expected,
        )

    def initialize(self):
        digest = self.inspect()
        self.assertFalse(self.marker.exists())
        self.admit(digest)
        self.assertFalse(self.marker.exists())
        self.cli("init", "--storage-provider", self.manifest["provider_id"])
        self.assertTrue(self.marker.exists())
        return read_bindings(self.home)[1]


class NativeStoragePackageTests(NativeStoragePackageFixture, unittest.TestCase):
    def test_admitted_packaged_provider_composes_batched_conversation_titles(self):
        from unittest.mock import patch

        from branespace.app.runtime.storage.selection import select_core_storage
        from tests.support.agents.runs.session_service import verify_native_session_title_page

        before = self.initialize()
        self.assertEqual(before.provider_id, "fixture.storage.sqlite")
        with personal_storage_runtime(self.home), select_core_storage(self.home) as selected:
            provider = selected.conversation_storage()
            with provider.session(readonly=True) as session:
                self.assertNotEqual(
                    type(session.conversations).__module__.split(".")[:2],
                    ["branespace", "data_layer"],
                )
                ownership_module = type(session.ownership).__module__
                self.assertNotIn(ownership_module, sys.modules)
                store = session.conversations
                namespace = type(store).get_private_session.__globals__
                current = namespace["private_session_readers_current"]
                pins = namespace["_PRIVATE_SESSION_READERS"]
                base = namespace["SQLiteAgentSessionTurnStore"]
                self.assertTrue(current(store, pins))
                with patch.object(base, "get_session", wraps=base.get_session):
                    self.assertFalse(current(store, pins))
                self.assertTrue(current(store, pins))
            verify_native_session_title_page(self, provider, self.home)
            self.assertNotIn(ownership_module, sys.modules)
            # The service borrows its selected owner; service close cannot close
            # the packaged runtime or silently create the bundled SQLite home.
            with provider.session(readonly=True) as session, session.read_snapshot():
                self.assertGreater(session.events.head_sequence(), 0)
            self.assertFalse(database_path(self.home).exists())
        with self.assertRaises(ConversationStorageError), provider.session(readonly=True):
            self.fail("A retained provider reopened after its selected owner closed.")

    def test_first_packaged_turn_reads_its_owned_history_after_the_factory_closes(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionNotFound
        from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
        from tests.support.agents.runs.session_service import (
            AUTHORITY_SCOPE,
            configured_service,
            create_and_submit,
        )

        self.home = self.root / ".branespace"
        self.initialize()
        service, preset_id, revision = configured_service(self.root)
        self.addCleanup(service.close)
        submitted = create_and_submit(
            service, preset_id=preset_id, preset_revision=revision, suffix="packaged"
        )
        generation = new_worker_generation_id()
        claimed = service.claim_next_turn(generation_id=generation)
        self.assertEqual(claimed.turn_id, submitted.turn_id)
        history = service.read_bounded_conversation_history(
            claimed=claimed,
            generation_id=generation,
            authority_revalidator=lambda session, scope: session.require_participants(scope),
        )
        self.assertEqual(history.messages, ())
        self.assertEqual(
            service.read_submitted_text_blocks(claimed=claimed, generation_id=generation),
            ("goal-packaged",),
        )
        other = service.create_session(
            command_origin="local.http", authority_scope=AUTHORITY_SCOPE, idempotency_key="other"
        )
        with self.assertRaises(AgentSessionNotFound):
            service.get_turn(session_id=other.session.session_id, turn_id=submitted.turn_id)
        self.assertFalse(database_path(self.home).exists())

    def test_actual_cli_initializes_reopens_and_maintains_an_external_adapter(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        before = self.initialize()
        self.cli("init")
        self.assertEqual(read_bindings(self.home)[1], before)
        with (
            personal_storage_runtime(self.home),
            select_core_storage(self.home) as original,
            original.conversation_storage().session() as session,
            session.transaction(),
        ):
            fact = session.events.append(
                event_type="test.external.storage", actor_id=None, source="fixture", payload={}
            )
        migration = self.package / "sqlite/migrations/substrate/9999_admission_probe.sql"
        migration.write_text("CREATE TABLE admission_probe (value TEXT NOT NULL);\n")
        artifact = self.inspect()
        self.admit(artifact)
        from branespace.app.runtime.custody.storage import inspect_selected_core_update

        candidate = replace(before, artifact_digest=artifact, selection_revision=2)
        inspection = inspect_selected_core_update(
            self.home.resolve(), before=before, after=candidate
        )
        self.assertEqual(
            tuple(item.name for item in inspection.storage.pending), ("admission_probe",)
        )
        self.assertEqual(read_bindings(self.home)[1], before)
        self.cli("dev", expected=1)
        self.assertIn("Forward migrations applied this run: 1", self.cli("storage-maintain").stdout)
        after = read_bindings(self.home)[1]
        self.assertEqual(after.identity, before.identity)
        self.assertEqual(after.selection_revision, 2)
        self.cli("init")
        with (
            personal_storage_runtime(self.home),
            select_core_storage(self.home) as selected,
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.events.get_event(fact.id), fact)
        self.cli("init", "--storage-provider", "fixture.different", expected=1)
        self.assertEqual(read_bindings(self.home)[1], after)

    def test_api_dependency_and_digest_mismatches_never_execute_package_code(self):
        correct_api = self.manifest["api_digest"]
        self.manifest["api_digest"] = "0" * 64
        self.admit(self.inspect(), expected=1)
        self.manifest["api_digest"] = correct_api
        self.manifest["dependencies"] = {"branespace-fixture-unavailable": "1.0"}
        self.admit(self.inspect(), expected=1)
        self.manifest["dependencies"] = {}
        self.inspect()
        self.admit("0" * 64, expected=1)
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.home / "config/core-storage.packages.json").exists())
        self.assertFalse((self.home / "config/core-storage.json").exists())

    def test_runtime_exclusion_and_pending_maintenance_protect_package_replacement(self):
        from branespace.app.runtime.storage.selection import _selected_provider
        from branespace.bootstrap.storage.maintenance import (
            CoreStorageMaintenance,
            stage_maintenance,
        )
        from branespace.bootstrap.storage.packages import read_package_pin

        before = self.initialize()
        entry = self.package / "sqlite/runtime/provider.py"
        entry.write_text(entry.read_text() + "\n# replacement\n")
        digest = self.inspect()
        with personal_storage_runtime(self.home):
            self.admit(digest, expected=1)
        self.assertEqual(
            read_package_pin(self.home, before.provider_id).artifact_digest, before.artifact_digest
        )
        self.admit(digest)
        after = replace(before, artifact_digest=digest, selection_revision=2)
        with (
            personal_storage_maintenance(self.home),
            closing(
                _selected_provider(after, self.home).compose(self.home, after, None)
            ) as services,
        ):
            stage_maintenance(
                self.home, CoreStorageMaintenance(before, after, services.migration_digest())
            )
        entry.write_text(entry.read_text() + "\n# a different target\n")
        self.admit(self.inspect(), expected=1)
        self.assertEqual(read_package_pin(self.home, before.provider_id).artifact_digest, digest)
        self.cli("storage-maintain")
        self.assertEqual(read_bindings(self.home)[1], after)

    def test_tampered_stage_is_rejected_before_new_process_import(self):
        before = self.initialize()
        self.marker.unlink()
        path = (
            self.home
            / "runtime_artifacts"
            / before.artifact_digest
            / "packaged_storage/sqlite/runtime/provider.py"
        )
        path.chmod(0o600)
        path.write_text(path.read_text() + "\n# tampered\n")
        path.chmod(0o400)
        self.cli("dev", expected=1)
        self.assertFalse(self.marker.exists())
        self.assertEqual(read_bindings(self.home)[1], before)

    def test_provider_destination_contract_cannot_change_during_replacement(self):
        before = self.initialize()
        pins = json.loads(self.cli("storage-provider", "list").stdout)
        self.assertEqual(pins[0]["artifact_digest"], before.artifact_digest)
        self.manifest["destination"] = "data/another.sqlite3"
        self.admit(self.inspect(), expected=1)
        self.assertEqual(json.loads(self.cli("storage-provider", "list").stdout), pins)
        self.cli("init")
        self.assertEqual(read_bindings(self.home)[1], before)

    def test_adapter_rejects_coordinate_input_before_persistence(self):
        self.source = self.root / "remote-package"
        self.package = copy_storage_package(self.source, "postgresql")
        factory = self.package / "postgresql/runtime/provider.py"
        factory.write_text(
            factory.read_text()
            + "\nfrom pathlib import Path\n"
            + f"Path({str(self.marker)!r}).write_text('imported')\n"
        )
        self.manifest.update(
            provider_id="fixture.storage.postgresql",
            engine="postgresql",
            factory="packaged_storage.postgresql.runtime.provider:compose_core_storage",
            destination_kind="coordinates",
            destination="config/core-storage.destination.json",
        )
        self.admit(self.inspect())
        destination = self.root / "destination.json"
        sentinel = "fixture-password-must-not-be-published"
        destination.write_text(json.dumps({"password": sentinel}))
        destination.chmod(0o600)
        result = self.cli(
            "init",
            "--storage-provider",
            self.manifest["provider_id"],
            "--destination",
            str(destination),
            expected=1,
        )
        self.assertTrue(self.marker.exists())
        self.assertNotIn(sentinel, result.stdout + result.stderr)
        self.assertFalse((self.home / "config/core-storage.destination.json").exists())
        self.assertFalse((self.home / "config/core-storage.staged.json").exists())

    def test_private_host_imports_are_rejected_during_inert_inspection(self):
        self.inspect()
        entry = self.package / "sqlite/runtime/provider.py"
        entry.write_text(
            entry.read_text() + "\nfrom branespace.bootstrap.storage.files import read_bindings\n"
        )
        result = self.cli(
            "storage-provider", "inspect", "--package", str(self.source), expected=1, home=False
        )
        self.assertIn("private Core module", result.stderr)
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.home.exists())


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"),
    "requires disposable TLS PostgreSQL fixture",
)
class NativePostgreSQLPackageTests(tls.PostgreSQLTLSFixture, unittest.TestCase):
    def cli(self, command, *arguments, expected=0, home=True):
        invocation = [sys.executable, "-B", "-m", "branespace", command, *arguments]
        if home:
            invocation.extend(("--home", str(self.home)))
        result = subprocess.run(
            invocation,
            cwd=self.source,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        for name in ("BRANESPACE_BOOT_OPERATOR", "BRANESPACE_BOOT_RUNTIME"):
            if secret := self.env.get(name):
                self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def test_actual_cli_initializes_restarts_and_maintains_packaged_postgresql(self):
        from importlib.metadata import version

        source = self.root / "provider"
        package = copy_storage_package(source, "postgresql")
        host = json.loads(self.cli("storage-provider", "host", home=False).stdout)
        manifest = {
            "schema": "branespace.core-storage-package.v1",
            "provider_id": "fixture.storage.postgresql",
            "engine": "postgresql",
            "profile": "personal-core.v1",
            "contract_id": host["contract_id"],
            "api_digest": host["api_digest"],
            "factory": "packaged_storage.postgresql.runtime.provider:compose_core_storage",
            "destination_kind": "coordinates",
            "destination": "config/core-storage.destination.json",
            "dependencies": {"psycopg": version("psycopg")},
        }

        def admit():
            manifest["artifacts"] = sorted(
                str(path.relative_to(source))
                for path in source.rglob("*")
                if path.is_file() and path.name != "storage-provider.json"
            )
            (source / "storage-provider.json").write_text(json.dumps(manifest) + "\n")
            inspected = json.loads(
                self.cli("storage-provider", "inspect", "--package", str(source), home=False).stdout
            )
            self.cli(
                "storage-provider",
                "admit",
                "--package",
                str(source),
                "--artifact",
                inspected["artifact_digest"],
            )

        admit()
        self.cli(
            "init",
            "--storage-provider",
            manifest["provider_id"],
            "--destination",
            str(self.setup_file),
        )
        before = read_bindings(self.home)[1]
        self.assertEqual(before.provider_id, manifest["provider_id"])
        self.python("""
import json,sys
from pathlib import Path
from branespace.app.runtime.storage.selection import select_core_storage
home=Path(sys.argv[1])
with select_core_storage(home) as selected:
    with selected.conversation_storage().session() as storage, storage.transaction():
        principal=storage.local_identity.read().principal_id
        fact=storage.events.append(event_type='test.packaged.postgresql', actor_id=None,
                                   source='fixture', payload={})
(home/'proof.json').write_text(json.dumps({'principal':principal, 'event':fact.id}))
""")
        operator = self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.cli("init")
        readback = """
import json,sys
from pathlib import Path
from fastapi.testclient import TestClient
from unittest.mock import patch
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.application.main import create_server_app
home=Path(sys.argv[1]); proof=json.loads((home/'proof.json').read_text())
with select_core_storage(home) as selected:
    with selected.conversation_storage().session(readonly=True) as storage, storage.read_snapshot():
        assert storage.events.get_event(proof['event']).event_type=='test.packaged.postgresql'
with patch('branespace.app.server.application.main._generate_http_command_authority_secret',
           return_value='disposable-package-proof'), TestClient(create_server_app(app_home=home)) as client:
    response=client.get('/api/v1/identity/local', headers={'Authorization':'Bearer disposable-package-proof'})
    assert response.status_code==200,response.text
    assert response.json()['principal_id']==proof['principal']
"""
        self.python(readback)
        migration = package / "postgresql/migrations/substrate/9999_package_probe.sql"
        migration.write_text("CREATE TABLE package_probe (value TEXT NOT NULL);\n")
        admit()
        self.cli("dev", expected=1)
        self.env["BRANESPACE_BOOT_OPERATOR"] = operator
        self.assertIn("Forward migrations applied this run: 1", self.cli("storage-maintain").stdout)
        after = read_bindings(self.home)[1]
        self.assertEqual(after.identity, before.identity)
        self.assertEqual(after.selection_revision, 2)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.cli("init")
        self.python(readback)
        self.assertEqual(read_bindings(self.home)[1], after)


class StorageDestinationTests(unittest.TestCase):
    def test_postgresql_owns_defaults_without_accepting_extra_or_noncanonical_fields(self):
        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination

        fields = dict(
            host="127.0.0.1",
            port=5432,
            database="fixture",
            namespace="core_fixture",
            runtime_user="runtime",
            operator_user="operator",
            runtime_secret_ref="env:FIXTURE_RUNTIME",
            operator_secret_ref="env:FIXTURE_OPERATOR",
            tls_root_certificate="/fixture/ca.crt",
            tls_root_sha256="0" * 64,
        )

        def canonical(value):
            return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()

        target = PostgreSQLCoreDestination.from_bytes(canonical(fields))
        self.assertEqual(PostgreSQLCoreDestination.from_bytes(target.to_bytes()), target)
        for raw in (
            canonical({**fields, "password": "must-not-persist"}),
            canonical({**fields, "schema": "unknown"}),
            json.dumps(fields).encode(),
            canonical(fields).replace(b"{", b'{"host":"other",', 1),
        ):
            with self.subTest(raw=raw), self.assertRaises(CoreStorageUnavailable):
                PostgreSQLCoreDestination.from_bytes(raw)


class CoreStorageRuntimeCustodyTests(unittest.TestCase):
    def test_shared_and_exclusive_custody_intersect_and_preserve_body_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "home")
            with (
                personal_storage_runtime(home),
                personal_storage_runtime(home),
                self.assertRaises(CoreStorageUnavailable),
                personal_storage_maintenance(home),
            ):
                self.fail("maintenance entered a live runtime")
            with (
                personal_storage_maintenance(home),
                self.assertRaises(CoreStorageUnavailable),
                personal_storage_runtime(home),
            ):
                self.fail("runtime entered maintenance")
            error = OSError("operation-owned error")
            with self.assertRaises(OSError) as raised, personal_storage_runtime(home):
                raise error
            self.assertIs(raised.exception, error)
            with personal_storage_maintenance(home):
                pass

    def test_indirect_or_public_runtime_lock_is_never_admitted(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "home")
            with personal_storage_runtime(home):
                pass
            lock = home / "config/core-runtime.lock"
            os.chmod(lock, 0o644)
            with self.assertRaises(CoreStorageUnavailable), personal_storage_runtime(home):
                pass
            os.chmod(lock, 0o600)
            os.link(lock, home / "config/other.lock")
            with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
                pass
