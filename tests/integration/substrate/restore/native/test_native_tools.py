"""Real pg17.11 utilities via an explicit test-only Docker process transport.

This is native archive/restore evidence, not host executable or production TLS
qualification. All contents are synthetic and only this test's Core schema is
replaced; the separately cohosted sentinel must survive.
"""

import json
import tempfile
import time
from dataclasses import replace
from importlib import resources
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from psycopg import sql

from branespace.data_layer.postgresql.database.archive_envelope import unpack
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.native_tools import (
    TOOL_VERSION,
    NativeRestoreOutcomeUnknown,
    export_core,
    normalized_archive_roster,
    prepare_replacement,
)
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from tests.integration.substrate.restore.native import fixture
from tests.integration.substrate.restore.native.native_tools_fixture import DockerPostgreSQLTools


def restore_export(case, archive, prepare_replacement):
    history, namespace, departed, path, tools = archive
    artifact = case.export(history, namespace, departed, path, tools)
    transition = replace(
        case.transition(history, departed),
        backup_digest=artifact.archive_digest,
        fingerprint_digest=artifact.fingerprint.digest,
    )
    with namespace.restoration(expected_history=history, departed=departed) as lease:
        with prepare_replacement(
            lease, tools, case.operator, path, artifact.archive_digest, artifact.fingerprint
        ) as prepared:
            case.assertEqual(prepared.replace(), artifact.fingerprint)
        with lease.transaction() as (_, scope):
            current = lease.publish_history(transition, scope=scope)
    namespace.finish_restoration(transition, current)
    return current


class PostgreSQLNativeToolsTests(fixture.PostgreSQLRestoreFixture):
    def prepare(self):
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = self.enterContext(tempfile.TemporaryDirectory())
        return (
            history,
            namespace,
            departed,
            Path(directory) / "core.dump",
            DockerPostgreSQLTools(self.operator),
        )

    def export(self, history, namespace, departed, path, tools):
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            return export_core(snapshot, tools, self.operator, path)

    def test_actual_archive_reproduces_packaged_object_roster(self):
        history, namespace, departed, path, tools = self.prepare()
        artifact = self.export(history, namespace, departed, path, tools)
        with path.open("rb") as source, tempfile.TemporaryFile(buffering=0) as archive:
            self.assertEqual(
                unpack(source, archive, time.monotonic() + 10),
                {"native_vectors": [], "record_fields": []},
            )
            raw = tools._run(
                "pg_restore", ["--list"], source=archive, deadline=time.monotonic() + 10
            )
        roster = normalized_archive_roster(raw, self.operator.namespace)
        self.assertIn(["FUNCTION", "<core>", "core_admit_refresh_writer(text)"], roster)
        expected = json.loads(
            resources.files("branespace.data_layer.postgresql.database")
            .joinpath("archive_profile.json")
            .read_text()
        )
        expected.pop("personal", None)
        self.assertEqual(
            expected,
            {
                "schema_version": 1,
                "tool_version": TOOL_VERSION,
                "object_count": len(roster),
                "roster_digest": storage_payload_digest(roster),
            },
        )
        self.assertEqual(artifact.tool_version, "17.11")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(CoreStorageUnavailable):
            normalized_archive_roster(
                raw.replace(b" FUNCTION ", b" EXTENSION "), self.operator.namespace
            )
        with self.assertRaises(CoreStorageUnavailable):
            normalized_archive_roster(
                raw.replace(
                    b"core_admit_refresh_writer(text)", b"core_admit_refresh_writer(integer)"
                ),
                self.operator.namespace,
            )

    def test_real_native_replacement_exact_fingerprint_new_history_and_cohost_survival(self):
        history, namespace, departed, path, tools = self.prepare()
        sentinel = "id_sentinel_" + uuid4().hex
        with open_connection(self.operator) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(sentinel)))
            connection.execute(
                sql.SQL("CREATE TABLE {}.accounts (subject TEXT PRIMARY KEY)").format(
                    sql.Identifier(sentinel)
                )
            )
            connection.execute(
                sql.SQL("INSERT INTO {}.accounts VALUES (%s)").format(sql.Identifier(sentinel)),
                ("synthetic-id-subject",),
            )
        self.addCleanup(self._drop_sentinel, sentinel)
        artifact = self.export(history, namespace, departed, path, tools)
        transition = self.transition(history, departed)
        transition = replace(
            transition,
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with (
            self.provider(history, operator=True).session() as session,
            session.transactions.transaction(),
        ):
            session.events.append(
                event_type="test.post_backup",
                source="test",
                actor_id=None,
                payload={"synthetic": True},
            )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
                with self.assertRaises(CoreStorageUnavailable):
                    prepared.replace()
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertIsNone(
                session._connection.execute(
                    "SELECT id FROM events WHERE event_type='test.post_backup'"
                ).fetchone()
            )
            self.assertEqual(session.history.current(), current)
        with open_connection(self.operator) as connection:
            row = connection.execute(
                sql.SQL("SELECT subject FROM {}.accounts").format(sql.Identifier(sentinel))
            ).fetchone()
            self.assertEqual(row["subject"], "synthetic-id-subject")

    def _drop_sentinel(self, sentinel):
        with open_connection(self.operator) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(sentinel)))

    def test_failed_preflight_never_yields_and_archive_replacement_path_cannot_retarget(self):
        history, namespace, departed, path, tools = self.prepare()
        artifact = self.export(history, namespace, departed, path, tools)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with (
                self.assertRaises(CoreStorageUnavailable),
                prepare_replacement(
                    lease, tools, self.operator, path, "0" * 64, artifact.fingerprint
                ),
            ):
                self.fail("unverified archive reached entry boundary")
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                # In-place writes do not change the inode; a held original fd
                # alone would consume these unverified bytes during dispatch.
                path.write_bytes(b"unverified in-place mutation")
                retained = path.with_suffix(".held")
                path.rename(retained)
                path.write_bytes(b"untrusted replacement path")
                self.assertEqual(prepared.replace(), artifact.fingerprint)

    def test_lost_native_success_ack_requires_readback_and_does_not_replay(self):
        history, namespace, departed, path, tools = self.prepare()
        artifact = self.export(history, namespace, departed, path, tools)
        original = DockerPostgreSQLTools._run
        dispatches = []

        def lose_ack(instance, kind, arguments, **kwargs):
            result = original(instance, kind, arguments, **kwargs)
            if kind == "pg_restore" and "--single-transaction" in arguments:
                dispatches.append(1)
                raise ConnectionError("synthetic committed native acknowledgement loss")
            return result

        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared,
            patch.object(DockerPostgreSQLTools, "_run", lose_ack),
            self.assertRaises(NativeRestoreOutcomeUnknown),
        ):
            prepared.replace()
        with namespace.restoration(
            expected_history=history, departed=departed, recovery=True
        ) as lease:
            self.assertEqual(lease.confirm_replacement(artifact.fingerprint), artifact.fingerprint)
        self.assertEqual(dispatches, [1])
