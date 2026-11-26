"""Native first-start, local authority and statistics through Oracle storage ports."""

import secrets
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBindingRevocation,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
    NativeStatsObservation,
)
from branespace.kernel.domain.substrate.storage import (
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.governance.browser_bindings import (
    BindingConflictError,
    BindingQuotaExceededError,
)
from branespace.kernel.services.substrate.events.token_usage import token_usage_summary
from tests.integration.agents.pending_inputs.test_routing_queue import InputPrefixContract
from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
    _registration,
)
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, oracledb

if oracledb is not None:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import rows
    from branespace.data_layer.oracle.runtime.personal import OraclePersonalCoreStorageBootstrap


@unittest.skipIf(oracledb is None, "Oracle driver is not installed")
class OracleConnectionIdentifierTests(unittest.TestCase):
    def test_setup_accepts_exactly_one_identifier_in_both_profiles(self):
        from branespace.app.runtime.storage_setup.profiles import setup_profile
        from branespace.data_layer.oracle.database.destination import OracleCoreDestination

        with tempfile.TemporaryDirectory() as directory:
            from branespace.bootstrap.storage.files import _directory

            (Path(directory) / "config").mkdir(mode=0o700)
            with _directory(Path(directory), create_lock=True):
                pass
            for profile_id in ("personal-core.v1", "managed-core.model-only.v1"):
                profile = setup_profile(
                    Path(directory), profile_id, "branespace.storage.oracle.bundled"
                )
                coordinates = {field.key: field.default for field in profile.fields}
                coordinates.update(
                    host="localhost",
                    namespace="BRANE_CORE",
                    runtime_user="BRANE_RUNTIME",
                    operator_user="BRANE_CORE",
                    service_name="FREEPDB1",
                )
                for identifier in ("service-name", "sid"):
                    coordinates.update(
                        connection_type=identifier,
                        service_name="FREEPDB1" if identifier == "service-name" else "",
                        sid="FREE" if identifier == "sid" else "",
                    )
                    with self.subTest(profile=profile_id, identifier=identifier):
                        intent = profile.prepare(coordinates)
                        target = OracleCoreDestination.from_bytes(intent.destination)
                        self.assertEqual(target.connection_type, identifier)
                        for role in (target.operator, target.runtime):
                            native = role(None)
                            self.assertEqual(native.service_name, coordinates["service_name"])
                            self.assertEqual(native.sid, coordinates["sid"])
                        active = "sid" if identifier == "sid" else "service_name"
                        inactive = "service_name" if identifier == "sid" else "sid"
                        for invalid in (
                            {**coordinates, active: ""},
                            {**coordinates, inactive: "ambiguous"},
                            {**coordinates, "connection_type": "unknown"},
                        ):
                            with self.assertRaises((CoreStorageUnavailable, ValueError)):
                                profile.prepare(invalid)

    def test_old_service_coordinates_remain_readable_and_ambiguous_targets_fail(self):
        import json

        from branespace.data_layer.oracle.database.destination import OracleCoreDestination

        original = dict(
            host="localhost",
            port=1521,
            service_name="FREEPDB1",
            namespace="BRANE_CORE",
            runtime_user="BRANE_RUNTIME",
            operator_user="BRANE_CORE",
            runtime_secret_ref="env:BRANE_RUNTIME",
            operator_secret_ref="env:BRANE_OPERATOR",
        )
        content = (json.dumps(original, sort_keys=True, separators=(",", ":")) + "\n").encode()
        target = OracleCoreDestination.from_bytes(content)
        self.assertEqual(target.connection_type, "service-name")
        self.assertEqual(target.sid, "")
        for change in (dict(sid="FREE"), dict(connection_type="sid"), dict(service_name="")):
            with self.assertRaises(CoreStorageUnavailable):
                replace(target, **change)

    def test_native_driver_and_managed_session_admission_use_the_selected_identifier(self):
        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationSession,
        )
        from branespace.data_layer.oracle.database import connection as native
        from branespace.data_layer.oracle.runtime import namespace
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        for service_name, sid in (("FREEPDB1", ""), ("", "FREE")):
            with self.subTest(service_name=service_name, sid=sid):
                target = native.OracleDestination(
                    host="127.0.0.1",
                    port=1521,
                    service_name=service_name,
                    sid=sid,
                    user="BRANE_RUNTIME",
                    namespace="BRANE_CORE",
                    password=lambda: "synthetic",
                    local_tcp=True,
                )
                connection = Mock()
                connection.username = target.user
                connection.transaction_in_progress = False
                connection.dsn = oracledb.ConnectParams(
                    host=target.host,
                    port=target.port,
                    service_name=service_name or None,
                    sid=sid or None,
                ).get_connect_string()
                with (
                    patch.object(native.oracledb, "connect", return_value=connection) as connect,
                    patch.object(native, "execute"),
                    patch.object(native, "row", return_value={"name": "BRANE_CORE"}),
                    patch.object(native, "rows", return_value=[]),
                ):
                    with native.open_connection(target, namespace_required=False) as opened:
                        self.assertIs(opened, connection)
                    self.assertEqual(connect.call_args.kwargs["service_name"], service_name or None)
                    self.assertEqual(connect.call_args.kwargs["sid"], sid or None)
                session = OracleConversationSession(connection)
                with patch.object(namespace, "row", return_value={"namespace": "BRANE_CORE"}):
                    self.assertIs(namespace._require_oracle_session(session, target), connection)
                    wrong = replace(target, service_name=sid, sid=service_name)
                    with self.assertRaises(NamespaceAdmissionError):
                        namespace._require_oracle_session(session, wrong)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleBackupCatalogMigrationTests(unittest.TestCase):
    def assert_backup_fingerprint(self, fixture, revision=None):
        from branespace.data_layer.oracle.database import catalog, migrations
        from branespace.data_layer.oracle.database.snapshot import native_snapshot
        from tests.support.substrate.oracle_identity import anchor

        with fixture.session(owner=True) as session, session.transactions.transaction() as scope:
            history = anchor(session, scope)
        with open_connection(fixture.owner) as connection:
            # Use the compiled profile, not a profile generated from this test's schema.
            observed = catalog.require_catalog(connection)
            with native_snapshot(
                SimpleNamespace(_require_open=lambda: None), connection, history, revision
            ) as snapshot:
                fingerprint = snapshot.fingerprint()
            self.assertEqual(fingerprint.migration_digest, migrations.manifest_digest())
            self.assertEqual(
                set(dict(fingerprint.table_counts)),
                {table["table_name"] for table in observed["tables"]},
            )
        with fixture.session() as session, session.transactions.read_snapshot():
            rows(session.connection, "SELECT COUNT(*) AS count FROM relevance_message_vectors")

    def test_fresh_schema_matches_compiled_backup_profile(self):
        from tests.support.substrate.oracle_identity import initialize_fixture

        self.assert_backup_fingerprint(initialize_fixture(self))

    def test_forward_view_repair_preserves_data_history_and_runtime_access(self):
        from branespace.data_layer.oracle.database import catalog, migrations, schema
        from branespace.data_layer.oracle.runtime import personal, provider_selection
        from tests.support.substrate.oracle_identity import initialize_fixture

        target = migrations.load_migrations()
        previous = tuple(item for item in target if item.version < "0037.")
        with ExitStack() as stack:
            for module in (migrations, schema, personal, provider_selection):
                stack.enter_context(patch.object(module, "load_migrations", return_value=previous))
            fixture = initialize_fixture(self)
            with fixture.session() as session, session.transactions.transaction() as scope:
                brane = session.service.create_brane_in_current_transaction(
                    scope=scope, brane_type="core.test.preserved", actor_id="local.node.operator"
                )
            with open_connection(fixture.owner) as connection:
                history = rows(
                    connection,
                    "SELECT version,name,checksum,outcome FROM core_schema_migrations ORDER BY version",
                )
                with self.assertRaisesRegex(CoreStorageUnavailable, "unsupported view inventory"):
                    catalog.read_catalog(connection)

        before = CoreStorageRevision(
            fixture.identity, 1, "1" * 64, fixture.identity.bootstrap_digest
        )
        after = replace(before, revision=2, artifact_digest="2" * 64, binding_digest="3" * 64)
        bootstrap = OraclePersonalCoreStorageBootstrap(fixture.owner, fixture.runtime)
        pending = len(target) - len(previous)
        self.assertEqual(len(bootstrap.inspect_maintenance(before, after).pending), pending)
        self.assertEqual(bootstrap.maintain(before, after, migrations.manifest_digest()), pending)
        bootstrap.require_ready(fixture.identity)
        bootstrap.require_revision(after)
        with open_connection(fixture.owner) as connection:
            self.assertEqual(
                rows(
                    connection,
                    "SELECT version,name,checksum,outcome FROM core_schema_migrations ORDER BY version",
                )[: len(history)],
                history,
            )
        with fixture.session() as session, session.transactions.read_snapshot():
            self.assertEqual(session.service.get_brane(brane.id), brane)
        self.assert_backup_fingerprint(fixture, after)


class OracleFreshStartupTests(OracleRestoreFixture):
    def fresh_destinations(self):
        names = ["BRANE_F_" + secrets.token_hex(6).upper() for _ in range(2)]
        passwords = ["R" + secrets.token_hex(24) + "x9" for _ in names]
        with self.native.admin() as connection, connection.cursor() as cursor:
            for name, password in zip(names, passwords, strict=True):
                cursor.execute(
                    f'CREATE USER {name} IDENTIFIED BY "{password}" DEFAULT TABLESPACE USERS QUOTA 128M ON USERS'
                )
                self.native.created_users.append(name)
                cursor.execute(f"GRANT CREATE SESSION TO {name}")
                self.native.grant_session_lock(cursor, name)
            cursor.execute(
                f"GRANT CREATE TABLE, CREATE TRIGGER, CREATE SEQUENCE, CREATE VIEW, CREATE PROCEDURE TO {names[0]}"
            )
            self.native.grant_sys_package(cursor, names[0], "DBMS_CRYPTO")
        operator = replace(
            self.operator, user=names[0], namespace=names[0], password=lambda: passwords[0]
        )
        runtime = replace(operator, user=names[1], password=lambda: passwords[1])
        return operator, runtime

    def test_personal_initialization_is_immediately_readable_and_idempotent(self):
        from branespace.data_layer.oracle.agents.composition.provider import (
            OracleConversationProofProvider,
        )

        operator, runtime = self.fresh_destinations()
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        revision = CoreStorageRevision(identity, 1, "2" * 64, "1" * 64)
        bootstrap = OraclePersonalCoreStorageBootstrap(operator, runtime)
        self.assertGreater(bootstrap.initialize(identity), 0)
        provider = OracleConversationProofProvider(
            runtime, identity.store_id, expected_revision=revision
        )
        self.addCleanup(provider.close)
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        bootstrap.require_ready(identity)
        bootstrap.require_revision(revision)
        self.assertEqual(bootstrap.initialize(identity), 0)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.history.current().identity, identity)

    def test_interrupted_ddl_requires_explicit_exact_repair_before_resume(self):
        from branespace.data_layer.oracle.database import migrations
        from branespace.data_layer.oracle.database.schema import _initialization_lock

        operator, runtime = self.fresh_destinations()
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        bootstrap = OraclePersonalCoreStorageBootstrap(operator, runtime)
        first = migrations.load_migrations()[0]
        execute = migrations.execute

        def lost_acknowledgement(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            if statement == first.source:
                raise OSError("synthetic DDL acknowledgement loss")
            return result

        with (
            patch.object(migrations, "execute", side_effect=lost_acknowledgement),
            self.assertRaises(OSError),
        ):
            bootstrap.initialize(identity)
        with self.assertRaises(CoreStorageUnavailable):
            bootstrap.initialize(identity)
        with open_connection(operator, namespace_required=False) as connection:
            self.assertEqual(
                rows(connection, "SELECT outcome FROM core_schema_migrations"),
                ({"outcome": "started"},),
            )
            with _initialization_lock(connection, operator.namespace) as lease:

                def verified():
                    return rows(
                        connection,
                        "SELECT column_name,data_type,data_precision,data_scale,nullable "
                        "FROM user_tab_columns WHERE table_name='CORE_WRITE_SERIALIZATION' "
                        "ORDER BY column_id",
                    ) == (
                        {
                            "column_name": "SINGLETON",
                            "data_type": "NUMBER",
                            "data_precision": 1,
                            "data_scale": 0,
                            "nullable": "N",
                        },
                        {
                            "column_name": "EVENT_HEAD",
                            "data_type": "NUMBER",
                            "data_precision": 19,
                            "data_scale": 0,
                            "nullable": "N",
                        },
                    )

                migrations.confirm_migration_repair(
                    connection,
                    first.version,
                    first.checksum,
                    verified,
                    require_custody=lease.require_held,
                )
        self.assertGreater(bootstrap.initialize(identity), 0)
        bootstrap.require_ready(identity)


class OracleLocalAuthorityTests(OracleRestoreFixture):
    def test_shared_permission_and_embedding_reads_withhold_false_cleanup(self):
        from tests.integration.models.provider_options.test_selected_storage import (
            assert_shared_authority_read_cleanup,
        )

        assert_shared_authority_read_cleanup(self, self.provider())

    def test_preparation_cursor_row_reuses_only_current_read_phase(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            assert_preparation_cursor_row_owned_reuse,
        )

        assert_preparation_cursor_row_owned_reuse(self, self.provider())

    def test_unconfirmed_read_cleanup_withholds_browser_binding(self):
        from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
            assert_unconfirmed_binding_read_withheld,
        )

        assert_unconfirmed_binding_read_withheld(self, self.store())

    def store(self):
        from branespace.data_layer.oracle.governance.identity.browser_bindings import (
            OracleLocalShellBrowserBindingStore,
        )

        return OracleLocalShellBrowserBindingStore(
            self.runtime, self.identity.store_id, expected_revision=self.revision
        )

    def test_browser_registration_reopen_observation_revocation_and_rebuild(self):
        registration = _registration()
        first = self.store().register(registration, active_binding_limit=16)
        self.assertTrue(first.created)
        self.assertEqual(
            self.store().get_by_registration_request(registration.registration_request_id),
            first.binding,
        )
        self.assertFalse(self.store().register(registration, active_binding_limit=16).created)
        self.assertTrue(
            self.store().is_active(
                registration.binding_id,
                installation_id=registration.installation_id,
                shell_origin=registration.shell_origin,
            )
        )
        self.assertEqual(
            self.store().list_for_installation(registration.installation_id), (first.binding,)
        )
        self.store().record_last_used(binding_id=registration.binding_id)
        observed = self.store().get(registration.binding_id)
        self.assertIsNotNone(observed.last_used_at)
        request = LocalShellBrowserBindingRevocation(
            registration.binding_id, str(uuid4()), "user_requested"
        )
        revoked = self.store().revoke(request)
        self.assertFalse(revoked.binding.active)
        self.assertFalse(self.store().revoke(request).created)
        self.assertEqual(self.store().get(registration.binding_id), revoked.binding)
        self.assertEqual(self.store().rebuild_projection(), 1)
        self.assertFalse(self.store().get(registration.binding_id).active)

    def test_browser_quota_conflict_and_native_immutability(self):
        import oracledb

        from branespace.data_layer.oracle.database.statements import execute

        registration = _registration()
        self.store().register(registration, active_binding_limit=1)
        with self.assertRaises(BindingConflictError):
            self.store().register(
                replace(registration, shell_origin="http://127.0.0.1:65534"), active_binding_limit=1
            )
        other = replace(
            registration,
            binding_id=str(uuid4()),
            binding_brane_id=str(uuid4()),
            registration_request_id=str(uuid4()),
            registration_grant_id=str(uuid4()),
        )
        with self.assertRaises(BindingQuotaExceededError):
            self.store().register(other, active_binding_limit=1)
        with (
            self.provider().session() as session,
            session.transaction(),
            self.assertRaises(oracledb.DatabaseError),
        ):
            execute(
                session._connection,
                "UPDATE local_shell_browser_bindings SET installation_id=:id",
                {"id": str(uuid4())},
            )
        self.assertEqual(
            self.store().get(registration.binding_id).installation_id, registration.installation_id
        )

    def test_statistics_record_idempotence_read_and_rebuild(self):
        observation = NativeStatsObservation(
            str(uuid4()),
            "plugin.agent",
            "model.infer",
            "provider.model",
            "plugin.model",
            {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25},
        )
        self.statistics_repository().record(observation)
        self.statistics_repository().record(observation)
        today = datetime.now(UTC).date()
        summary = token_usage_summary(self.statistics_repository(), days=7, today=today)
        self.assertEqual((summary.total_tokens, summary.reported_calls), (125, 1))
        self.statistics_repository().rebuild()
        self.assertEqual(
            token_usage_summary(self.statistics_repository(), days=7, today=today), summary
        )


class OracleAgentRunStatisticsTests(OracleRestoreFixture):
    """Exact optional Run counts through the selected native repository."""

    @staticmethod
    def _scope():
        from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope

        return AgentRunStatsScope(*(str(uuid4()) for _ in range(3)))

    @staticmethod
    def _event(session, kind, source, payload):
        session.events.append(event_type=kind, source=source, actor_id="fixture", payload=payload)

    def _intent(self, session, scope, child, *, summary=False, source=None):
        self._event(
            session,
            "kernel.context.summary.requested"
            if summary
            else "kernel.agent.move.model_inference.intent_recorded",
            source or ("kernel.context" if summary else "kernel.agent.runtime"),
            {
                "invocation_id": scope.invocation_id,
                "job_id": scope.job_id,
                "run_id": scope.run_id,
                "child_model_invocation_id": child,
                "model_provider_id": "provider.model",
                "model_provider_plugin_id": "plugin.model",
            },
        )

    def _start(self, session, child, *, provider="provider.model"):
        self._event(
            session,
            "kernel.model.invocation.started",
            "kernel.model.invocation",
            {
                "invocation_id": child,
                "selected_provider_id": provider,
                "selected_provider_plugin_id": "plugin.model",
            },
        )

    def test_run_counts_keep_full_identities_duplicates_and_missing_reports(self):
        from branespace.kernel.domain.substrate.native_stats import (
            AgentRunStatsScope,
            NativeStatsAggregate,
        )

        selected, absent = self._scope(), self._scope()
        long_scope = AgentRunStatsScope("root" * 200, "job" * 200, "run" * 200)
        child, partial, missing = str(uuid4()), "é" * 128 + "partial", str(uuid4())
        collision, wrong_source, wrong_provider = "é" * 128 + "other", str(uuid4()), str(uuid4())
        oversized = "🙂" * 130 + "x" * 600
        observation_prefix = "p" * 255
        with self.provider().session() as session, session.transaction():
            for _ in range(2):
                self._intent(session, selected, child)
                self._start(session, child)
            self._intent(session, selected, partial)
            self._start(session, partial)
            self._intent(session, selected, missing, summary=True)
            self._start(session, missing)
            # Same 128-character prefix cannot substitute for the full child.
            self._intent(session, selected, collision)
            self._intent(session, selected, wrong_source, source="fixture.untrusted")
            self._start(session, wrong_source)
            self._intent(session, selected, wrong_provider)
            self._start(session, wrong_provider, provider="other.provider")
            self._intent(session, selected, 7)
            self._start(session, 7)
            self._intent(session, long_scope, oversized)
            self._start(session, oversized)
            self._intent(session, long_scope, observation_prefix + "other")
            self._start(session, observation_prefix + "other")
            # Exact root/job/run attribution still excludes nearby identities.
            for scope in (
                replace(selected, invocation_id=selected.invocation_id + "x"),
                replace(selected, job_id=selected.job_id + "x"),
                replace(selected, run_id=selected.run_id + "x"),
            ):
                self._intent(session, scope, child)
        repository = self.statistics_repository()
        for identity, metrics in (
            (child, {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25}),
            (partial, {INPUT_TOKENS: 0}),
            (observation_prefix, {INPUT_TOKENS: 888}),
            (wrong_source, {INPUT_TOKENS: 999}),
        ):
            repository.record(
                NativeStatsObservation(
                    identity,
                    "plugin.agent",
                    "model.infer",
                    "provider.model",
                    "plugin.model",
                    metrics,
                )
            )
        self.assertEqual(
            repository.read_agent_runs((selected, long_scope, absent)),
            {
                selected.invocation_id: NativeStatsAggregate(
                    {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25}, 3, 2, 2
                ),
                long_scope.invocation_id: NativeStatsAggregate({}, 2, 0, 2),
                absent.invocation_id: NativeStatsAggregate({}, 0, 0, 0),
            },
        )

    def test_run_batch_does_not_compare_every_intent_with_every_start(self):
        from time import perf_counter

        from branespace.data_layer.oracle.substrate import statistics

        scopes = tuple(self._scope() for _ in range(20))
        repository = self.statistics_repository()
        # Real unrelated reports make the invocation join's access path visible.
        for _ in range(32):
            repository.record(
                NativeStatsObservation(
                    str(uuid4()),
                    "plugin.agent",
                    "model.infer",
                    "provider.model",
                    "plugin.model",
                    {INPUT_TOKENS: 1},
                )
            )
        with self.provider().session() as session, session.transaction():
            for _ in range(1000):
                child = str(uuid4())
                self._start(session, child)
                self._intent(session, self._scope(), child)
            for scope in scopes:
                for summary in (False, True):
                    child = str(uuid4())
                    self._intent(session, scope, child, summary=summary)
                    self._start(session, child)
        with patch.object(statistics, "native_rows", wraps=statistics.native_rows) as read:
            started = perf_counter()
            result = self.statistics_repository().read_agent_runs(scopes)
            elapsed = (perf_counter() - started) * 1000
        self.assertEqual(read.call_count, 1)
        self.assertEqual(len(result), 20)
        self.assertTrue(
            all(
                row.attempted_calls == row.incomplete_calls == 2
                and row.reported_calls == 0
                and not row.values
                for row in result.values()
            )
        )
        # The status route must seek each selected Job, not revisit the whole
        # intent family. Inspect the plan actually used by this disposable schema.
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name,p.object_alias FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner "
                "AND LTRIM(s.sql_text,CHR(10)||CHR(13)||' ') LIKE :prefix",
                owner=self.operator.namespace,
                prefix="WITH requested AS (%",
            )
            plan = cursor.fetchall()
        self.assertTrue(
            any(
                (operation, options, name) == ("INDEX", "RANGE SCAN", "EVENTS_JOB_IDENTITY")
                for operation, options, name, _ in plan
            ),
            plan,
        )
        self.assertFalse(
            any(
                "FULL" in (options or "")
                and (
                    name in {"EVENTS", "NATIVE_STAT_OBSERVATIONS"}
                    or (alias or "").startswith('"O"@')
                )
                for operation, options, name, alias in plan
            ),
            plan,
        )
        print(f"oracle_run_statistics_20_scopes_ms={elapsed:.3f}")


@unittest.skipUnless(oracledb is not None, "requires the optional Oracle driver")
class OracleSetupAdmissionTests(unittest.TestCase):
    def test_http_prepare_pins_oracle_fields_and_keeps_sqlite_default(self):
        from fastapi.testclient import TestClient

        from branespace.app.runtime.storage.selection import BUNDLED_ORACLE_PROVIDER
        from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.app.server.application.storage_setup import create_storage_setup_app
        from branespace.bootstrap.storage.files import read_bindings

        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "home"
        origin = "http://127.0.0.1:39281"
        prefix = "/api/v1/storage-setup"
        authority = StorageSetupAuthority(home, origin, "127.0.0.1:39281")
        owner = StorageSetupOwner(home, generation_id=authority.generation_id)
        self.addCleanup(owner.close)
        with TestClient(
            create_storage_setup_app(owner=owner, authority=authority), base_url=origin
        ) as client:
            response = client.post(
                prefix + "/authority-handoff",
                headers={"Origin": origin},
                json={"handoff_code": authority.launch_url().split("=", 1)[1]},
            )
            self.assertEqual(response.status_code, 200)
            headers = {
                "Origin": origin,
                "Authorization": "Bearer " + response.json()["authority_token"],
            }
            catalog = client.post(prefix + "/inspect", headers=headers, json={}).json()["profiles"]
            self.assertEqual([p["engine"] for p in catalog if p["is_default"]], ["sqlite"])
            choices = [p for p in catalog if p["provider_id"] == BUNDLED_ORACLE_PROVIDER]
            self.assertEqual(
                {p["id"] for p in choices}, {"personal-core.v1", "managed-core.model-only.v1"}
            )
            choice = next(p for p in choices if p["id"] == "personal-core.v1")
            target = {
                "host": "localhost",
                "port": 1521,
                "service_name": "FREEPDB1",
                "namespace": "BRANE_OWNER",
                "operator_user": "BRANE_OWNER",
                "runtime_user": "BRANE_RUNTIME",
                "tls_root_certificate": "/synthetic/ca.pem",
                "tls_root_sha256": "a" * 64,
            }
            with patch(
                "branespace.data_layer.oracle.database.connection.oracledb.connect",
                side_effect=AssertionError("prepare opened storage"),
            ):
                response = client.post(
                    prefix + "/prepare",
                    headers=headers,
                    json={
                        "profile": choice["id"],
                        "provider_id": choice["provider_id"],
                        "artifact_digest": choice["artifact_digest"],
                        "destination": target,
                    },
                )
                self.assertEqual(response.status_code, 200)
                owner._thread.join(10)
                self.assertFalse(owner._thread.is_alive())
                result = client.post(prefix + "/inspect", headers=headers, json={}).json()
            self.assertEqual(result["operation"]["state"], "completed", result)
            self.assertEqual(result["intent"]["engine"], "oracle")
            self.assertEqual(
                result["intent"]["credentials"], {"runtime": "unentered", "operator": "unentered"}
            )
            self.assertEqual(read_bindings(home), (None, None))

    def test_missing_optional_driver_omits_oracle_choices(self):
        import importlib.util

        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        original = importlib.util.find_spec
        with patch(
            "branespace.app.runtime.storage_setup.profiles.importlib.util.find_spec",
            side_effect=lambda name: None if name == "oracledb" else original(name),
        ):
            self.assertFalse(any(p["engine"] == "oracle" for p in setup_catalog(home)))


class OracleAuthorizationQueryPlanTests(unittest.TestCase):
    def fixture(self, name):
        from tests.integration.substrate.restore.oracle import test_authorization_contracts

        fixture = getattr(test_authorization_contracts, name)()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def plan(self, fixture, fragment):
        with fixture.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name,p.object_alias "
                "FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner "
                "AND DBMS_LOB.INSTR(s.sql_fulltext,:fragment)>0",
                owner=fixture.operator.namespace,
                fragment=fragment,
            )
            plan = cursor.fetchall()
        self.assertTrue(plan)
        return plan

    def test_current_ceremony_uses_keyed_graph_reads(self):
        fixture = self.fixture("OracleCeremonyStoreContractTests")
        prepared = fixture.prepare()
        with fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            current = fixture.store(session, historical=True).get_current(prepared.authorization_id)
        fixture.assert_current_matches_history(fixture.read(), current)
        plan = self.plan(fixture, "selected_keys")
        self.assertFalse(
            any(
                operation == "TABLE ACCESS"
                and options == "FULL"
                and name in {"BRANES", "EVENTS", "RELATIONS", "RELATION_PARTICIPANTS"}
                for operation, options, name, _ in plan
            ),
            plan,
        )

    def test_source_slot_heads_do_not_scan_the_event_identity_index(self):
        fixture = self.fixture("OracleDiscoveryWriterTests")
        fixture.test_fixed_source_read_composes_ceremony_and_source_evidence()
        plan = self.plan(fixture, "input_registration_head_keys")
        self.assertTrue(
            any(
                operation == "INDEX"
                and "RANGE SCAN" in (options or "")
                and name == "OAUTH_SLOT_HEAD_IDX"
                for operation, options, name, _ in plan
            ),
            plan,
        )
        self.assertFalse(
            any(
                "FULL" in (options or "")
                and (
                    name in {"EVENTS", "BRANES", "RELATIONS", "RELATION_PARTICIPANTS"}
                    or any(
                        '"' + selected + '"@' in (alias or "")
                        for selected in (
                            "INPUT_HIT",
                            "INPUT_EVENT",
                            "EVENTS",
                            "RELATIONS",
                            "RELATION_PARTICIPANTS",
                        )
                    )
                )
                for operation, options, name, alias in plan
            ),
            plan,
        )


class OracleInputPrefixTests(InputPrefixContract, unittest.TestCase):
    def fixture(self):
        from tests.integration.substrate.restore.oracle.test_application_contracts import (
            OraclePendingInputContractTests,
        )

        fixture = OraclePendingInputContractTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def test_warm_input_inventory_uses_suffix_and_state_indexes(self):
        fixture = self.fixture()
        self.closed_input(fixture)
        self.assertEqual(self.inventory(fixture), ())
        self.assertEqual(self.inventory(fixture), ())
        with fixture.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner "
                "AND DBMS_LOB.INSTR(s.sql_fulltext,:fragment)>0",
                owner=fixture.operator.namespace,
                fragment="input_projection_change_revision",
            )
            plan = cursor.fetchall()
        self.assertTrue(plan)
        for index in (
            "EVENTS_EVENT_TYPE_IDX",
            "INPUT_PROJECTION_CHANGE_REVISION",
            "INPUT_WORKER_STATE_LOOKUP",
        ):
            self.assertTrue(
                any(
                    operation == "INDEX" and "RANGE SCAN" in (options or "") and name == index
                    for operation, options, name in plan
                ),
                plan,
            )
        self.assertFalse(
            any(
                "FULL" in (options or "")
                and name
                in {
                    "EVENTS",
                    "INPUT_PROJECTION_CHANGES",
                    "CONVERSATION_PENDING_INPUTS",
                    "EVENTS_EVENT_TYPE_IDX",
                    "INPUT_PROJECTION_CHANGE_REVISION",
                    "INPUT_WORKER_STATE_LOOKUP",
                }
                for _, options, name in plan
            ),
            plan,
        )
