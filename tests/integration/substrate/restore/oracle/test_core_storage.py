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
from tests.integration.conversations.test_private_conversation_storage import (
    ResourceOwnershipEvidenceContract,
)
from tests.integration.substrate.restore.contracts.sessions import HistorySessionContract
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture


class OracleHistoryCompositionTests(HistorySessionContract, OracleRestoreFixture):
    pass


class OracleHistoryInspectionTests(OracleRestoreFixture):
    def test_initial_inspection_is_one_fresh_read_without_runtime_admission(self):
        from branespace.data_layer.oracle.runtime import history, identity
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

        expected = CoreHistoryAdmission(self.identity, self.identity.history_id)
        with self.native.session() as session:
            with (
                patch.object(history, "rows", wraps=history.rows) as acquired,
                patch.object(identity, "rows", side_effect=AssertionError("second identity read")),
            ):
                self.assertEqual(session.history.current(), expected)
                self.assertEqual(session.history.current(), expected)
            self.assertEqual(acquired.call_count, 2)
            for call in acquired.call_args_list:
                self.assertIs(call.args[0], session.connection)
                self.assertNotIn("core_schema_current", call.args[1])
                self.assertNotIn("core_schema_migrations", call.args[1])
                self.assertNotIn("storage_provider", call.args[1])
            self.assertFalse(session.transactions._reading)

    def test_inspection_keeps_duplicate_header_and_initialization_evidence(self):
        from branespace.data_layer.oracle.runtime import history

        original = history.rows
        with self.native.session() as session:
            for role in ("identity", "initialization"):
                def duplicated(connection, statement, parameters, *, role=role):
                    records = original(connection, statement, parameters)
                    selected = next(item for item in records if item["record_role"] == role)
                    return (*records, {**selected, "record_position": 2})

                with (
                    self.subTest(role=role),
                    patch.object(history, "rows", duplicated),
                    self.assertRaisesRegex(CoreStorageUnavailable, "identity is unavailable"),
                ):
                    session.history.current()

    def test_inspection_keeps_original_payload_text_and_creation_provenance(self):
        from branespace.data_layer.oracle.runtime import history
        from branespace.kernel.domain.substrate.events import EventValidationError

        original = history.rows
        cases = (
            ("initialization", "event_payload_json", '{"x":1,"x":2}', EventValidationError),
            ("identity", "event_payload_json", '{"x":1,"x":2}', EventValidationError),
            ("identity", "brane_brane_type", "wrong", CoreStorageUnavailable),
            ("identity", "event_actor_id", "wrong", CoreStorageUnavailable),
            ("identity", "event_sequence", 2**63 - 1, CoreStorageUnavailable),
            ("identity", "event_id", None, CoreStorageUnavailable),
        )
        with self.native.session() as session:
            for role, field, value, error in cases:
                def changed(connection, statement, parameters, *, role=role, field=field, value=value):
                    return tuple(
                        {**record, field: value} if record["record_role"] == role else record
                        for record in original(connection, statement, parameters)
                    )

                with (
                    self.subTest(role=role, field=field), patch.object(history, "rows", changed),
                    self.assertRaises(error),
                ):
                    session.history.current()

    def test_unprojected_anchor_and_orphan_receipt_cannot_look_unenrolled(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.kernel.domain.substrate.storage import (
            CORE_ANCHOR_ENROLLED_EVENT,
            CORE_STORE_EVENT_SOURCE,
        )

        with self.native.session(owner=True) as session, session.transactions.transaction():
            for kind in ("canonical", "projection"):
                with self.subTest(kind=kind):
                    with (
                        self.assertRaisesRegex(RuntimeError, "rollback test mutation"),
                        session.transactions.savepoint(),
                    ):
                        if kind == "canonical":
                            session.events.append(
                                event_type=CORE_ANCHOR_ENROLLED_EVENT,
                                source=CORE_STORE_EVENT_SOURCE,
                                actor_id="local.node.operator",
                                payload=self.enrollment.to_payload(),
                            )
                        else:
                            head = session.events.get_event_at_sequence(
                                session.events.head_sequence()
                            )
                            execute(
                                session.connection,
                                "INSERT INTO core_storage_history_receipts "
                                "(receipt_id,kind,source_event_id,payload_digest) "
                                "VALUES (:id,'history',:event_id,:digest)",
                                {"id": self.identity.store_id, "event_id": head.id,
                                 "digest": "0" * 64},
                            )
                        with self.assertRaises(CoreStorageUnavailable):
                            session.history.current()
                        raise RuntimeError("rollback test mutation")
                    self.assertIsNone(session.history.current().anchor_id)

    def test_same_writer_and_historical_cutoff_keep_complete_history_checks(self):
        from branespace.kernel.domain.substrate.storage import CORE_ANCHOR_ENROLLED_EVENT
        from tests.support.substrate.oracle_identity import anchor, transition

        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            initial = session.history.current(scope=scope)
            enrolled = anchor(session, scope)
            self.assertIsNone(initial.anchor_id)
            self.assertEqual(session.history.current(scope=scope), enrolled)
            anchor_sequence = session.events.list_events_by_type(
                event_types=(CORE_ANCHOR_ENROLLED_EVENT,), limit=2
            )[0].sequence
            value, _ = transition(session, scope)
            restored = session.history_operator.publish(value, scope=scope)
            self.assertEqual(session.history.current(scope=scope), restored)
            for cutoff in (anchor_sequence - 1, restored.transition_sequence - 1):
                self.assertEqual(
                    session.history_operator._inspect(
                        self.identity.store_id, at_sequence=cutoff
                    ), enrolled,
                )
            self.assertEqual(
                session.history_operator._inspect(
                    self.identity.store_id, at_sequence=restored.transition_sequence
                ), restored,
            )

    def test_new_snapshot_observes_concurrent_enrollment(self):
        from tests.support.substrate.oracle_identity import anchor

        with self.native.session() as reader:
            with reader.transactions.read_snapshot():
                initial = reader.history.current()
                with (
                    self.native.session(owner=True) as writer,
                    writer.transactions.transaction() as scope,
                ):
                    enrolled = anchor(writer, scope)
                self.assertEqual(reader.history.current(), initial)
            self.assertEqual(reader.history.current(), enrolled)

    def test_initial_inspection_does_not_release_after_unknown_read_cleanup(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        with self.native.session(lost="rollback") as session:
            with self.assertRaises(TransactionRollbackOutcomeUnknownError):
                session.history.current()
            self.assertTrue(session.transactions._uncertain)


class OracleCurrentAdmissionQueryTests(OracleRestoreFixture):
    def _read(self, session):
        from branespace.data_layer.oracle.runtime import history

        return history.read_current_admission(
            session.connection, session.transactions,
            expected_identity=self.identity, expected_revision=self.revision,
        )

    def test_each_current_admission_uses_one_fresh_submission(self):
        from branespace.data_layer.oracle.runtime import history

        with (self.native.session() as session, session.transactions.read_snapshot(),
              patch.object(history, "rows", wraps=history.rows) as read):
            for count in (1, 2):
                observed = self._read(session)
                self.assertEqual(observed.history.identity, self.identity)
                self.assertEqual(observed.revision, self.revision)
                self.assertEqual(read.call_count, count)

    def test_pending_malformed_storage_event_refuses_immediately_and_rolls_back(self):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )
        from branespace.kernel.domain.substrate.storage import (
            CORE_PROVIDER_ADMITTED_EVENT,
            CORE_STORE_EVENT_SOURCE,
        )

        provider = self.provider()
        with (self.assertRaisesRegex(RuntimeError, "rollback admission probe"),
              provider.phase_session() as owner,
              owner.admitted_transaction() as (session, scope, _)):
            before = session.preparation_changes.read(scope=scope).cursor
            event = session.events.append_in_current_transaction(
                scope=scope, event_type=CORE_PROVIDER_ADMITTED_EVENT,
                source=CORE_STORE_EVENT_SOURCE, actor_id="local.node.operator", payload={},
            )
            self.assertIsNotNone(session.events.get_event(event.id))
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                session.preparation_changes.read(cursor=before, scope=scope)
            raise RuntimeError("rollback admission probe")
        with (provider.phase_session(readonly=True) as owner,
              owner.admitted_read() as (session, _)):
            self.assertIsNone(session.events.get_event(event.id))
            self.assertEqual(session.preparation_changes.read(cursor=before).cursor, before)

    def test_original_decoder_rejects_raw_json_provenance_and_duplicate_evidence(self):
        from branespace.data_layer.oracle.runtime import history

        original = history.rows
        cases = (
            ("storage_initialization", "storage_e_payload_json", '{"x":1,"x":2}'),
            ("storage_store_creation", "storage_e_actor_id", "foreign"),
            ("storage_store_brane", "storage_b_brane_type", "foreign"),
            ("storage_initialization", None, None),
        )
        with self.native.session() as session, session.transactions.read_snapshot():
            for role, field, value in cases:
                def changed(connection, statement, parameters, *, role=role, field=field, value=value):
                    records = original(connection, statement, parameters)
                    if field is None:
                        duplicate = next(row for row in records if row["record_role"] == role)
                        return (*({**row, "record_position": row["record_position"] + 1}
                                  if row["record_role"] == "storage_locator_audit" else row
                                  for row in records), dict(duplicate))
                    return tuple(
                        {**row, field: value} if row["record_role"] == role else row
                        for row in records
                    )

                with (self.subTest(role=role, field=field),
                      patch.object(history, "rows", changed),
                      patch.object(history, "decode_current_admission_records",
                                   wraps=history.decode_current_admission_records) as decode,
                      self.assertRaises(CoreStorageUnavailable)):
                    self._read(session)
                self.assertEqual(decode.call_count, 1)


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
                        "GRANT CREATE TABLE, CREATE TRIGGER, CREATE SEQUENCE, "
                        f"CREATE VIEW, CREATE PROCEDURE TO {owner_name}"
                    )
                container = os.environ["BRANESPACE_TEST_ORACLE_SYSDBA_CONTAINER"]
                result = subprocess.run(
                    ["docker", "exec", "-i", container, "sqlplus", "-s", "/", "as", "sysdba"],
                    input="whenever sqlerror exit failure\nalter session set container=FREEPDB1;\n"
                    + "\n".join(f"GRANT EXECUTE ON SYS.DBMS_LOCK TO {name};" for name in created)
                    + f"\nGRANT EXECUTE ON SYS.DBMS_CRYPTO TO {owner_name};"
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


class OracleResourceOwnershipTests(ResourceOwnershipEvidenceContract, OracleRestoreFixture):
    pass


class OracleNotificationProjectionTests(OracleRestoreFixture):
    def test_mark_read_receipt_matches_reopened_inbox_and_records_one_event(self):
        from branespace.app.server.features.substrate_inspection.notifications import (
            AppNotificationCenterEndpoint,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.app.services.governance.notifications.publication import (
            publish_core_notification,
        )
        from branespace.kernel.domain.substrate.notifications import READ

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        provider = self.provider()
        with provider.session() as storage, storage.transaction() as scope:
            initialize_local_identity_in_session(storage, scope=scope)
            history = storage.history.current()
        notice = publish_core_notification(
            "test.owner", "failed-turn", "Agent turn failed", "Inspect the turn.", "error",
            storage_provider=provider, expected_history=history,
        )

        def open_inbox():
            return AppNotificationCenterEndpoint(
                app_home=home, storage_provider=self.provider(history), expected_history=history,
            )

        inbox = open_inbox()
        self.assertEqual(inbox.notifications()["unread_count"], 1)
        saved = inbox.attention(notification_id=notice.notification_id, action="read")
        self.assertIsNotNone(saved["read_at"])
        self.assertIsNone(saved["dismissed_at"])
        reopened = open_inbox()
        page = reopened.notifications()
        self.assertEqual(page["items"], [saved])
        self.assertEqual(page["unread_count"], 0)
        self.assertEqual(
            reopened.attention(notification_id=notice.notification_id, action="read"), saved
        )
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            events = storage.events.list_events_by_type(event_types=(READ,))
            self.assertEqual(
                [event.payload["notification_id"] for event in events], [notice.notification_id]
            )

    @staticmethod
    def draft(key):
        from branespace.kernel.domain.substrate.notifications import NotificationDraft

        return NotificationDraft(
            source_kind="kernel",
            source_id="notification.native",
            source_key=key,
            title="Native notice",
            body="Unicode σχήμα.",
            severity="info",
            evidence=(),
        )

    @staticmethod
    def service(session):
        from branespace.kernel.services.status.notifications import NotificationService

        return NotificationService(
            session.notifications, session.events, session.branes, session.relations, session
        )

    def test_actual_ports_physical_counts_and_runtime_protection(self):
        from oracledb import Error

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row, rows
        from branespace.kernel.domain.substrate.notifications import NotificationsUnavailable
        from tests.integration.substrate.status.notification_projection import (
            verify_notification_projection,
        )

        provider = self.provider()
        verify_notification_projection(
            self,
            provider,
            lambda session, statement: execute(session._connection, statement),
            lambda session, statement: rows(session._connection, statement),
            (Error,),
        )
        with open_connection(self.operator) as connection:
            physical = row(connection, "SELECT * FROM notification_projection_state")
            execute(connection, "DELETE FROM notification_projection_state")
            connection.commit()
            try:
                with (
                    provider.session(readonly=True) as session,
                    session.read_snapshot(),
                    self.assertRaises(NotificationsUnavailable),
                ):
                    session.notifications.list_page()
                with self.assertRaises(Error):
                    execute(connection, "UPDATE notification_attention SET revision=revision")
                connection.rollback()
            finally:
                execute(
                    connection,
                    "INSERT INTO notification_projection_state VALUES(:1,:2,:3,:4,:5)",
                    tuple(
                        physical[name]
                        for name in (
                            "singleton",
                            "actual_notices",
                            "actual_attention",
                            "actual_inbox",
                            "actual_unread",
                        )
                    ),
                )
                connection.commit()

    def test_dismissed_history_does_not_expand_current_page_work(self):
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.substrate import notifications

        metrics = []
        with self.native.admin() as observer, observer.cursor() as cursor:

            def counter(sid):
                cursor.execute(
                    "SELECT s.value FROM v$sesstat s JOIN v$statname n "
                    "ON n.statistic#=s.statistic# WHERE s.sid=:sid "
                    "AND n.name='session logical reads'",
                    {"sid": sid},
                )
                values = cursor.fetchall()
                self.assertEqual(len(values), 1)
                return values[0][0]

            with self.provider().session() as session:
                selected = self.service(session)
                prior = 0
                for count in (0, 32, 512):
                    with session.transaction() as scope:
                        for index in range(prior, count):
                            notice = selected.publish(self.draft(str(index)), scope=scope)
                            selected.dismiss(notice.notification_id, scope=scope)
                    prior = count
                    with session.read_snapshot():
                        sid = int(
                            row(
                                session._connection,
                                "SELECT SYS_CONTEXT('USERENV','SID') AS sid FROM dual",
                            )["sid"]
                        )
                        before = counter(sid)
                        with (
                            patch.object(
                                notifications, "native_row", wraps=notifications.native_row
                            ) as one,
                            patch.object(
                                notifications, "native_rows", wraps=notifications.native_rows
                            ) as many,
                        ):
                            self.assertEqual(selected.list_page(limit=1).items, ())
                            self.assertEqual(
                                selected.list_page(limit=1, attention_filter="unread").items, ()
                            )
                        metrics.append(
                            {
                                "dismissed": count,
                                "logical_reads": counter(sid) - before,
                                "application_selects": one.call_count + many.call_count,
                            }
                        )
                with session.transaction() as scope:
                    visible = selected.publish(self.draft("visible"), scope=scope)
                with session.read_snapshot():
                    before = counter(sid)
                    self.assertEqual(selected.list_page(limit=1).items, (visible,))
                    occupied = counter(sid) - before
        print({"notification_page_work": metrics, "occupied_page_reads": occupied})
        self.assertTrue(all(sample["application_selects"] == 4 for sample in metrics), metrics)
        self.assertLessEqual(
            max(sample["logical_reads"] for sample in metrics),
            metrics[0]["logical_reads"] + 64,
            metrics,
        )
        self.assertLessEqual(occupied, 64)

    def test_prior_schema_backfill_preserves_exact_order(self):
        import json
        from uuid import uuid4

        from oracledb import DB_TYPE_CLOB

        from branespace.data_layer.oracle.database import connection as connections
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.oracle.database.records import insert
        from branespace.data_layer.oracle.database.schema import _claim
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.substrate.notifications import (
            OracleNotificationRepository,
        )
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.kernel.domain.substrate.notifications import (
            NOTIFICATION_BRANE_TYPE,
            NOTIFICATION_SCOPE,
            NOTIFICATION_SOURCE,
            PUBLISHED,
        )
        from tests.support.substrate.oracle_identity import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        migrations = load_migrations()
        previous = tuple(item for item in migrations if item.version < "0032.")
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            session_lock(connection, native.owner.namespace, "initialization") as custody,
        ):
            _claim(connection, native.identity, previous)
            with patch.object(
                connections,
                "_SUBSTRATE_TABLES",
                connections._SUBSTRATE_TABLES - {"NOTIFICATION_PROJECTION_STATE"},
            ):
                run_forward_migrations(
                    connection, require_custody=custody.require_held, migrations=previous
                )
            identities = []
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction():
                for key in ("first", "second", "third"):
                    draft = self.draft(key)
                    event_id = str(uuid4())
                    insert(
                        connection,
                        "events",
                        {
                            "id": event_id,
                            "event_type": PUBLISHED,
                            "actor_id": draft.source_id,
                            "source": NOTIFICATION_SOURCE,
                            "payload_json": json.dumps(
                                {
                                    "schema_version": 1,
                                    "notification_id": draft.notification_id,
                                    "scope": NOTIFICATION_SCOPE,
                                    "revision": 1,
                                    "notice": draft.payload(),
                                }
                            ),
                        },
                    )
                    sequence = row(
                        connection, "SELECT sequence FROM events WHERE id=:1", (event_id,)
                    )["sequence"]
                    insert(
                        connection,
                        "branes",
                        {
                            "id": draft.notification_id,
                            "brane_type": NOTIFICATION_BRANE_TYPE,
                            "source_event_id": event_id,
                        },
                    )
                    insert(
                        connection,
                        "notifications",
                        {
                            "notification_id": draft.notification_id,
                            "source_kind": draft.source_kind,
                            "source_id": draft.source_id,
                            "source_key": draft.source_key,
                            "source_scope": connection.createlob(DB_TYPE_CLOB, draft.source_scope),
                            "release_id": connection.createlob(DB_TYPE_CLOB, draft.release_id),
                            "title": draft.title,
                            "body": connection.createlob(DB_TYPE_CLOB, draft.body),
                            "severity": draft.severity,
                            "evidence_json": "[]",
                            "published_event_sequence": sequence,
                        },
                    )
                    execute(
                        connection,
                        "INSERT INTO notification_attention"
                        "(notification_id,recipient_scope,revision,last_event_sequence) VALUES(:1,:2,1,:3)",
                        (draft.notification_id, NOTIFICATION_SCOPE, sequence),
                    )
                    identities.append(draft.notification_id)
                execute(
                    connection,
                    "UPDATE notification_projection SET event_sequence=:1,"
                    "notice_count=3,inbox_count=3,unread_count=3",
                    (sequence,),
                )
            run_forward_migrations(connection, require_custody=custody.require_held)
            repository = OracleNotificationRepository(connection, transactions)
            self.assertEqual(
                [item.notification_id for item in repository.list_page().items],
                list(reversed(identities)),
            )
            self.assertEqual(
                row(connection, "SELECT * FROM notification_projection_state"),
                dict(
                    singleton=1,
                    actual_notices=3,
                    actual_attention=3,
                    actual_inbox=3,
                    actual_unread=3,
                ),
            )

    def test_native_archive_restores_state_and_trigger_only_authority(self):
        from oracledb import Error

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, rows
        from branespace.data_layer.oracle.runtime.archive import export_core, prepare_replacement
        from tests.integration.substrate.status.notification_projection import (
            verify_notification_projection,
        )

        history = self.enroll()
        provider = self.provider(history)
        verify_notification_projection(
            self,
            provider,
            lambda session, sql: execute(session._connection, sql),
            lambda session, sql: rows(session._connection, sql),
            (Error,),
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            before = session.notifications.list_page(include_dismissed=True)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "notifications.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            artifact = export_core(snapshot, archive)
        with open_connection(self.operator) as connection:
            execute(connection, "DELETE FROM notification_attention")
            execute(connection, "DELETE FROM notifications")
            connection.commit()
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                archive_path=archive,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session() as session:
            self.assertEqual(session.notifications.list_page(include_dismissed=True), before)
            with self.assertRaises(Error), session.transaction():
                execute(
                    session._connection, "UPDATE notification_projection_state SET actual_notices=0"
                )
            with session.transaction() as scope:
                self.service(session).publish(self.draft("after-restoration"), scope=scope)
            self.assertEqual(session.notifications.unread_count(), before.unread_count + 1)
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("The prior history remained admitted after replacement.")
