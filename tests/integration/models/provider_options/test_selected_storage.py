"""Model and permission reads share fresh admission within one selected snapshot."""

import asyncio
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.app.services.governance.permissions.storage import (
    permission_read_session,
    runtime_authority_snapshot,
)
from branespace.app.services.models.embedding import bindings
from branespace.app.services.models.embedding.bound_storage import read_exact_embedding_grant
from branespace.app.services.models.provider_options.dtos import ModelProviderOptionsError
from branespace.app.services.models.provider_options.storage import model_options_storage
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantReadError,
    ScopedPermissionGrantReadError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.models.provider_options.runtime_authority_facts import (
    RuntimeAuthorityFactsContract,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
)
from tests.support.models.embedding_routes import _build_profile_embedding_fixture, _runtime


class SelectedModelReadContract(RuntimeAuthorityFactsContract):
    def test_event_commands_share_one_writer_and_reject_a_retired_scope(self):
        self.prepare()
        values = dict(
            event_type="synthetic.model.current_append",
            actor_id="test-user",
            source="synthetic.test",
            payload={"schema_version": 1},
        )
        with self.storage.phase_session() as owner:
            with owner.admitted_transaction() as (session, scope, _):
                event = session.events.append_in_current_transaction(scope=scope, **values)
                self.assertEqual(session.events.get_event(event.id), event)
            with owner.admitted_read() as (session, _):
                self.assertEqual(session.events.get_event(event.id), event)
                with self.assertRaises(TransactionScopeError):
                    session.events.append_in_current_transaction(scope=scope, **values)

    def test_event_command_cannot_acknowledge_prior_or_caught_partial_writes(self):
        self.prepare()
        values = dict(
            event_type="synthetic.model.unowned_append",
            actor_id="test-user",
            source="synthetic.test",
            payload={"schema_version": 1},
        )
        written = []
        for mutation in ("prior", "partial_failure", "payload_callback"):
            with self.subTest(mutation=mutation):
                with (
                    self.storage.phase_session() as owner,
                    self.assertRaises(TransactionScopeError),
                    owner.admitted_transaction() as (session, scope, _),
                ):
                    append = session.events.append
                    if mutation == "partial_failure":

                        def fail_after_write(append=append, **arguments):
                            written.append(append(**arguments).id)
                            raise RuntimeError("synthetic append failure")

                        with (
                            patch.object(session.events, "append", side_effect=fail_after_write),
                            self.assertRaises(RuntimeError),
                        ):
                            session.events.append_in_current_transaction(scope=scope, **values)
                    elif mutation == "payload_callback":

                        class WritingPayload(dict):
                            def items(self, append=append):
                                written.append(append(**values).id)
                                return super().items()

                        with self.assertRaises(TransactionScopeError):
                            session.events.append_in_current_transaction(
                                scope=scope,
                                **(values | {"payload": WritingPayload(schema_version=1)}),
                            )
                    else:
                        written.append(append(**values).id)
                        with self.assertRaises(TransactionScopeError):
                            session.events.append_in_current_transaction(scope=scope, **values)
                with (
                    self.storage.phase_session(readonly=True) as owner,
                    owner.admitted_read() as (session, _),
                ):
                    self.assertTrue(
                        all(session.events.get_event(event_id) is None for event_id in written)
                    )

    def test_standalone_runtime_reader_observes_changes_without_adopting_foreign_cursor(self):
        self.prepare()
        reader = self.storage.preparation_reader()
        self.addCleanup(reader.close)
        initial = reader.read(runtime_only=True)
        unchanged = reader.read(cursor=initial.cursor, runtime_only=True)
        self.assertFalse(unchanged.invalidate_all)
        self.assertEqual(unchanged.changed_keys, frozenset())
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="test-user",
                payload={"plugin_id": "test.changed"},
            )
        changed = reader.read(cursor=initial.cursor, runtime_only=True)
        self.assertEqual(
            changed.changed_keys,
            frozenset({("plugin", "test.changed"), ("plugin_runtime", "test.changed")}),
        )
        self.assertFalse(changed.invalidate_all)
        foreign = reader.read(cursor=replace(changed.cursor, history_id=str(uuid4())))
        self.assertTrue(foreign.invalidate_all)
        self.assertEqual(foreign.reason, "database_changed")
        self.assertEqual(foreign.cursor, changed.cursor)

    def test_current_grant_read_preserves_absence_long_keys_and_regrant_revision(self):
        self.prepare()
        with self.storage.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            read = session.scoped_permissions.get_current_with_event_revision
            self.assertEqual(read(**self.selectors), (None, None))
            long_key = self.selectors | {"caller_plugin_id": "test." + "Ž☕" * 2500}
            for key in (self.selectors, long_key):
                service.grant(**key, authority_scope=self.scope.payload, actor_id="test-user")
            first, revision = read(**self.selectors)
            service.revoke(**self.selectors, actor_id="test-user")
            revoked, revoke_revision = read(**self.selectors)
            self.assertIs(revoked.status, ScopedPermissionGrantStatus.REVOKED)
            self.assertGreater(revoke_revision, revision)
            self.assertIs(read(**long_key)[0].status, ScopedPermissionGrantStatus.ACTIVE)
            self.assertEqual(
                read(**(self.selectors | {"caller_plugin_id": "Test.caller"})), (None, None)
            )
            service.grant(
                **self.selectors, authority_scope=self.scope.payload, actor_id="test-user"
            )
            regranted, regrant_revision = read(**self.selectors)
            self.assertEqual(regranted.to_grant(), first.to_grant())
            self.assertGreater(regrant_revision, revoke_revision)

    def test_current_grant_read_rejects_either_missing_side_and_wrong_source(self):
        self.prepare()
        with self.storage.session() as session:
            for kind in ("projection_only", "canonical_only", "wrong_source"):
                key = self.selectors | {"caller_plugin_id": "test." + kind}
                with session.transaction():
                    if kind != "canonical_only":
                        session.scoped_permissions.grant(
                            **key, authority_scope=self.scope.payload, granted_by="test-user"
                        )
                    if kind != "projection_only":
                        session.events.append(
                            event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                            source="test.foreign"
                            if kind == "wrong_source"
                            else SCOPED_PERMISSION_EVENT_SOURCE,
                            actor_id="test-user",
                            payload=dict(key, authority_scope=self.scope.payload),
                        )
                with self.subTest(kind=kind), self.assertRaises(ScopedPermissionGrantReadError):
                    session.scoped_permissions.get_current_with_event_revision(**key)

    def test_runtime_changes_share_admission_and_observe_the_next_phase(self):
        self.prepare()
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            reader = session.preparation_changes
            with patch.object(
                type(session.history),
                "require_current",
                side_effect=AssertionError("duplicate history admission"),
            ):
                initial = reader.read(runtime_only=True)
                self.assertTrue(initial.invalidate_all)
                for _ in range(12):
                    changes = reader.read(cursor=initial.cursor, runtime_only=True)
                    self.assertFalse(changes.invalidate_all)
                    self.assertFalse(changes.changed_keys)
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read(cursor=initial.cursor, runtime_only=True)
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="test-user",
                payload={"plugin_id": "test.changed"},
            )
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            changes = session.preparation_changes.read(cursor=initial.cursor, runtime_only=True)
            self.assertFalse(changes.invalidate_all)
            self.assertIn(("plugin_runtime", "test.changed"), changes.changed_keys)
            self.assertGreater(changes.cursor.sequence, initial.cursor.sequence)

    def test_runtime_changes_reject_substituted_participant_and_admission(self):
        self.prepare()
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            reader = session.preparation_changes
            for target, field, value in (
                (session, "preparation_changes", object()),
                (reader, "_transactions", object()),
                (
                    reader,
                    "_expected_history",
                    replace(
                        self.publication.history,
                        identity=replace(self.publication.history.identity, store_id=str(uuid4())),
                    ),
                ),
            ):
                with (
                    self.subTest(field=field),
                    patch.object(target, field, value),
                    self.assertRaises(ProfilePreparationChangesUnavailable),
                ):
                    reader.read(cursor=self.publication.cursor, runtime_only=True)

    def prepare(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            cursor = session.preparation_changes.read().cursor
        self.publication = RuntimePublicationMetadata(
            cursor=cursor,
            home=self.home.resolve(),
            storage_provider=self.storage,
            history=history,
            source_records=(),
            source_errors=(),
            source_conflicts=(),
            releases=(),
            activation_namespace=(),
            activation_candidates=(),
        )
        self.runtime = replace(
            PluginRuntimeLoadingResult.empty(), _publication_metadata=self.publication
        )
        self.scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id="test.embedding.provider",
            provider_plugin_id="test.embedding",
            provider_class="local_runtime",
            model_id="test-model",
            vector_space_digest="sha256:" + "a" * 64,
            data_egress_class="local_process",
            connection_type_id=None,
        )
        self.selectors = dict(
            caller_plugin_id="test.caller",
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=self.scope.schema_id,
            authority_scope_digest=self.scope.digest,
        )

    def change_grant(self, *, revoke=False):
        with self.storage.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            if revoke:
                service.revoke(**self.selectors, actor_id="test-user")
            else:
                service.grant(
                    **self.selectors, authority_scope=self.scope.payload, actor_id="test-user"
                )

    def read_grant(self, *, runtime=None):
        return read_exact_embedding_grant(
            app_home=self.home,
            caller_plugin_id="test.caller",
            scope=self.scope,
            runtime_snapshot=self.runtime if runtime is None else runtime,
        )

    @contextmanager
    def observe_reads(self):
        phase_session = self.storage.phase_session
        state = {"acquisitions": 0, "active": False}

        @contextmanager
        def phase(**options):
            with phase_session(**options) as owner:
                admitted_read = owner.admitted_read

                @contextmanager
                def read():
                    with admitted_read() as result:
                        state["acquisitions"] += 1
                        state["active"] = True
                        try:
                            # Reopening history here would repeat admission from the same snapshot.
                            with patch.object(
                                result[0].history,
                                "require_current",
                                side_effect=AssertionError("duplicate history query"),
                            ):
                                yield result
                        finally:
                            state["active"] = False

                yield SimpleNamespace(admitted_read=read)

        with patch.object(type(self.storage), "phase_session", lambda _, **kw: phase(**kw)):
            yield state

    def test_permission_reader_shares_one_admission_and_forgets_it_on_exit(self):
        self.prepare()
        self.change_grant()
        with self.observe_reads() as state:
            for _ in range(2):
                with permission_read_session(self.home, self.storage) as session:
                    for _ in range(16):
                        self.assertEqual(
                            session.require_observed_history(self.publication.history),
                            self.publication.history,
                        )
                    record, _ = session.scoped_permissions.get_current_with_event_revision(
                        **self.selectors
                    )
                    self.assertEqual(record.status, ScopedPermissionGrantStatus.ACTIVE)
            self.assertEqual(state["acquisitions"], 2)
            self.assertFalse(state["active"])

    def test_exact_embedding_grant_observes_revocation_between_reads(self):
        self.prepare()
        self.change_grant()
        with self.observe_reads() as state:
            self.assertEqual(self.read_grant().status, ScopedPermissionGrantStatus.ACTIVE)
            self.change_grant(revoke=True)
            self.assertEqual(self.read_grant().status, ScopedPermissionGrantStatus.REVOKED)
            self.assertEqual(state["acquisitions"], 2)

    def test_runtime_authority_reader_shares_admission_and_observes_revocation(self):
        self.prepare()
        self.change_grant()
        with self.observe_reads() as state:
            for status in (ScopedPermissionGrantStatus.ACTIVE, ScopedPermissionGrantStatus.REVOKED):
                with runtime_authority_snapshot(
                    home=self.home,
                    runtime_loading_result=self.runtime,
                    storage_provider=self.storage,
                ) as session:
                    record, _ = session.scoped_permissions.get_current_with_event_revision(
                        **self.selectors
                    )
                    self.assertIs(record.status, status)
                self.assertFalse(state["active"])
                if status is ScopedPermissionGrantStatus.ACTIVE:
                    self.change_grant(revoke=True)
            self.assertEqual(state["acquisitions"], 2)

    def test_model_currentness_checks_history_without_repeating_admission(self):
        self.prepare()
        _, require_current = model_options_storage(self.home, self.runtime)
        with self.observe_reads() as state:
            require_current()
            require_current()
            self.assertEqual(state["acquisitions"], 2)

    def test_model_currentness_preserves_namespace_and_scoped_runtime_checks(self):
        self.prepare()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="test-user",
                payload={"plugin_id": "test.unrelated"},
            )
        _, require_current = model_options_storage(self.home, self.runtime)
        with self.assertRaises(ModelProviderOptionsError):
            require_current()
        calls = []
        with self.observe_reads() as state:

            def scoped_check():
                self.assertFalse(state["active"], "callback held a storage snapshot")
                calls.append(True)

            _, require_current = model_options_storage(
                self.home, self.runtime, revalidate=scoped_check
            )
            require_current()
        self.assertEqual(calls, [True])
        _, require_current = model_options_storage(
            self.home, self.runtime, revalidate=lambda: "selected route changed"
        )
        with self.assertRaises(ModelProviderOptionsError):
            require_current()

    def test_confirmation_failure_withholds_permission_and_embedding_results(self):
        self.prepare()
        self.change_grant()
        phase_session = self.storage.phase_session
        releases = []

        @contextmanager
        def failed_release(_, **options):
            with phase_session(**options) as owner:
                yield owner
            releases.append(True)
            raise CoreStorageUnavailable("synthetic read cleanup failure")

        with patch.object(type(self.storage), "phase_session", failed_release):
            with (
                self.assertRaises(PermissionGrantReadError),
                permission_read_session(self.home, self.storage) as session,
            ):
                record, _ = session.scoped_permissions.get_current_with_event_revision(
                    **self.selectors
                )
                self.assertIs(record.status, ScopedPermissionGrantStatus.ACTIVE)
            with self.assertRaises(CoreStorageUnavailable):
                self.read_grant()
            _, require_current = model_options_storage(self.home, self.runtime)
            with self.assertRaises(ModelProviderOptionsError):
                require_current()
        self.assertEqual(len(releases), 3)

    def test_foreign_history_and_home_are_rejected(self):
        self.prepare()
        other_history = replace(
            self.publication.history,
            identity=replace(self.publication.history.identity, store_id=str(uuid4())),
        )
        for changed, publication in (
            ("history", replace(self.publication, history=other_history)),
            ("home", replace(self.publication, home=self.home.parent / "other")),
        ):
            runtime = replace(self.runtime, _publication_metadata=publication)
            with self.subTest(changed=changed):
                with self.assertRaises(ModelProviderOptionsError):
                    _, require_current = model_options_storage(self.home, runtime)
                    require_current()
                with self.assertRaises((CoreStorageUnavailable, ValueError)):
                    self.read_grant(runtime=runtime)


class SQLiteSelectedModelReadTests(SelectedModelReadContract, unittest.TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()

    def test_current_runtime_and_grant_reads_each_use_one_statement(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.prepare()
        self.change_grant()
        reader = self.storage.preparation_reader()
        self.addCleanup(reader.close)
        cursor = reader.read().cursor
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with meter.enabled():
            for index in range(2):
                with meter.measure(f"current_{index}"):
                    self.assertEqual(reader.read(cursor=cursor).cursor, cursor)
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                for index in range(2):
                    with meter.measure(f"grant_{index}"):
                        record, revision = (
                            session.scoped_permissions.get_current_with_event_revision(
                                **self.selectors
                            )
                        )
                    self.assertIs(record.status, ScopedPermissionGrantStatus.ACTIVE)
                    self.assertGreater(revision, 0)
        report = meter.report()
        self.assertTrue(report["valid"])
        for name in ("current_0", "current_1", "grant_0", "grant_1"):
            with self.subTest(read=name):
                self.assertEqual(report["windows"][name]["product"]["execute"], 1)

    def test_scoped_grant_validation_failure_closes_only_the_snapshot_it_opened(self):
        from branespace.data_layer.sqlite.governance.permissions import scoped_store

        self.prepare()
        self.change_grant()
        with self.storage.session(readonly=True) as session:
            read = session.scoped_permissions.get_current_with_event_revision
            for caller_owns_snapshot in (False, True):
                with (
                    self.subTest(caller_owns_snapshot=caller_owns_snapshot),
                    session.read_snapshot() if caller_owns_snapshot else nullcontext(),
                ):
                    with (
                        patch.object(
                            scoped_store, "_require_canonical_record", side_effect=ValueError
                        ),
                        self.assertRaises(ScopedPermissionGrantReadError),
                    ):
                        read(**self.selectors)
                    self.assertEqual(session._connection.in_transaction, caller_owns_snapshot)
                    record, revision = read(**self.selectors)
                    self.assertIs(record.status, ScopedPermissionGrantStatus.ACTIVE)
                    self.assertGreater(revision, 0)
                    self.assertEqual(session._connection.in_transaction, caller_owns_snapshot)


class PostgreSQLSelectedModelReadTests(SelectedModelReadContract, PostgreSQLRestoreFixture):
    dialect = "postgresql"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = self.provider(history)


class _NativeRuntimeAuthorityContract(RuntimeAuthorityFactsContract):
    change_grant = SelectedModelReadContract.change_grant

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = self.provider(history)

    def prepare(self):
        native_runtime = self.runtime
        SelectedModelReadContract.prepare(self)
        self.runtime = native_runtime


class MySQLRuntimeAuthorityTests(_NativeRuntimeAuthorityContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleRuntimeAuthorityTests(_NativeRuntimeAuthorityContract, OracleRestoreFixture):
    dialect = "oracle"


class SQLServerRuntimeAuthorityTests(_NativeRuntimeAuthorityContract, SQLServerRestoreFixture):
    dialect = "sqlserver"


class PublishedEmbeddingModelReadTests(unittest.TestCase):
    """Exercise the captured resolver through a real mounted publication."""

    observe_reads = SelectedModelReadContract.observe_reads

    def setUp(self):
        for target in ("socket.getaddrinfo", "socket.socket.connect", "socket.socket.bind"):
            self.enterContext(patch(target, side_effect=AssertionError("network prohibited")))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fixture = _build_profile_embedding_fixture(root)
        self.home = self.fixture.app_home
        self.roots = (self.fixture.plugin_source_root,)
        runtime = _runtime(self.fixture)
        self.storage = runtime._publication_metadata.storage_provider
        self.callbacks = []
        self.read_state = {"active": False}
        self.provider_action = lambda: None
        self.host_action = lambda: None

        def wrap(reference):
            def resolve(query, context):
                self.assertFalse(self.read_state["active"], "resolver held a storage snapshot")
                self.callbacks.append("resolver")
                result = reference.resolver(query, context)
                self.provider_action()
                return result

            return replace(reference, resolver=resolve)

        self.runtime = replace(
            runtime,
            model_provider_option_resolvers=tuple(
                wrap(reference) for reference in runtime.model_provider_option_resolvers
            ),
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, loading_result=self.runtime, source_roots=self.roots
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.binding, self.seal = (
            bindings._resolve_profile_scoped_model_embedding_operation_binding(
                home=self.home,
                plugin_source_roots=self.roots,
                runtime_snapshot=self.runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
                host_revalidate=self.host_current,
                mounted_runtime=self.mounted,
            )
        )
        self.callbacks.clear()

    def host_current(self):
        self.assertFalse(self.read_state["active"], "host callback held a storage snapshot")
        self.callbacks.append("host")
        self.assertIs(
            self.mounted.loading_result_for_host(app_home=self.home, source_roots=self.roots),
            self.runtime,
        )
        return self.host_action()

    def inspect(self, route=None):
        return bindings._resolve_profile_scoped_model_embedding_vector_space(
            runtime_snapshot=self.runtime,
            route=self.seal._route if route is None else route,
            host_revalidate=self.host_current,
        )

    def test_embedding_route_and_history_share_each_model_read(self):
        reader = self.seal._route._publication._state.reader
        with (
            self.observe_reads() as state,
            patch.object(reader, "read", side_effect=AssertionError("standalone runtime read")),
        ):
            self.read_state = state
            self.assertEqual(self.inspect(), self.binding.vector_space)
            self.assertEqual(state["acquisitions"], 2)
        self.assertEqual(self.callbacks, ["host", "resolver", "host"])

    def test_next_model_read_rejects_a_runtime_change_during_the_resolver(self):
        def disable_selected():
            with self.storage.session() as session, session.transaction():
                session.events.append(
                    event_type=PLUGIN_DISABLED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id="test-user",
                    payload={"plugin_id": FIXTURE_PROVIDER_PLUGIN_ID},
                )

        self.provider_action = disable_selected
        with self.observe_reads() as state:
            self.read_state = state
            with self.assertRaises(ModelProviderOptionsError):
                self.inspect()
        self.assertEqual(state["acquisitions"], 2)
        self.assertEqual(self.callbacks, ["host", "resolver"])

    def test_host_revalidation_failure_still_withholds_the_model(self):
        self.host_action = lambda: "host changed"
        with self.observe_reads() as state:
            self.read_state = state
            with self.assertRaises(ModelProviderOptionsError):
                self.inspect()
        self.assertEqual(self.callbacks, ["host"])

    def test_confirmation_failure_prevents_both_callbacks(self):
        phase_session = type(self.storage).phase_session
        confirmations = []

        @contextmanager
        def unconfirmed_read(provider, **options):
            with phase_session(provider, **options) as owner:
                yield owner
            receipt = owner._session._fact_cleanup_receipt
            confirmations.append((provider is self.storage, options["readonly"], receipt.confirmed))
            receipt.confirmed = False

        with (
            patch.object(type(self.storage), "phase_session", unconfirmed_read),
            self.assertRaises(ModelProviderOptionsError),
        ):
            self.inspect()
        self.assertEqual(confirmations, [(True, True, True)])
        self.assertEqual(self.callbacks, [])

    def test_shared_read_rejects_substituted_publication_and_route(self):
        route = self.seal._route
        for changed in (
            replace(route, _publication=None),
            replace(route, _publication_identity=None),
            replace(route, options_resolver_callable=lambda *_: ()),
        ):
            with self.subTest(route=changed), self.assertRaises(ModelProviderOptionsError):
                self.inspect(changed)
        self.assertEqual(self.callbacks, [])


def assert_shared_authority_read_cleanup(case, provider):
    """Exercise actual selected owners, including successful-yield false receipts."""
    from types import SimpleNamespace

    from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
    from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
        RuntimePublicationMetadata,
    )
    from branespace.app.services.governance.permissions.storage import (
        permission_read_session,
        runtime_authority_snapshot,
        runtime_authority_transaction,
    )
    from branespace.app.services.models.embedding.bound_storage import read_exact_embedding_grant
    from branespace.kernel.ports.governance.permissions import (
        PermissionGrantReadError,
        ScopedPermissionGrantReadError,
    )
    from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

    home = Path(case.enterContext(tempfile.TemporaryDirectory())).resolve()
    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
        cursor = session.preparation_changes.read().cursor
    registry = ActiveCapabilityRegistry()
    registry.seal()
    runtime = PluginRuntimeLoadingResult(
        (),
        registry,
        _publication_metadata=(
            RuntimePublicationMetadata(cursor, home, provider, (), (), (), (), (), (), history)
        ),
    )
    scope = SimpleNamespace(schema_id="fixture.embedding.authority.v1", digest="sha256:" + "1" * 64)

    def embedding():
        return read_exact_embedding_grant(
            app_home=home,
            caller_plugin_id="ai.fixture.embedding",
            scope=scope,
            runtime_snapshot=runtime,
        )

    def permission():
        with permission_read_session(home, provider, expected_history=history) as session:
            session.require_observed_history(history)
        return None

    def scoped():
        with runtime_authority_snapshot(
            home=home, runtime_loading_result=runtime, storage_provider=provider
        ):
            return None

    original = type(provider).phase_session
    releases = []

    @contextmanager
    def false_release(selected, **options):
        try:
            with original(selected, **options) as owner:
                yield owner
        finally:
            releases.append(True)
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

    for read, error in (
        (embedding, ValueError),
        (permission, PermissionGrantReadError),
        (scoped, ScopedPermissionGrantReadError),
    ):
        case.assertIsNone(read())
        with patch.object(type(provider), "phase_session", false_release), case.assertRaises(error):
            read()
    case.assertEqual(releases, [True, True, True])
    body = LookupError("original caller error")
    with (
        patch.object(type(provider), "phase_session", false_release),
        case.assertRaises(LookupError) as raised,
        permission_read_session(home, provider, expected_history=history),
    ):
        raise body
    case.assertIs(raised.exception, body)
    # A supplied session is borrowed: its enclosing owner alone publishes or refuses it.
    with (
        provider.phase_session(readonly=True, expected_history=history) as owner,
        owner.admitted_read() as (session, _),
    ):
        session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
        case.assertIsNone(
            read_exact_embedding_grant(
                app_home=home,
                caller_plugin_id="ai.fixture.embedding",
                scope=scope,
                runtime_snapshot=runtime,
                _session=session,
            )
        )

    from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

    original_session = type(provider).session
    writer_releases = []

    @contextmanager
    def unconfirmed_writer(selected, **options):
        with original_session(selected, **options) as session:
            yield session
        writer_releases.append(True)
        session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

    with (
        patch.object(type(provider), "session", unconfirmed_writer),
        case.assertRaises(TransactionOutcomeUnknownError),
        runtime_authority_transaction(
            home=home, runtime_loading_result=runtime, storage_provider=provider
        ) as (session, _),
    ):
        written = session.events.append(
            event_type="fixture.authority.committed",
            actor_id=None,
            source="fixture.authority",
            payload={},
        )
    case.assertEqual(writer_releases, [True])
    with provider.session(readonly=True) as session, session.read_snapshot():
        case.assertEqual(session.events.get_event(written.id), written)
        case.assertEqual(
            session.events.list_events_by_type(event_types=("fixture.authority.committed",)),
            (written,),
        )
