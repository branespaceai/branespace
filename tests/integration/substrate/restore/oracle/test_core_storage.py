"""Oracle composition/history contracts and native same-deployment replacement."""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.native.fixture import HistorySessionContract
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture


class OracleHistoryCompositionTests(HistorySessionContract, OracleRestoreFixture):
    pass


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "requires disposable Oracle fixture"
)
class OraclePersonalSetupTests(unittest.TestCase):
    def test_local_tcp_password_probe_create_and_reopen_through_native_http(self):
        import json
        import secrets
        import subprocess
        from uuid import uuid4

        import oracledb
        from fastapi.testclient import TestClient

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.app.server.application.storage_setup import create_storage_setup_app
        from branespace.bootstrap.adapters.secrets.boot_credentials import BootCredentialVault
        from branespace.bootstrap.storage.credential_intents import read_setup_custody
        from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
        from tests.integration.governance.secrets.test_storage_setup_operations import OwnedAPI

        stage = Path(os.environ["BRANESPACE_TEST_ORACLE_FIXTURE"])
        ready = json.loads((stage / "ready.json").read_text())
        credentials = json.loads((stage / "credentials.json").read_text())
        native = dict(
            host="127.0.0.1",
            port=ready["port"],
            service_name=ready["service_name"],
            tcp_connect_timeout=5,
        )
        owner_name, runtime_name = ("BRANE_SETUP_" + secrets.token_hex(5).upper() for _ in range(2))
        owner_password, runtime_password = ("R" + secrets.token_hex(20) for _ in range(2))
        created = []
        with oracledb.connect(
            user=credentials["user"], password=credentials["password"], **native
        ) as admin:

            def cleanup():
                with admin.cursor() as cursor:
                    for name in reversed(created):
                        cursor.execute(f"DROP USER {name} CASCADE")

            try:
                with admin.cursor() as cursor:
                    for name, password in (
                        (owner_name, owner_password),
                        (runtime_name, runtime_password),
                    ):
                        cursor.execute(
                            f'CREATE USER {name} IDENTIFIED BY "{password}" DEFAULT TABLESPACE USERS QUOTA 64M ON USERS'
                        )
                        created.append(name)
                        cursor.execute(f"GRANT CREATE SESSION TO {name}")
                    cursor.execute(
                        f"GRANT CREATE TABLE, CREATE TRIGGER, CREATE SEQUENCE, CREATE VIEW TO {owner_name}"
                    )
                container = os.environ["BRANESPACE_TEST_ORACLE_SYSDBA_CONTAINER"]
                result = subprocess.run(
                    ["docker", "exec", "-i", container, "sqlplus", "-s", "/", "as", "sysdba"],
                    input="whenever sqlerror exit failure\nalter session set container=FREEPDB1;\n"
                    + "\n".join(f"GRANT EXECUTE ON SYS.DBMS_LOCK TO {name};" for name in created)
                    + "\nexit\n",
                    text=True,
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(result.returncode, 0)
                with tempfile.TemporaryDirectory() as directory:
                    home = (Path(directory) / "home").resolve()
                    api = OwnedAPI()
                    vault = BootCredentialVault(api)
                    origin = "http://127.0.0.1:39281"
                    authority = StorageSetupAuthority(home, origin, "127.0.0.1:39281")
                    owner = StorageSetupOwner(
                        home, generation_id=authority.generation_id, owned_vault=vault
                    )
                    with TestClient(
                        create_storage_setup_app(owner=owner, authority=authority), base_url=origin
                    ) as client:
                        prefix = "/api/v1/storage-setup/"
                        handoff = client.post(
                            prefix + "authority-handoff",
                            headers={"Origin": origin},
                            json={"handoff_code": authority.launch_url().split("=", 1)[1]},
                        )
                        self.assertEqual(handoff.status_code, 200)
                        headers = {
                            "Origin": origin,
                            "Authorization": "Bearer " + handoff.json()["authority_token"],
                        }

                        def post(action, payload):
                            reply = client.post(prefix + action, headers=headers, json=payload)
                            self.assertEqual(reply.status_code, 200)
                            if action != "inspect":
                                owner._thread.join(30)
                                self.assertFalse(owner._thread.is_alive())
                                return post("inspect", {})
                            return reply.json()

                        choice = next(
                            item
                            for item in post("inspect", {})["profiles"]
                            if item["id"] == "personal-core.v1" and item["engine"] == "oracle"
                        )
                        target = {
                            "profile": choice["id"],
                            "provider_id": choice["provider_id"],
                            "artifact_digest": choice["artifact_digest"],
                            "destination": {
                                "host": "localhost",
                                "port": ready["port"],
                                "service_name": ready["service_name"],
                                "namespace": owner_name,
                                "runtime_user": runtime_name,
                                "operator_user": owner_name,
                                "transport": "local-tcp",
                                "tls_ca_certificate": "",
                            },
                        }
                        passwords = {"runtime": runtime_password, "operator": owner_password}
                        for values, state in (
                            ({**passwords, "runtime": "synthetic-wrong"}, "unavailable"),
                            (passwords, "completed"),
                        ):
                            result = post(
                                "test-connection",
                                {**target, "test_id": str(uuid4()), "passwords": values},
                            )
                            self.assertEqual(result["operation"]["state"], state)
                            self.assertEqual(read_setup_custody(home).intents, ())
                            self.assertEqual(api.creates, 0)
                        planned = post("prepare", target)["intent"]
                        result = post(
                            "create",
                            {
                                "intent_id": planned["intent_id"],
                                "expected_revision": planned["revision"],
                                "passwords": passwords,
                            },
                        )
                        self.assertEqual(result["state"], "personal_ready", result["operation"])
                        self.assertEqual(api.creates, 2)
                    selected = select_core_storage(
                        home, vault=BootCredentialResolver(home, None, owned=vault)
                    )
                    self.assertEqual(selected.engine, "oracle")
                    selected.bootstrap.require_ready(selected.binding.identity)
            finally:
                cleanup()


class OracleNativeRecoveryTests(OracleRestoreFixture):
    def test_service_custody_admits_and_closes_from_other_threads(self):
        from concurrent.futures import ThreadPoolExecutor

        service = self.namespace.start_service()
        self.addCleanup(service.close)

        def admitted():
            with (
                self.provider().session() as session,
                service.admission(session),
                session.transaction() as scope,
            ):
                service.validate_transaction(session, scope)
                return session.events.head_sequence()

        with ThreadPoolExecutor(max_workers=1) as caller:
            self.assertGreaterEqual(caller.submit(admitted).result(), 0)
            caller.submit(service.close).result()
            with self.assertRaises(NamespaceAdmissionError):
                caller.submit(admitted).result()
        replacement = self.namespace.start_service()
        self.addCleanup(replacement.close)
        self.assertGreater(replacement.stamp.generation, service.stamp.generation)

    def prepare(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        return history, namespace, namespace.drain()

    def test_catalog_and_snapshot_are_complete_exact_and_lifetime_bound(self):
        from branespace.data_layer.oracle.database.catalog import require_catalog
        from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES

        history, namespace, departed = self.prepare()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            catalog = require_catalog(snapshot._connection, transactions=snapshot._transactions)
            first = snapshot.fingerprint()
            self.assertEqual(first, snapshot.fingerprint())
            self.assertEqual({name for name, _ in first.table_counts}, _SUBSTRATE_TABLES)
            self.assertEqual(len(catalog["tables"]), len(_SUBSTRATE_TABLES))
            with self.assertRaises(NamespaceAdmissionError):
                namespace.start_service()
        with self.assertRaises((NamespaceAdmissionError, CoreStorageUnavailable)):
            snapshot.fingerprint()

    def test_duplicate_service_drain_and_current_writer_authority(self):
        first = self.namespace.start_service()
        self.addCleanup(first.close)
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()
        with self.provider().session() as session, first.admission(session):
            self.namespace.drain()
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("DDL overtook an admitted disclosure")
            with session.transaction() as scope, self.assertRaises(NamespaceAdmissionError):
                first.validate_transaction(session, scope)
        first.close()
        self.namespace.resume_after_drain()
        second = self.namespace.start_service()
        self.addCleanup(second.close)
        self.assertGreater(second.stamp.generation, first.stamp.generation)

    def test_runtime_privileges_exclude_operator_tables_and_ddl(self):
        import oracledb

        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges

        with self.provider().session() as session:
            require_runtime_privileges(session._connection, self.runtime)
            for statement in (
                "CREATE TABLE runtime_ddl (id NUMBER)",
                "DELETE FROM managed_namespace_history",
                "UPDATE core_storage_identity SET singleton=singleton",
                "DELETE FROM events",
            ):
                with self.subTest(statement=statement), self.assertRaises(oracledb.Error):
                    execute(session._connection, statement)
                session._connection.rollback()
        with (
            self.provider().session(readonly=True) as session,
            self.assertRaises(TransactionScopeError),
            session.transaction(),
        ):
            self.fail("read-only session acquired a writer")

    def test_corrupt_archive_fails_before_replacement_and_correct_archive_is_held_once(self):
        from branespace.data_layer.oracle.runtime.archive import export_core, prepare_replacement

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = export_core(snapshot, path)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with (
                self.assertRaises(CoreStorageUnavailable),
                prepare_replacement(
                    lease,
                    archive_path=path,
                    expected_archive_digest="0" * 64,
                    expected_fingerprint=artifact.fingerprint,
                ),
            ):
                self.fail("a corrupt archive was prepared")
            with prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                path.write_bytes(b"replaced after preparation")
                self.assertEqual(prepared.replace(), artifact.fingerprint)
                with self.assertRaises(CoreStorageUnavailable):
                    prepared.replace()
        self.assertEqual(namespace.inspect()[1], "draining")

    def test_replacement_publishes_new_history_and_never_replays_newer_work(self):
        from branespace.data_layer.oracle.runtime.restoration import OracleManagedStorageRestoration

        history = self.enroll()
        provider = self.provider(history)
        key = dict(scope_type="test", scope_id="restore", key="document")
        with provider.session() as session, session.transaction():
            session.settings_registry.set_value(
                **key, value={"body": "Unicode 🧠", "empty": "", "missing": None}
            )
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        restoration = OracleManagedStorageRestoration(
            self.operator, self.runtime, self.revision, expected_history=history
        )
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=home / "backup",
        ) as backup:
            self.assertEqual(backup.object_roster, ())
        namespace.resume_after_drain()
        with provider.session() as session, session.transaction():
            session.settings_registry.set_value(**key, value={"body": "newer"})
            newer = session.events.append(
                event_type="test.newer.fact",
                actor_id=None,
                source="test",
                payload={"value": "not replayed"},
            )
        departed = namespace.drain()
        boundary = (
            backup.fingerprint.history.history_id,
            backup.fingerprint.event_id,
            backup.fingerprint.event_sequence,
        )
        with restoration.capture(
            expected_history=history,
            departed=departed,
            native_tool_directory=None,
            archive_path=home / "safety",
            boundary=boundary,
        ) as current:
            retention = current.retention
        transition = replace(
            self.transition(history, departed),
            backup_event_id=backup.fingerprint.event_id,
            backup_event_sequence=backup.fingerprint.event_sequence,
            backup_digest=backup.archive_digest,
            fingerprint_digest=backup.fingerprint.digest,
            tail_digest=retention.tail_digest,
            review_digest=retention.review_digest,
            exclusions_digest=retention.exclusions_digest,
        )
        with restoration.restoration(expected_history=history, departed=departed) as lease:
            with lease.prepare_replacement(
                native_tool_directory=None,
                archive_path=home / "backup",
                archive_digest=backup.archive_digest,
                fingerprint=backup.fingerprint,
                tool_version=backup.tool_version,
            ) as prepared:
                self.assertEqual(prepared.replace(), backup.fingerprint)
            admission = lease.publish_history(transition, retention)
        restoration.verify_publication(admission, retention)
        stamp = restoration.finish_restoration(transition, admission)
        self.assertEqual(stamp.history_id, transition.history_id)
        with self.provider(admission).session() as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(newer.id))
            self.assertEqual(session.settings_registry.get(**key).value["body"], "Unicode 🧠")
            self.assertEqual(session.history.current(), admission)
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("old history reopened after restoration")

    def test_unknown_native_replacement_cannot_retry_or_reopen(self):
        from branespace.data_layer.oracle.runtime import archive

        history, namespace, departed = self.prepare()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = archive.export_core(snapshot, path)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            archive.prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared,
        ):
            with (
                patch.object(
                    archive, "execute", side_effect=OSError("synthetic native acknowledgement loss")
                ),
                self.assertRaises(archive.NativeRestoreOutcomeUnknown),
            ):
                prepared.replace()
            with self.assertRaises((CoreStorageUnavailable, NamespaceAdmissionError)):
                prepared.replace()
        self.assertEqual(namespace.inspect()[1], "migrating")
        with self.assertRaises(NamespaceAdmissionError):
            namespace.start_service()

    def test_schema_drift_is_refused_without_adopting_a_new_profile(self):
        from branespace.data_layer.oracle.database.catalog import require_catalog
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute

        with open_connection(self.operator) as connection:
            require_catalog(connection)
            execute(connection, "CREATE TABLE unrelated_data (id NUMBER PRIMARY KEY)")
            with self.assertRaises(CoreStorageUnavailable):
                require_catalog(connection)
