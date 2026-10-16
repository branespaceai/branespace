"""Application backup/restore admission, local snapshots and selected captain CLI.

The test-only utility transport executes pg17.11 inside the disposable server's
container. This is not production host executable or Better Auth qualification.
"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg import sql

from branespace.app.cli.main import main
from branespace.app.runtime.managed_service.composition import open_managed_operator
from branespace.app.runtime.managed_service.configuration import load_service_configuration
from branespace.app.runtime.storage import managed_restore
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
    record_message_graph_in_current_transaction,
)
from branespace.app.services.agents.runs.managed.turns import brane_registry, node_registry
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.storage.history import HistoryAnchorLease
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    ManagedPendingInputCapture,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import NodeAuthorityScope
from branespace.kernel.domain.substrate.objects import ObjectId, StoredObject
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT,
)
from tests.integration.governance.managed_access.issuer_fixture import ProtocolIssuer
from tests.integration.governance.managed_service.test_configuration import configuration_payload
from tests.integration.substrate.restore.native.native_tools_fixture import DockerPostgreSQLTools
from tests.integration.substrate.runtime import test_managed_storage_bootstrap as native
from tests.support.substrate.structured_content import create_managed_command


class PersonalSnapshotAdmissionTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        initialize_selected_core(self.home)
        self.snapshot = self.root / "snapshot"

    def cli(self, *arguments, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "branespace", *map(str, arguments)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def create(self):
        return self.cli(
            "backup",
            "create",
            "--home",
            self.home,
            "--destination",
            self.snapshot,
            "--confirm-stopped",
        )

    def test_public_round_trip_retains_selected_storage_and_offline_identity(self):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.bootstrap.storage.files import read_bindings

        with select_core_storage(self.home).conversation_storage().session(readonly=True) as store:
            principal = store.local_identity.read()
        before = read_bindings(self.home)
        self.create()
        self.cli("backup", "verify", "--snapshot", self.snapshot)
        restored = self.root / "restored"
        self.cli("backup", "restore", "--snapshot", self.snapshot, "--home", restored)
        self.assertEqual(read_bindings(restored), before)
        with select_core_storage(restored).conversation_storage().session(readonly=True) as store:
            self.assertEqual(store.local_identity.read(), principal)
        self.assertIn("Core storage: sqlite (ready)", self.cli("doctor", "--home", restored).stdout)

    def test_live_runtime_prevents_creation_and_release_allows_it(self):
        from branespace.bootstrap.storage.runtime import personal_storage_runtime

        with personal_storage_runtime(self.home):
            result = self.cli(
                "backup",
                "create",
                "--home",
                self.home,
                "--destination",
                self.snapshot,
                "--confirm-stopped",
                expected=1,
            )
            self.assertIn("runtime or maintenance is active", result.stderr)
            self.assertFalse(self.snapshot.exists())
        self.create()

    def test_creation_keeps_runtime_excluded_until_snapshot_publication_finishes(self):
        from branespace.app.services.backups import commands

        original = commands._fsync_published_parent
        attempts = []

        def during_publication(*args, **kwargs):
            self.assertTrue(self.snapshot.is_dir())
            result = self.cli("dev", "--home", self.home, expected=1)
            self.assertIn("runtime or maintenance is active", result.stderr)
            attempts.append(result.returncode)
            return original(*args, **kwargs)

        with patch.object(commands, "_fsync_published_parent", side_effect=during_publication):
            commands.create_node_snapshot(
                app_home=self.home, destination=self.snapshot, node_is_stopped=True
            )
        self.assertEqual(attempts, [1])
        self.cli("dev", "--home", self.home)

    def test_source_requires_its_own_canonical_database_identity(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core

        other = self.root / "other"
        initialize_selected_core(other)
        shutil.copy2(other / "data/branespace.sqlite3", self.home / "data/branespace.sqlite3")
        result = self.cli(
            "backup",
            "create",
            "--home",
            self.home,
            "--destination",
            self.snapshot,
            "--confirm-stopped",
            expected=1,
        )
        self.assertIn("node database custody", result.stderr)
        self.assertFalse(self.snapshot.exists())

    def test_source_without_runtime_custody_is_rejected_without_creating_a_lock(self):
        from branespace.bootstrap.storage.runtime import RUNTIME_LOCK_FILENAME

        lock = self.home / "config" / RUNTIME_LOCK_FILENAME
        lock.unlink()
        self.cli(
            "backup",
            "create",
            "--home",
            self.home,
            "--destination",
            self.snapshot,
            "--confirm-stopped",
            expected=1,
        )
        self.assertFalse(lock.exists())
        self.assertFalse(self.snapshot.exists())

    def test_failed_capture_releases_runtime_custody_and_removes_its_stage(self):
        from branespace.app.services.backups import commands
        from branespace.app.services.backups.dtos import NodeSnapshotError

        before = set(self.root.iterdir())
        with (
            patch.object(
                commands,
                "_materialize_tree",
                side_effect=NodeSnapshotError("injected copy failure"),
            ),
            self.assertRaisesRegex(NodeSnapshotError, "injected copy failure"),
        ):
            commands.create_node_snapshot(
                app_home=self.home, destination=self.snapshot, node_is_stopped=True
            )
        self.assertEqual(set(self.root.iterdir()), before)
        self.cli("dev", "--home", self.home)
        self.create()

    def test_unsettled_maintenance_is_rejected_in_both_source_and_inert_archive(self):
        from branespace.bootstrap.storage.files import read_bindings
        from branespace.bootstrap.storage.maintenance import (
            MAINTENANCE_FILENAME,
            CoreStorageMaintenance,
            stage_maintenance,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        self.create()
        current = read_bindings(self.home)[1]
        intent = CoreStorageMaintenance(
            current, replace(current, selection_revision=2, artifact_digest="f" * 64), "d" * 64
        )
        with personal_storage_maintenance(self.home):
            stage_maintenance(self.home, intent)
        rejected = self.root / "unsettled"
        result = self.cli(
            "backup",
            "create",
            "--home",
            self.home,
            "--destination",
            rejected,
            "--confirm-stopped",
            expected=1,
        )
        self.assertIn("requires a settled Core storage selection", result.stderr)
        self.assertFalse(rejected.exists())
        shutil.copy2(
            self.home / "config" / MAINTENANCE_FILENAME,
            self.snapshot / "home/config" / MAINTENANCE_FILENAME,
        )
        self._rehash(self.snapshot)
        self.cli("backup", "verify", "--snapshot", self.snapshot, expected=1)
        restored = self.root / "restored"
        self.cli("backup", "restore", "--snapshot", self.snapshot, "--home", restored, expected=1)
        self.assertFalse(restored.exists())

    def test_inert_payload_must_prove_its_exact_settled_selection(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core
        from branespace.bootstrap.storage.files import (
            CURRENT_FILENAME,
            STAGED_FILENAME,
            read_bindings,
        )

        other = self.root / "other"
        initialize_selected_core(other)
        foreign = read_bindings(other)[1]
        current = read_bindings(self.home)[1]
        remote = replace(
            current,
            provider_id="branespace.storage.postgresql.bundled",
            destination="core-destination",
            destination_digest="d" * 64,
        )
        self.create()
        cases = (
            ("foreign", foreign.initial_binding, foreign),
            ("remote", remote.initial_binding, remote),
            (
                "managed",
                replace(current, profile="managed-core.model-only.v1"),
                replace(current, profile="managed-core.model-only.v1"),
            ),
            (
                "unknown_provider",
                replace(current, provider_id="fixture.storage.other"),
                replace(current, provider_id="fixture.storage.other"),
            ),
            (
                "unproven_revision",
                current.initial_binding,
                replace(current, selection_revision=2, artifact_digest="f" * 64),
            ),
            ("staged_only", current.initial_binding, None),
        )
        for name, staged, selected in cases:
            with self.subTest(name=name):
                candidate = self.root / ("snapshot-" + name)
                shutil.copytree(self.snapshot, candidate)
                payload = candidate / "home"
                (payload / "config" / STAGED_FILENAME).write_bytes(staged.to_bytes())
                path = payload / "config" / CURRENT_FILENAME
                if selected is None:
                    path.unlink()
                else:
                    path.write_bytes(selected.to_bytes())
                self._rehash(candidate)
                self.cli("backup", "verify", "--snapshot", candidate, expected=1)
                target = self.root / ("restored-" + name)
                self.cli("backup", "restore", "--snapshot", candidate, "--home", target, expected=1)
                self.assertFalse(target.exists())

    def test_verification_preserves_archive_bytes_and_file_metadata(self):
        self.create()

        def inventory():
            return {
                str(path.relative_to(self.snapshot)): (
                    path.stat().st_ino,
                    path.stat().st_size,
                    path.stat().st_mtime_ns,
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                )
                for path in self.snapshot.rglob("*")
                if path.is_file()
            }

        before = inventory()
        self.cli("backup", "verify", "--snapshot", self.snapshot)
        self.assertEqual(inventory(), before)

    def _rehash(self, snapshot):
        manifest_path = snapshot / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        files = []
        payload = snapshot / "home"
        for path in sorted(payload.rglob("*")):
            if not path.is_file():
                continue
            raw = path.read_bytes()
            files.append(
                {
                    "path": path.relative_to(payload).as_posix(),
                    "mode": f"{path.stat().st_mode & 0o777:04o}",
                    "size_bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            )
        manifest["files"] = files
        manifest_path.chmod(0o600)
        manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n")
        manifest_path.chmod(0o400)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_CONTAINER"),
    "requires explicit disposable TLS PostgreSQL and its native-utility container",
)
class ManagedRestoreApplicationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = native.ManagedStorageBootstrapTests()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.root = self.fixture.root.resolve()
        self.home = self.root / "home"
        self.configuration = self.root / "service.json"
        self.issuer = ProtocolIssuer(tls=True)
        self.addCleanup(self.issuer.close)
        payload = configuration_payload()
        self.issuer.resource = payload["public_origin"] + "/api"
        payload["issuer"].update(
            issuer=self.issuer.url,
            discovery_url=self.issuer.url + "/.well-known/openid-configuration",
            client_id=self.issuer.client_id,
            tls_ca_file=self.issuer.ca_file,
        )
        self.configuration.write_text(json.dumps(payload))
        self.configuration.chmod(0o600)
        self.enterContext(patch.dict(os.environ, self.fixture.env))
        self.tools = DockerPostgreSQLTools(
            self.fixture.operator,
            container=os.environ["BRANESPACE_TEST_POSTGRES_TLS_CONTAINER"],
        )
        self.initialize()
        self.enterContext(
            patch.object(
                type(self.selected().restoration_storage()), "_tools", return_value=self.tools
            )
        )
        self.member = self.command("identity", "provision", "--subject", "alice")
        self.scope = PrincipalScope(self.member["principal_id"], self.member["private_space_id"])
        self.objects = LocalObjectStore(root=self.home / "objects")
        self.message_content = prepare_text_blocks_content(("Synthetic retained private message",))
        selected = self.selected()
        with self.writer() as (session, scope):
            command = create_managed_command(session, scope, text="Synthetic retained input")
            self.content = canonical_json_bytes(command.payload())
            self.body = StoredObject(ObjectId.from_bytes(self.content), len(self.content))
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.scope,
                clock=lambda: datetime.now(UTC),
                authority_scope="restore-rehearsal",
                idempotency_key=str(uuid4()),
            )
            self.conversation_id = conversation.conversation_id
            self.message = record_message_graph_in_current_transaction(
                registry=brane_registry(session),
                scope=scope,
                conversation_id=self.conversation_id,
                content=self.message_content,
                content_store=session.structured_content,
                actor_id=self.scope.principal_id,
            )
            authority = NodeAuthorityScope(
                selected.identity.store_id,
                selected.identity.history_id,
                payload["issuer"]["context_id"],
                self.scope,
            )
            node = node_registry(session).enroll(
                authority,
                credential_id=str(uuid4()),
                verifier_digest="b" * 64,
                actor_id="local.node.operator",
                scope=scope,
            )
            pending = PendingInput(
                str(uuid4()),
                self.conversation_id,
                "queue",
                1,
                "pending",
                1,
                self.body.object_id.value,
                "d" * 64,
            )
            capture = ManagedPendingInputCapture(
                pending.input_id,
                self.conversation_id,
                authority,
                node.node_id,
                node.enrollment_event_id,
            )
            session.pending_inputs.create(pending, capture, command=command, scope=scope)
            self.pending = pending
        self.sentinel = "cohost_id_" + uuid4().hex
        with open_connection(self.fixture.operator) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.sentinel)))
            connection.execute(
                sql.SQL("CREATE TABLE {}.accounts(subject TEXT PRIMARY KEY)").format(
                    sql.Identifier(self.sentinel)
                )
            )
            connection.execute(
                sql.SQL("INSERT INTO {}.accounts VALUES (%s)").format(
                    sql.Identifier(self.sentinel)
                ),
                ("unrewound-identity",),
            )
        self.addCleanup(self.drop_sentinel)

    def initialize(self):
        self.command("init", "--destination", str(self.fixture.setup_file), configuration=False)

    def drop_sentinel(self):
        with open_connection(self.fixture.operator) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.sentinel))
            )

    def command(self, *arguments, configuration=True, expected=0):
        output, errors = io.StringIO(), io.StringIO()
        values = ["managed-service", *arguments, "--home", str(self.home)]
        if configuration:
            values.extend(("--configuration", str(self.configuration)))
        with redirect_stdout(output), redirect_stderr(errors):
            result = main(values)
        self.assertEqual(result, expected, errors.getvalue())
        for value in (
            self.fixture.env["BRANESPACE_BOOT_OPERATOR"],
            self.fixture.env["BRANESPACE_BOOT_RUNTIME"],
        ):
            self.assertNotIn(value, output.getvalue() + errors.getvalue())
        return json.loads(output.getvalue()) if result == 0 else errors.getvalue()

    def selected(self):
        return select_managed_core_storage(self.home, vault=default_secret_vault_registry())

    @contextmanager
    def writer(self):
        with (
            open_managed_operator(home=self.home, configuration_file=self.configuration) as owner,
            owner.storage.session() as session,
            owner.namespace.admission(session),
            session.transaction() as scope,
        ):
            owner.namespace.validate_transaction(session, scope)
            yield session, scope

    def backup(self):
        self.command("drain")
        result = self.command(
            "backup",
            "create",
            "--directory",
            str(self.root / "backup"),
            "--admission-directory",
            str(self.root / "anchor"),
            "--native-tool-directory",
            "/unused-test-transport",
        )
        self.assertEqual(result["object_count"], 0)
        self.command("resume")
        self.before = self.selected()
        self.command("identity", "revoke", "--subject", "alice", "--expected-revision", "1")
        self.command("drain")
        return result

    def command_bytes(self, record=None):
        record = self.pending if record is None else record
        with (
            self.selected().runtime_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            command = session.managed_input_content.read(
                brane_id=record.input_id, object_id=ObjectId(record.command_object_id)
            )
            return canonical_json_bytes(command.payload())

    def prepare(self, name="safety"):
        return self.command(
            "restore",
            "prepare",
            "--backup-directory",
            str(self.root / "backup"),
            "--safety-directory",
            str(self.root / name),
            "--native-tool-directory",
            "/unused-test-transport",
        )

    def apply(self, record, *, expected=0):
        return self.command(
            "restore",
            "apply",
            "--intent",
            record["restore_id"],
            "--review-digest",
            record["review_digest"],
            "--native-tool-directory",
            "/unused-test-transport",
            expected=expected,
        )

    def mount(self):
        selected = self.selected()
        handle = selected.operator_namespace().start_service()
        self.addCleanup(handle.close)
        self.history = selected.history_binding.admission
        self.store_id = selected.identity.store_id
        configuration = load_service_configuration(self.configuration)
        app = create_managed_asgi_app(
            endpoint=ManagedConversationApplication(
                storage=selected.runtime_storage(),
                namespace=handle,
                authentication=ManagedAccessTokenVerifier(configuration.issuer.oidc()),
                objects=self.objects,
            ),
            public_origin=configuration.public_origin,
        )
        self.client = TestClient(app, base_url=configuration.public_origin)
        self.addCleanup(self.client.close)

    def read_private(self, issued_at):
        return self.client.get(
            "/api/managed/v1/conversations/" + self.conversation_id,
            headers={
                "Authorization": "Bearer "
                + self.issuer.access_token(
                    changes={"sub": "alice", "iat": issued_at, "exp": issued_at + 300}
                ),
                "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
                "Branespace-Store": self.store_id,
                "Branespace-History": self.history.history_id,
            },
        )

    def test_backup_restore_cli_reconfirms_private_read_and_preserves_id_schema(self):
        self.backup()
        record = self.prepare()
        review = self.command(
            "restore", "inspect", "--intent", record["restore_id"], "--limit", "1"
        )
        self.assertTrue(review["admission_matches"])
        self.assertEqual(review["review_digest"], record["review_digest"])
        restored = self.apply(record)
        self.assertEqual(restored["phase"], "settled")
        self.assertNotEqual(restored["new_history_id"], restored["departed_history_id"])
        with self.assertRaises(CoreStorageUnavailable), self.before.runtime_storage().session():
            self.fail("old selected history reopened")
        self.mount()
        cutoff = record["cutover_iat"]
        while int(time.time()) <= cutoff:
            time.sleep(0.02)
        self.assertEqual(self.read_private(cutoff + 1).json(), {"detail": "membership_required"})
        self.command("identity", "activate", "--subject", "alice", "--expected-revision", "1")
        self.assertEqual(self.read_private(cutoff + 1).json(), {"detail": "membership_required"})
        self.command("identity", "revoke", "--subject", "alice", "--expected-revision", "1")
        renewed = self.command(
            "identity", "activate", "--subject", "alice", "--expected-revision", "2"
        )
        self.assertEqual(renewed["principal_id"], self.scope.principal_id)
        self.assertEqual(self.read_private(cutoff).json(), {"detail": "authentication_required"})
        response = self.read_private(cutoff + 1)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["conversation_id"], self.conversation_id)
        self.assertEqual(self.command_bytes(), self.content)
        self.assertFalse(self.objects.exists(self.body.object_id))
        with open_connection(self.fixture.operator) as connection:
            self.assertEqual(
                connection.execute(
                    sql.SQL("SELECT subject FROM {}.accounts").format(sql.Identifier(self.sentinel))
                ).fetchone()["subject"],
                "unrewound-identity",
            )

    def test_unadmitted_preparation_discovery_never_enters_native_replacement(self):
        self.backup()
        with (
            patch.object(
                HistoryAnchorLease,
                "close_admission",
                side_effect=OSError("synthetic closure fault"),
            ),
            self.assertRaises(OSError),
        ):
            managed_restore.prepare_managed_restore(
                home=self.home,
                configuration_file=self.configuration,
                backup_directory=self.root / "backup",
                safety_directory=self.root / "unadmitted",
                native_tool_directory=self.root,
            )
        inventory = self.command("restore", "inspect")
        self.assertEqual(inventory["total"], 1)
        entry = inventory["entries"][0]
        self.assertFalse(entry["admission_matches"])
        record = self.command("restore", "inspect", "--intent", entry["restore_id"])
        with patch.object(type(self.before.restoration_storage()), "restoration") as dispatch:
            self.apply(record, expected=1)
            dispatch.assert_not_called()
        self.assertEqual(self.before.operator_namespace().inspect()[1], "draining")
        fresh = self.prepare("fresh-safety")
        self.assertNotEqual(fresh["restore_id"], record["restore_id"])
        self.assertEqual(self.apply(fresh)["phase"], "settled")

    def test_lost_native_ack_reconciles_without_replacement_replay(self):
        self.backup()
        record = self.prepare()
        native_run = DockerPostgreSQLTools._run
        dispatches = []

        def lost_ack(owner, kind, arguments, **options):
            result = native_run(owner, kind, arguments, **options)
            if kind == "pg_restore" and "--single-transaction" in arguments:
                dispatches.append(1)
                raise ConnectionError("synthetic committed acknowledgment loss")
            return result

        with patch.object(DockerPostgreSQLTools, "_run", lost_ack):
            self.apply(record, expected=1)
        inspection = self.command("restore", "inspect", "--intent", record["restore_id"])
        self.assertEqual(inspection["phase"], "entered")
        with patch.object(DockerPostgreSQLTools, "_run", side_effect=AssertionError("replay")):
            self.apply(record, expected=1)
            settled = self.command("restore", "reconcile", "--intent", record["restore_id"])
        self.assertEqual(settled["phase"], "settled")
        self.assertEqual(dispatches, [1])

    def test_interrupted_finalization_keeps_admission_closed_until_readback_without_native_replay(
        self,
    ):
        self.backup()
        record = self.prepare()
        newer = self.objects.put(b"newer unreferenced retained object").object_id
        restore_objects = managed_restore.restore_objects

        def interrupted_finalization(*args, **kwargs):
            restore_objects(*args, **kwargs)
            raise OSError("synthetic finalization interruption")

        with patch.object(managed_restore, "restore_objects", interrupted_finalization):
            self.apply(record, expected=1)
        inspection = self.command("restore", "inspect", "--intent", record["restore_id"])
        self.assertEqual(inspection["phase"], "published")
        self.assertTrue(inspection["admission_matches"])
        with self.assertRaises(CoreStorageUnavailable):
            self.selected()
        self.command("resume", expected=1)
        with patch.object(DockerPostgreSQLTools, "_run", side_effect=AssertionError("replay")):
            settled = self.command("restore", "reconcile", "--intent", record["restore_id"])
            repeated = self.command("restore", "reconcile", "--intent", record["restore_id"])
        self.assertEqual(settled, repeated)
        self.assertEqual(settled["phase"], "settled")
        self.assertEqual(self.command_bytes(), self.content)
        self.assertFalse(self.objects.exists(self.body.object_id))
        self.assertEqual(self.objects.get(newer), b"newer unreferenced retained object")

    def test_damaged_archive_stays_unentered_until_explicit_corrected_apply(self):
        self.backup()
        record = self.prepare()
        archive = self.root / "backup/core.dump"
        original = archive.read_bytes()
        archive.write_bytes(b"invalid archive")
        self.apply(record, expected=1)
        inspection = self.command("restore", "inspect", "--intent", record["restore_id"])
        self.assertEqual(inspection["phase"], "prepared")
        with self.assertRaises(CoreStorageUnavailable):
            self.selected()
        archive.write_bytes(original)
        self.assertEqual(self.apply(record)["phase"], "settled")

    def test_tool_qualification_failure_keeps_replacement_unentered(self):
        self.backup()
        record = self.prepare()
        with patch.object(
            DockerPostgreSQLTools,
            "qualify",
            side_effect=CoreStorageUnavailable("synthetic unsupported native tool version"),
        ):
            self.apply(record, expected=1)
        inspection = self.command("restore", "inspect", "--intent", record["restore_id"])
        self.assertEqual(inspection["phase"], "prepared")
        self.assertEqual(self.apply(record)["phase"], "settled")


class PackagedManagedRestoreApplicationTests(ManagedRestoreApplicationTests):
    """Repeat the full custody workflow through independently captured adapter code."""

    def initialize(self):
        from importlib.metadata import version

        from tests.integration.substrate.runtime import test_core_storage_maintenance as packages

        self.source, self.env = self.fixture.source, self.fixture.env
        source = self.root / "restore-provider"
        packages.copy_storage_package(source, "postgresql")
        cli = packages.NativePostgreSQLPackageTests.cli
        host = json.loads(cli(self, "storage-provider", "host", home=False).stdout)
        manifest = {
            "schema": "branespace.core-storage-package.v1",
            "provider_id": "fixture.storage.restore.postgresql",
            "engine": "postgresql",
            "profile": "managed-core.model-only.v1",
            "contract_id": host["contract_id"],
            "api_digest": host["api_digest"],
            "factory": "packaged_storage.postgresql.runtime.provider:compose_managed_core_storage",
            "destination_kind": "coordinates",
            "destination": "config/core-storage.destination.json",
            "dependencies": {"psycopg": version("psycopg")},
            "artifacts": sorted(
                str(path.relative_to(source)) for path in source.rglob("*") if path.is_file()
            ),
        }
        (source / "storage-provider.json").write_text(json.dumps(manifest) + "\n")
        inspected = json.loads(
            cli(self, "storage-provider", "inspect", "--package", str(source), home=False).stdout
        )
        cli(
            self,
            "storage-provider",
            "admit",
            "--package",
            str(source),
            "--artifact",
            inspected["artifact_digest"],
        )
        self.command(
            "init",
            "--destination",
            str(self.fixture.setup_file),
            "--storage-provider",
            manifest["provider_id"],
            configuration=False,
        )
        selected = self.selected()
        self.assertEqual(selected.binding.provider_id, manifest["provider_id"])
        self.assertEqual(selected.binding.artifact_digest, inspected["artifact_digest"])
        self.assertIn("packaged_storage", type(selected.restoration_storage()).__module__)

    def test_lost_ack_reconciles_in_a_fresh_process_without_native_tools(self):
        from tests.integration.substrate.runtime import test_core_storage_maintenance as packages

        self.backup()
        record = self.prepare()
        native_run = DockerPostgreSQLTools._run
        replacements = []

        def lost_ack(owner, kind, arguments, **options):
            result = native_run(owner, kind, arguments, **options)
            if kind == "pg_restore" and "--single-transaction" in arguments:
                replacements.append(1)
                raise ConnectionError("synthetic committed acknowledgment loss")
            return result

        with patch.object(DockerPostgreSQLTools, "_run", lost_ack):
            self.apply(record, expected=1)
        # This process has neither the injected utility transport nor native
        # executable paths. It must load the captured package and reconcile by
        # database readback, without dispatching the replacement again.
        result = packages.NativePostgreSQLPackageTests.cli(
            self,
            "managed-service",
            "restore",
            "reconcile",
            "--intent",
            record["restore_id"],
            "--configuration",
            str(self.configuration),
        )
        settled = json.loads(result.stdout)
        self.assertEqual(settled["phase"], "settled")
        self.assertEqual(settled["new_history_id"], record["new_history_id"])
        self.assertEqual(replacements, [1])
