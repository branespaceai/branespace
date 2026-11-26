"""Saved MCP metadata owns one selected snapshot, including runtime currentness."""

import os
import sys
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.connections import disable_connection
from branespace.app.services.governance.connections.catalog.authority import CATALOG_CALLER
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
    RemoteCatalogObservationChanged,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.plugins.lifecycle import PluginLifecycleService
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_currentness_facts as native_fixture
from tests.integration.agents.function_tools.storage import test_launch as launch_fixture
from tests.support.extensions.mcp_gateway import fault_server, reply, tool

from .fixture import RemoteExecutionFixture
from .test_launch import SelectedRemoteLaunchContract


class PublicSavedFactsContract:
    def test_saved_public_source_acquires_complete_facts_before_materialization(self):
        from branespace.data_layer.agent_custody.graph_sets.catalogs import (
            read_public_saved_binding_facts,
        )
        from branespace.kernel.ports.tools.catalog_operations import PublicSavedBindingFacts

        self.arrange_profile()
        acquisition = read_public_saved_binding_facts.__code__
        materialize = self.catalog_authority._options._materialize_inputs.__func__.__code__
        with self.provider.session(readonly=True) as storage:
            ordinary = (
                storage.connections.get_active_with_event_revision.__func__.__code__,
                storage.remote_client_selections.get.__func__.__code__,
            )
        calls = []

        def observe(frame, event, result):
            if event == "return" and frame.f_code is acquisition:
                calls.append(("facts", type(result)))
            elif event == "call" and frame.f_code is materialize:
                calls.append("materialize")
            elif event == "call" and frame.f_code in ordinary:
                calls.append("ordinary")

        previous = sys.getprofile()
        try:
            sys.setprofile(observe)
            observed = self.saved_source()
        finally:
            sys.setprofile(previous)
        self.assertEqual(calls, [("facts", PublicSavedBindingFacts), "materialize"])
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)


class SavedSourceContract(RemoteExecutionFixture):
    def saved_source(self):
        (tool,) = self.profile.remote_tools
        return tool._binding_observation(maintenance=True, admitted_run=True)

    def test_saved_public_source_cold_declaration_and_custom_clock_use_ordinary_materialization(
        self,
    ):
        from branespace.data_layer.agent_custody.graph_sets.catalogs import (
            read_public_saved_binding_facts,
        )

        self.arrange_profile()
        options = self.catalog_authority._options
        acquisition, calls = read_public_saved_binding_facts.__code__, []

        def observe(frame, event, value):
            if event == "call" and frame.f_code is acquisition:
                calls.append("facts")

        clock = options._clock
        previous = sys.getprofile()
        try:
            sys.setprofile(observe)
            options._published_declarations = None
            first = self.saved_source()
            self.assertIsNotNone(options._published_declarations)

            def custom_clock():
                calls.append("clock")
                return clock()

            with patch.object(options, "_clock", custom_clock):
                second = self.saved_source()
        finally:
            sys.setprofile(previous)
        self.assertEqual(first.selection, second.selection)
        self.assertEqual(calls, ["clock"])

    def test_saved_public_source_preserves_complete_selection_history_and_clear_refusal(self):
        self.arrange_profile()
        initial = self.catalog_authority.read_client_selection(**self.query)
        current = initial
        for index in range(8):
            cleared = self.catalog_authority.clear_client_selection(
                **self.query,
                expected_revision=current.payload["revision"],
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            ).selection
            self.assertEqual(cleared.payload["revision"], current.payload["revision"] + 1)
            self.assertEqual(cleared.payload["state"], "cleared")
            if index == 0:
                with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                    self.saved_source()
            current = self.catalog_authority.save_client_selection(
                **self.query,
                expected_revision=cleared.payload["revision"],
                remote_client_options_snapshot_id=initial.payload[
                    "remote_client_options_snapshot_id"
                ],
                option_id=initial.payload["option_id"],
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            ).selection
        self.assertEqual(current.payload["revision"], initial.payload["revision"] + 16)
        observed = self.saved_source()
        self.assertEqual(observed.selection.option_id, initial.payload["option_id"])

    def test_saved_public_source_keeps_pinned_equivalent_readiness_and_permanent_changeback(self):
        self.arrange_profile()
        (prepared,) = self.profile.remote_tools
        original = self.saved_source()
        review = self.catalog_authority.inspect_saved(**self.query)

        def discover(name):
            with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool(name)]})):
                result = self.discovery.discover(
                    authority_requirement_id=review.authority_requirement_id,
                    command_origin="local.cli",
                )
            self.assertEqual(result.status, "observed")
            with self.provider.session(readonly=True) as storage, storage.read_snapshot():
                operation = storage.catalog_operations.get(result.operation_id)
                return storage.catalog_operations.require_observation_current(operation)

        equivalent = discover("synthetic")
        self.assertGreater(equivalent, prepared._readiness_revision)
        self.assertEqual(self.saved_source().readiness_revision, prepared._readiness_revision)
        refreshed = replace(prepared, _readiness_revision=equivalent)._binding_observation(
            maintenance=True,
            admitted_run=True,
        )
        self.assertEqual(refreshed.readiness_revision, equivalent)
        self.assertEqual(refreshed.journal, original.journal)
        discover("changed")
        with self.assertRaises(RemoteCatalogObservationChanged):
            self.saved_source()
        discover("synthetic")
        with self.assertRaises(RemoteCatalogObservationChanged):
            self.saved_source()

    @contextmanager
    def supplied_writer(self):
        (tool,) = self.profile.remote_tools
        generation = tool._route._runtime_snapshot
        with (
            self.provider.phase_session(
                expected_history=generation._publication_metadata.history
            ) as owner,
            owner.admitted_transaction() as (storage, scope, _),
            _borrow_published_runtime_sources(
                home=self.home,
                plugin_source_roots=(self.root,),
                mounted_runtime=self.mounted,
                runtime=generation,
                storage_session=storage,
                transaction_scope=scope,
            ) as inputs,
        ):
            self.assertIsNotNone(inputs)
            yield tool, storage, scope, inputs

    def supplied_source(self, tool, storage, scope, inputs):
        return tool._binding_observation(
            maintenance=True,
            admitted_run=True,
            _storage_session=storage,
            _transaction_scope=scope,
            _source_inputs=inputs,
        )

    def test_supplied_source_reads_fresh_namespace_in_the_current_writer(self):
        self.arrange_profile()
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        with self.supplied_writer() as args:
            _, storage, scope, _ = args
            code = storage.preparation_changes.read.__func__.__code__
            materialize = self.catalog_authority._options._capture.__func__.__code__
            calls = []

            def observe(frame, event, arg):
                if event == "call" and frame.f_code is code:
                    calls.append(frame.f_locals.get("scope"))
                elif event == "return" and frame.f_code is materialize:
                    calls.append("materialized")

            previous = sys.getprofile()
            try:
                sys.setprofile(observe)
                with patch.object(
                    type(reader), "read", side_effect=AssertionError("Independent namespace")
                ):
                    observed = self.supplied_source(*args)
            finally:
                sys.setprofile(previous)
            self.assertEqual(calls, ["materialized", scope])
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)
        with self.assertRaises(TransactionScopeError):
            storage.require_coherent_read()

    def test_supplied_source_custom_participant_reader_keeps_independent_namespace(self):
        self.arrange_profile()
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        independent = type(reader).read
        calls = []

        def read(adapter, **values):
            calls.append(values)
            return independent(adapter, **values)

        original = self.catalog_authority._prepare_catalog_participants
        custom_calls = []

        def custom(
            selection,
            generation,
            *,
            _runtime_observation=None,
            _source_inputs=None,
            _namespace_observation=None,
        ):
            custom_calls.append(selection)
            return original(
                selection,
                generation,
                _runtime_observation=_runtime_observation,
                _source_inputs=_source_inputs,
                _namespace_observation=_namespace_observation,
            )

        for target, replacement in (
            (self.catalog_authority, custom),
            (type(self.catalog_authority), staticmethod(custom)),
        ):
            with (
                self.subTest(target=type(target).__name__),
                self.supplied_writer() as args,
                patch.object(target, "_prepare_catalog_participants", replacement),
                patch.object(type(reader), "read", read),
            ):
                observed = self.supplied_source(*args)
        self.assertEqual(custom_calls, [observed.selection, observed.selection])
        self.assertEqual(len(calls), 2)

    def test_supplied_source_readonly_owner_reads_fresh_namespace_in_owned_snapshot(self):
        self.arrange_profile()
        (tool,) = self.profile.remote_tools
        generation = tool._route._runtime_snapshot
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        with (
            self.provider.phase_session(
                readonly=True,
                expected_history=generation._publication_metadata.history,
            ) as owner,
            owner.admitted_read() as (storage, _),
            _borrow_published_runtime_sources(
                home=self.home,
                plugin_source_roots=(self.root,),
                mounted_runtime=self.mounted,
                runtime=generation,
                storage_session=storage,
            ) as inputs,
            patch.object(type(reader), "read", side_effect=AssertionError("Independent namespace")),
        ):
            calls = []
            code = storage.preparation_changes.read.__func__.__code__

            def observe(frame, event, result):
                if event == "call" and frame.f_code is code:
                    calls.append(
                        (
                            frame.f_locals["cursor"],
                            frame.f_locals["runtime_only"],
                            frame.f_locals["scope"],
                        )
                    )

            previous = sys.getprofile()
            try:
                sys.setprofile(observe)
                observed = self.supplied_source(tool, storage, None, inputs)
            finally:
                sys.setprofile(previous)
            self.assertEqual(calls, [(generation._publication_metadata.cursor, True, None)])
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)
        with self.assertRaises(TransactionScopeError):
            storage.require_coherent_read()

    def test_supplied_source_self_restoring_materializer_keeps_independent_namespace(self):
        self.arrange_profile()
        options = self.catalog_authority._options
        original = options._capture
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)

        def custom(*args, **kwargs):
            options._capture = original
            return original(*args, **kwargs)

        with (
            self.supplied_writer() as args,
            patch.object(options, "_capture", custom),
            patch.object(
                type(reader), "read", autospec=True, side_effect=type(reader).read
            ) as read,
        ):
            observed = self.supplied_source(*args)
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)
        self.assertEqual(read.call_count, 1)

    def test_supplied_static_source_keeps_recipient_authority_in_the_writer(self):
        self.arrange_profile(static=True)
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        with (
            self.supplied_writer() as args,
            patch.object(type(reader), "read", side_effect=AssertionError("Independent namespace")),
        ):
            observed = self.supplied_source(*args)
        self.assertIsNotNone(observed.recipient)
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)

    def test_supplied_source_refuses_a_namespace_change_after_borrow(self):
        self.arrange_profile()
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable), self.supplied_writer() as args:
            _, storage, scope, _ = args
            PluginLifecycleService(
                lifecycle=storage.lifecycle,
                events=storage.events,
                transactions=SimpleNamespace(transaction=lambda: nullcontext(scope)),
            ).disable_plugin(plugin_id=CATALOG_CALLER, actor_id=None)
            self.supplied_source(*args)
        # The refused owner rolled back; it did not publish a provisional frontier.
        self.assertEqual(self.saved_source().selection.connection_id, self.connection.connection_id)

    def test_supplied_source_rejects_foreign_scope_and_closed_scope(self):
        self.arrange_profile()
        with self.supplied_writer() as args:
            tool, storage, _, inputs = args
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                self.supplied_source(tool, storage, object(), inputs)
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.supplied_source(*args)

    def test_supplied_source_does_not_acknowledge_failed_writer_cleanup(self):
        self.arrange_profile()
        acquire = self.provider.phase_session
        provisional, acknowledged = [], []

        @contextmanager
        def phase(provider, **values):
            self.assertIs(provider, self.provider)
            with acquire(**values) as owner:
                write = owner.admitted_transaction

                @contextmanager
                def lost_cleanup(observation):
                    self.assertIs(observation, owner)
                    with write() as opened:
                        yield opened
                    raise TransactionCommittedCleanupError("Fixture lost writer cleanup")

                with patch.object(type(owner), "admitted_transaction", lost_cleanup):
                    yield owner

        with (
            patch.object(type(self.provider), "phase_session", phase),
            self.assertRaises(TransactionCommittedCleanupError),
        ):
            with self.supplied_writer() as args:
                provisional.append(self.supplied_source(*args))
            acknowledged.extend(provisional)
        self.assertEqual(len(provisional), 1)
        self.assertEqual(acknowledged, [])

    def test_saved_source_owns_one_snapshot_without_independent_runtime_reads(self):
        self.arrange_profile()
        acquire = self.provider.phase_session
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        acquisitions, sessions = [], []

        @contextmanager
        def phase(provider, **values):
            self.assertIs(provider, self.provider)
            acquisitions.append(values)
            with acquire(**values) as owner:
                sessions.append(owner._session)
                yield owner

        with (
            patch.object(type(self.provider), "phase_session", phase),
            patch.object(
                type(self.provider), "session", side_effect=AssertionError("Unowned source read")
            ),
            patch.object(
                type(reader), "read", side_effect=AssertionError("Independent runtime read")
            ),
        ):
            observed = self.saved_source()
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)
        self.assertEqual(len(acquisitions), 1)
        self.assertTrue(acquisitions[0]["readonly"])
        with self.assertRaises(TransactionScopeError):
            sessions[0].require_coherent_read()

    def test_saved_source_reads_a_normal_disconnect_before_reuse(self):
        self.arrange_profile()
        self.saved_source()
        disable_connection(
            home=self.home,
            storage_provider=self.provider,
            connection_id=self.connection.connection_id,
            command_origin="local.cli",
        )
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.saved_source()

    def test_saved_source_observes_runtime_revocation_in_its_snapshot(self):
        self.arrange_profile()
        self.saved_source()
        disable_plugin(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=(self.root,),
            plugin_id=CATALOG_CALLER,
            command_origin="local.cli",
        )
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.saved_source()

    def test_saved_source_cannot_escape_failed_snapshot_cleanup(self):
        self.arrange_profile()
        acquire = self.provider.phase_session
        observed = []

        @contextmanager
        def phase(provider, **values):
            self.assertIs(provider, self.provider)
            with acquire(**values) as owner:
                read = owner.admitted_read

                @contextmanager
                def lost_cleanup(observation):
                    self.assertIs(observation, owner)
                    with read() as opened:
                        yield opened
                    observed.append(opened[0])
                    raise TransactionRollbackOutcomeUnknownError("Fixture lost read completion")

                with patch.object(type(owner), "admitted_read", lost_cleanup):
                    yield owner

        with (
            patch.object(type(self.provider), "phase_session", phase),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.saved_source()
        self.assertEqual(len(observed), 1)
        with self.assertRaises(TransactionScopeError):
            observed[0].require_coherent_read()


class SQLiteSavedSourceTests(PublicSavedFactsContract, SavedSourceContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen

    def test_saved_source_optional_protocol_method_keeps_ordinary_provider_eligibility(self):
        from branespace.kernel.ports.tools.catalog_operations import CatalogOperationStore

        self.arrange_profile()
        with self.provider.session(readonly=True) as storage:
            catalog, transactions = type(storage.catalog_operations), type(storage.transactions)
        with (
            patch.object(
                catalog,
                "public_saved_binding_facts",
                CatalogOperationStore.public_saved_binding_facts,
            ),
            patch.object(
                transactions,
                "phase_checkpoint",
                side_effect=AssertionError("Optional facts unavailable"),
            ),
        ):
            observed = self.saved_source()
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)

    def test_saved_public_writer_refuses_rolled_back_materializer_mutation(self):
        self.arrange_profile()
        (prepared,) = self.profile.remote_tools
        generation = prepared._route._runtime_snapshot
        materialize = self.catalog_authority._options._materialize_inputs.__func__.__code__
        mutations = []

        with (
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
            self.provider.phase_session(
                expected_history=generation._publication_metadata.history,
            ) as owner,
            owner.admitted_transaction() as (storage, scope, _),
        ):

            def observe(frame, event, value):
                if event == "call" and frame.f_code is materialize and not mutations:
                    db = storage._connection
                    db.execute("SAVEPOINT source_materializer")
                    changed = db.execute(
                        "UPDATE connections SET display_name=display_name||'.changed' WHERE connection_id=?",
                        (self.connection.connection_id,),
                    ).rowcount
                    db.execute("ROLLBACK TO source_materializer")
                    db.execute("RELEASE source_materializer")
                    mutations.append(changed)

            previous = sys.getprofile()
            try:
                sys.setprofile(observe)
                prepared._binding_observation(
                    maintenance=True,
                    admitted_run=True,
                    _storage_session=storage,
                    _transaction_scope=scope,
                )
            finally:
                sys.setprofile(previous)
        self.assertEqual(mutations, [1])
        self.assertEqual(self.saved_source().selection.connection_id, self.connection.connection_id)

    def test_saved_source_native_descriptor_and_decoder_substitutions_remain_observable(self):
        from branespace.data_layer.sqlite.governance.connections import store as connections

        self.arrange_profile()
        with self.provider.session(readonly=True) as storage:
            selection_type = type(storage.remote_client_selections)
        calls = []

        def descriptor(receiver):
            calls.append("descriptor")

            def refuse(*args):
                raise ValueError("Fixture substituted reader")

            return refuse

        with (
            patch.object(selection_type, "get", property(descriptor)),
            self.assertRaises(
                RemoteCatalogDiscoveryUnavailable,
            ),
        ):
            self.saved_source()
        self.assertEqual(calls, ["descriptor"])

        def decode(row):
            calls.append("decoder")
            raise ValueError("Fixture substituted decoder")

        with (
            patch.object(connections, "record_from_row", decode),
            self.assertRaises(
                RemoteCatalogDiscoveryUnavailable,
            ),
        ):
            self.saved_source()
        self.assertEqual(calls, ["descriptor", "decoder"])

    def test_saved_source_replaced_native_scalar_readers_are_observable(self):
        self.arrange_profile()
        with self.provider.session(readonly=True) as storage:
            readers = (
                (type(storage.catalog_operations), "historical_observation_at"),
                (type(storage.remote_client_selections), "get"),
                (type(storage.connections), "get_active_with_event_revision"),
            )
        for owner, name in readers:
            calls = []

            def refuse(receiver, *args, calls=calls, **kwargs):
                calls.append(type(receiver))
                raise ValueError("Fixture scalar refusal")

            with (
                self.subTest(reader=name),
                patch.object(owner, name, refuse),
                self.assertRaises(RemoteCatalogDiscoveryUnavailable),
            ):
                self.saved_source()
            self.assertEqual(calls, [owner])

    def test_saved_source_self_restoring_native_reader_is_observable(self):
        self.arrange_profile()
        with self.provider.session(readonly=True) as storage:
            owner = type(storage.remote_client_selections)
        original, calls = owner.get, []

        def refuse(receiver, identity):
            owner.get = original
            calls.append(type(receiver))
            return None

        with (
            patch.object(owner, "get", refuse),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.saved_source()
        self.assertEqual(calls, [owner])
        self.assertIs(owner.get, original)

    def test_saved_source_dynamic_native_lookup_is_observable(self):
        self.arrange_profile()
        with self.provider.session(readonly=True) as storage:
            owner = type(storage.remote_client_selections)
        original, calls = owner.__getattribute__, []

        def lookup(receiver, name):
            if name == "get":
                owner.__getattribute__ = original

                def refuse(identity):
                    calls.append(type(receiver))
                    return None

                return refuse
            return original(receiver, name)

        with (
            patch.object(owner, "__getattribute__", lookup),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.saved_source()
        self.assertEqual(calls, [owner])

    def test_saved_source_foreign_bound_original_reader_keeps_its_owner(self):
        self.arrange_profile()
        with self.provider.session(readonly=True) as storage:
            foreign = storage.remote_client_selections
            reader = foreign.get
        self.assertIs(reader.__func__, type(foreign).get)
        self.assertIs(reader.__self__, foreign)
        calls, previous = [], sys.getprofile()

        def observe(frame, event, argument):
            if event == "call" and frame.f_code is reader.__func__.__code__:
                calls.append(frame.f_locals["self"] is foreign)

        try:
            sys.setprofile(observe)
            with (
                patch.object(type(foreign), "get", reader),
                self.assertRaises(RemoteCatalogDiscoveryUnavailable),
            ):
                self.saved_source()
        finally:
            sys.setprofile(previous)
        self.assertEqual(calls, [True])

    def test_saved_source_refuses_projection_drift_at_unchanged_canonical_head(self):
        self.arrange_profile()
        expected = self.saved_source()
        identity = expected.journal.record.payload["operation_id"]
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            head = storage.events.head_sequence()
        with self.provider.session() as storage, storage.transaction():
            storage._connection.execute(
                "DELETE FROM relation_adjacency WHERE relation_id = ?", (identity,)
            )
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.head_sequence(), head)
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.saved_source()
        with self.provider.session() as storage, storage.transaction() as scope:
            self.assertEqual(
                storage.catalog_operations.rebuild(scope=scope, operation_id=identity),
                expected.journal,
            )
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.head_sequence(), head)
        restored = self.saved_source()
        self.assertEqual(restored.journal, expected.journal)
        self.assertEqual(restored.selection, expected.selection)
        self.assertEqual(restored.readiness_revision, expected.readiness_revision)
        self.assertEqual(restored.expires_at_epoch_ms, expected.expires_at_epoch_ms)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSavedSourceTests(PublicSavedFactsContract, SavedSourceContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


class ScalarSavedFactsContract:
    def test_saved_source_without_optional_reader_keeps_scalar_dispatch(self):
        from branespace.data_layer.agent_custody.graph_sets.catalogs import (
            read_public_saved_binding_facts,
        )

        self.arrange_profile()
        with self.provider.session(readonly=True) as storage:
            catalog_type = type(storage.catalog_operations)
            connection = storage.connections.get_active_with_event_revision.__func__.__code__
            selection = storage.remote_client_selections.get.__func__.__code__
        acquisition = read_public_saved_binding_facts.__code__
        calls = []

        def observe(frame, event, result):
            if event == "call":
                if frame.f_code is acquisition:
                    calls.append("facts")
                elif frame.f_code is connection:
                    calls.append("connection")
                elif frame.f_code is selection:
                    calls.append("selection")

        previous = sys.getprofile()
        try:
            with patch.object(catalog_type, "public_saved_binding_facts", None):
                sys.setprofile(observe)
                observed = self.saved_source()
        finally:
            sys.setprofile(previous)
        self.assertEqual(set(calls), {"connection", "selection"})
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)


class _NativeSavedSourceFixture(native_fixture._NativeFactsFixture):
    setUp = native_fixture._NativeFactsFixture.setup_selected_fixture


class MySQLSavedSourceTests(
    _NativeSavedSourceFixture,
    PublicSavedFactsContract,
    ScalarSavedFactsContract,
    SavedSourceContract,
    launch_fixture.MySQLRestoreFixture,
):
    fixture_type = launch_fixture.MySQLRestoreFixture
    reopen = launch_fixture.MySQLLaunchTests.reopen


class OracleSavedSourceTests(
    _NativeSavedSourceFixture,
    PublicSavedFactsContract,
    SavedSourceContract,
    launch_fixture.OracleRestoreFixture,
):
    fixture_type = launch_fixture.OracleRestoreFixture


class SQLServerSavedSourceTests(
    _NativeSavedSourceFixture,
    PublicSavedFactsContract,
    ScalarSavedFactsContract,
    SavedSourceContract,
    launch_fixture.SQLServerRestoreFixture,
):
    fixture_type = launch_fixture.SQLServerRestoreFixture


class SQLitePublicContextFallbackTests(RemoteExecutionFixture, unittest.TestCase):
    """Real Context consumer controls without inheriting unrelated launch cases."""

    authority = SelectedRemoteLaunchContract.authority
    command = SelectedRemoteLaunchContract.command
    arrange_intake = SelectedRemoteLaunchContract.arrange_intake
    prepare_context = SelectedRemoteLaunchContract.prepare_context
    prepare_owner = SelectedRemoteLaunchContract.prepare_owner
    setup_launch = SelectedRemoteLaunchContract.setup_launch
    prepare = SelectedRemoteLaunchContract.prepare
    consume = SelectedRemoteLaunchContract.consume
    launch_remote = SelectedRemoteLaunchContract.launch_remote
    run_remote = SelectedRemoteLaunchContract.run_remote
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        self.setup_launch(test_profile.SQLiteProfileTests.setUp)

    def _context_fault(self, fault):
        from branespace.app.services.governance.connections.catalog.bindings import (
            _PublicContextSources,
        )
        from branespace.data_layer.agent_custody.currentness import read
        from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
            SQLiteCatalogOperationStore,
        )

        acquired, applied, ordinary, clocks = [], [], [], []
        original = read.retained_currentness_acquisition
        previous = sys.getprofile()

        def unsupported(*args, **kwargs):
            ordinary.append(True)
            return NotImplemented

        @contextmanager
        def cleanup(*args, **kwargs):
            before = len(acquired)
            with original(*args, **kwargs) as values:
                yield values
            if fault == "cleanup" and len(acquired) > before:
                raise TransactionRollbackOutcomeUnknownError(
                    "Fixture cleanup acknowledgement lost."
                )

        def observe(frame, event, result):
            if (
                event == "return"
                and frame.f_code is read._read_public_catalogs.__code__
                and frame.f_locals["selectors"]
            ):
                session = frame.f_locals["session"]
                self.assertIs(session.transactions._storage_phase.session, session)
                self.assertIsNone(session.transactions._storage_phase.scope)
                acquired.append(result is NotImplemented)
                if fault == "reader":
                    raise TransactionScopeError("Fixture native observation failure.")
                if fault == "cold":
                    options, clock = (
                        self.catalog_authority._options,
                        self.catalog_authority._options._clock,
                    )

                    def custom_clock():
                        clocks.append(True)
                        return clock()

                    options._clock = custom_clock
                    self.addCleanup(setattr, options, "_clock", clock)
            elif (
                event == "return"
                and frame.f_code is read.acquire_function_tool_currentness.__code__
                and result is not None
                and getattr(result.request, "public_catalogs", ())
                and fault == "missing"
            ):
                object.__setattr__(result, "public_catalogs", ())
            elif event == "return" and frame.f_code is _PublicContextSources.apply.__code__:
                applied.append(result is True)
            elif event == "call" and frame.f_code is _PublicContextSources.apply.__code__:
                storage = frame.f_locals["self"].selected.storage
                self.assertIsNone(storage._phase)
                self.assertFalse(storage._observing)

        try:
            with (
                patch.object(read, "retained_currentness_acquisition", cleanup),
                patch.object(SQLiteCatalogOperationStore, "public_saved_binding_facts", unsupported)
                if fault == "unsupported"
                else nullcontext(),
            ):
                sys.setprofile(observe)
                result, seen = self.launch_remote(static=fault == "static")
        finally:
            sys.setprofile(previous)
        self.metadata_probe = {
            "fault": fault,
            "acquired": acquired,
            "applied": applied,
            "ordinary_calls": len(ordinary),
            "state": result.state,
        }
        self.assertEqual(len(seen), 1)
        # Logical discovery reuses its earlier facts; preparation, compaction
        # and release still acquire fresh public-source authority separately.
        self.assertEqual(
            applied, [True] * 3 if fault is None else [False] if fault == "cold" else []
        )
        if fault is None or fault == "static":
            self.assertEqual(acquired, [False] * 3 if fault is None else [])
            self.assertEqual(result.state, "succeeded", result.reason_code)
            self.assertEqual(len(self.source.requests()), 2)
        elif fault in ("unsupported", "cold"):
            self.assertEqual(acquired, [True] * 3 if fault == "unsupported" else [False])
            self.assertGreaterEqual(len(ordinary) if fault == "unsupported" else len(clocks), 1)
            self.assertEqual(result.state, "succeeded", result.reason_code)
            self.assertEqual(len(self.source.requests()), 2)
        else:
            self.assertEqual(acquired, [False])
            self.assertNotEqual(result.state, "succeeded")
            self.assertIsNone(result.response)
            self.assertEqual(len(self.source.requests()), 1)

    def test_public_context_uses_fresh_catalog_facts_after_native_cleanup(self):
        self._context_fault(None)

    def test_static_bearer_keeps_ordinary_source_observations(self):
        self._context_fault("static")

    def test_optional_native_decline_cleans_up_then_dispatches_ordinary_source(self):
        self._context_fault("unsupported")

    def test_native_observation_failure_never_becomes_optional_fallback(self):
        self._context_fault("reader")

    def test_unknown_cleanup_withholds_all_composed_facts_and_next_disclosure(self):
        self._context_fault("cleanup")

    def test_lost_pure_eligibility_runs_ordinary_source_instead_of_disclosing_stale_facts(self):
        self._context_fault("cold")

    def test_missing_requested_catalog_facts_cannot_release_partial_currentness(self):
        self._context_fault("missing")

    def _self_restoring_acquisition(self, target):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.governance.connections.execution.tools import (
            RemoteFunctionToolExecutor,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        invoke, revoked, releases = RemoteFunctionToolExecutor.invoke, [], []
        code, previous = (
            SelectedFunctionToolCurrentness.observe_model_currentness.__code__,
            sys.getprofile(),
        )

        def install(executor, **values):
            result = invoke(executor, **values)
            from branespace.app.services.agents.runs.function_tools.execution.persistence import (
                RunStorage,
            )

            cls, name = {
                "provider": (type(self.provider), "function_tool_currentness_facts"),
                "phase": (type(self.provider), "phase_session"),
                "storage": (RunStorage, "currentness_facts"),
                "selected": (SelectedFunctionToolCurrentness, "_acquire_configuration_facts"),
            }[target]
            original = getattr(cls, name)

            def revoke():
                frame = sys._getframe().f_back
                while frame is not None and frame.f_code is not code:
                    frame = frame.f_back
                if (
                    frame is not None
                    and frame.f_locals.get("context_request") is not None
                    and not frame.f_locals.get("provider_entry")
                    and not revoked
                ):
                    setattr(cls, name, original)
                    authority = self.profile.remote_tools[0].authority_scope
                    with self.reopen().session() as writer:
                        ScopedPermissionGrantService(
                            grants=writer.scoped_permissions,
                            events=writer.events,
                            transactions=writer,
                        ).revoke(
                            caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                            capability_name="mcp.tool.invoke",
                            risk_class=RiskClass.CRITICAL,
                            authority_scope_schema_id=authority.schema_id,
                            authority_scope_digest=authority.digest,
                            actor_id="fixture.operator",
                        )
                    revoked.append(True)

            def read(receiver, *args, **kwargs):
                facts = original(receiver, *args, **kwargs)
                revoke()
                return facts

            @contextmanager
            def phase(receiver, *args, **kwargs):
                with original(receiver, *args, **kwargs) as value:
                    yield value
                revoke()

            setattr(cls, name, phase if target == "phase" else read)
            self.addCleanup(setattr, cls, name, original)
            return result

        def observe(frame, event, result):
            if (
                event == "return"
                and frame.f_code is code
                and revoked
                and frame.f_locals.get("context_request") is not None
                and not frame.f_locals.get("provider_entry")
            ):
                releases.append(result is not None)

        try:
            sys.setprofile(observe)
            with patch.object(RemoteFunctionToolExecutor, "invoke", install):
                result, seen = self.launch_remote()
        finally:
            sys.setprofile(previous)
        self.metadata_probe = {
            "revoked": revoked,
            "context_fact_release": releases,
            "state": result.state,
            "reason": result.reason_code,
        }
        self.assertEqual(revoked, [True])
        self.assertEqual(releases, [False])
        self.assertNotEqual(result.state, "succeeded")
        self.assertIsNone(result.response)
        self.assertEqual((len(seen), len(self.source.requests())), (1, 1))

    def test_self_restoring_provider_wrapper_cannot_authorize_after_its_revocation(self):
        self._self_restoring_acquisition("provider")

    def test_self_restoring_run_storage_reader_keeps_both_authority_observations(self):
        self._self_restoring_acquisition("storage")

    def test_self_restoring_provider_phase_keeps_both_authority_observations(self):
        self._self_restoring_acquisition("phase")

    def test_self_restoring_selected_acquisition_keeps_both_authority_observations(self):
        self._self_restoring_acquisition("selected")

    def _supplied_reader_refusal(self, target):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.governance.connections.execution.tools import (
            RemoteFunctionToolExecutor,
        )

        invoke, entered, restored = RemoteFunctionToolExecutor.invoke, [], []
        code = SelectedFunctionToolCurrentness.observe_model_currentness.__code__
        previous = sys.getprofile()

        def in_context(frame):
            while frame is not None and frame.f_code is not code:
                frame = frame.f_back
            return (
                frame is not None
                and frame.f_locals.get("context_request") is not None
                and not frame.f_locals.get("provider_entry")
            )

        def install(executor, **values):
            result = invoke(executor, **values)
            if target == "foreign":
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    foreign = reader.remote_client_selections
                    bound = foreign.get
                cls, name = type(foreign), "get"
                original = getattr(cls, name)

                def observe(frame, event, value):
                    if event == "call" and frame.f_code is code and in_context(frame):
                        setattr(cls, name, bound)
                    elif (
                        event == "call"
                        and frame.f_code is bound.__func__.__code__
                        and frame.f_locals.get("self") is foreign
                    ):
                        entered.append(True)

                sys.setprofile(observe)
                replacement = original
            else:
                cls, name = type(self.provider), "phase_session"
                original = getattr(cls, name)

                @contextmanager
                def replacement(receiver, *args, **kwargs):
                    if kwargs.get("readonly") is True and in_context(sys._getframe().f_back):
                        entered.append(True)
                        if target == "restoring":
                            setattr(cls, name, original)
                            restored.append(True)
                        raise TransactionScopeError("Fixture supplied read refusal.")
                    with original(receiver, *args, **kwargs) as phase:
                        yield phase

            setattr(cls, name, replacement)
            self.addCleanup(setattr, cls, name, original)
            return result

        try:
            with patch.object(RemoteFunctionToolExecutor, "invoke", install):
                result, seen = self.launch_remote()
        finally:
            sys.setprofile(previous)
        self.assertTrue(entered)
        self.assertEqual(restored, [True] if target == "restoring" else [])
        self.assertNotEqual(result.state, "succeeded")
        self.assertIsNone(result.response)
        self.assertEqual((len(seen), len(self.source.requests())), (1, 1))

    def test_foreign_catalog_reader_keeps_its_ordinary_retired_receiver_refusal(self):
        self._supplied_reader_refusal("foreign")

    def test_supplied_readonly_phase_refusal_cannot_be_bypassed_by_context_composition(self):
        self._supplied_reader_refusal("phase")

    def test_self_restoring_readonly_phase_refusal_cannot_opt_into_composition(self):
        self._supplied_reader_refusal("restoring")
