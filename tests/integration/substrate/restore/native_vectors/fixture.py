"""Real personal provisioning followed by closed, operator-owned restore rehearsal."""

import json
import tempfile
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.postgresql.database import catalog, native_tools
from branespace.data_layer.postgresql.database.archive_envelope import unpack
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.native_catalog import archive_entries
from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreStorageUnavailable,
    storage_payload_digest,
)
from tests.integration.memory.operations.native_vectors.postgresql_fixture import (
    PostgreSQLMemoryFixture,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.native.native_tools_fixture import DockerPostgreSQLTools


class VectorContainerTools(DockerPostgreSQLTools):
    def qualify(self, *, deadline):
        # Exact already-present R&D image tools, not admission of a release profile.
        for kind in ("pg_dump", "pg_restore"):
            actual = self._run(kind, ["--version"], deadline=deadline)
            if actual != f"{kind} (PostgreSQL) 17.11 (Debian 17.11-1.pgdg12+2)\n".encode():
                raise CoreStorageUnavailable("Disposable native tool identity changed.")


class NativeRecoveryFixture(PostgreSQLMemoryFixture):
    def retire_fixture_job(self, job_id):
        if hasattr(self, "history"):
            # Restore closes feature admission. Teardown removes this entire
            # owned namespace; no old personal session may mutate the new history.
            return
        return super().retire_fixture_job(job_id)

    def begin_recovery(self):
        # Native online provisioning remains personal-only. The fixture enters
        # managed maintenance only after provisioning; no guard is bypassed.
        identity = self.initialization_identity
        namespace = PostgreSQLManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=identity.store_id,
            expected_identity=identity,
        )
        namespace.provision()
        namespace.provision_runtime_access()
        with open_connection(self.operator) as connection:
            tx = PostgreSQLUnitOfWork(connection)
            with tx.transaction() as scope:
                history = PostgreSQLHistoryStore(connection, tx).enroll_anchor(
                    CoreAnchorEnrollment(identity, str(uuid4()), "8" * 64), scope=scope
                )
            current_catalog = catalog.read_catalog(connection)
        namespace = PostgreSQLManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=identity.store_id,
            expected_identity=identity,
            expected_history=history,
        )
        self.tools = VectorContainerTools(self.operator)
        profile = self.home / "profiles"
        profile.mkdir()
        (profile / "fingerprint_profile.json").write_text(
            json.dumps(catalog.catalog_profile(current_catalog))
        )
        with tempfile.TemporaryFile(buffering=0) as raw:
            self.tools._run(
                "pg_dump",
                [
                    "--format=custom",
                    "--no-owner",
                    "--no-acl",
                    "--schema=" + self.operator.namespace,
                ],
                output=raw,
                deadline=time.monotonic() + 30,
            )
            raw.seek(0)
            toc = self.tools._run(
                "pg_restore", ["--list"], source=raw, deadline=time.monotonic() + 10
            )
        roster = native_tools.normalized_archive_roster(toc, self.operator.namespace)
        additions = archive_entries(current_catalog.get("native_vectors", []))
        self.assertTrue(all(row in roster for row in additions))
        roster = [row for row in roster if row not in additions]
        (profile / "archive_profile.json").write_text(
            json.dumps(
                dict(
                    schema_version=1,
                    tool_version=native_tools.TOOL_VERSION,
                    object_count=len(roster),
                    roster_digest=storage_payload_digest(roster),
                )
            )
        )
        real_files = catalog.resources.files
        self.enterContext(
            patch.object(
                catalog.resources,
                "files",
                side_effect=lambda package: (
                    profile
                    if package == "branespace.data_layer.postgresql.database"
                    else real_files(package)
                ),
            )
        )
        self.history, self.namespace = history, namespace
        self.departed = namespace.drain()
        self.archive_path = self.home / "core.dump"
        return history, namespace

    def capture(self):
        with (
            self.namespace.capture(expected_history=self.history, departed=self.departed) as lease,
            lease.snapshot() as snapshot,
        ):
            return native_tools.export_core(snapshot, self.tools, self.operator, self.archive_path)

    def manifest(self):
        with self.archive_path.open("rb") as source, tempfile.TemporaryFile(buffering=0) as raw:
            return unpack(source, raw, time.monotonic() + 10)["native_vectors"]

    def restore(self, artifact):
        identity = self.initialization_identity
        proxy = SimpleNamespace(identity=identity, operator=self.operator, runtime=self.runtime)
        proxy.provider = lambda *args, **kwargs: PostgreSQLRestoreFixture.provider(
            proxy, *args, **kwargs
        )
        transition = PostgreSQLRestoreFixture.transition(proxy, self.history, self.departed)
        transition = replace(
            transition,
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with self.namespace.restoration(
            expected_history=self.history, departed=self.departed
        ) as lease:
            with native_tools.prepare_replacement(
                lease,
                self.tools,
                self.operator,
                self.archive_path,
                artifact.archive_digest,
                artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        self.namespace.finish_restoration(transition, current)
        return current
