"""Saved MCP metadata owns one selected snapshot, including runtime currentness."""

import os
import sys
import unittest
from contextlib import contextmanager, nullcontext
from unittest.mock import patch

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.authority_contracts.saved_context import (
    SavedContextReaderChecks,
)
from tests.integration.agents.function_tools.storage import test_currentness_facts as native_fixture
from tests.integration.agents.function_tools.storage import test_launch as launch_fixture

from .fixture import RemoteExecutionFixture
from .test_launch import SelectedRemoteLaunchContract


class PublicSavedFactsContract:
    pass


class SavedSourceContract(RemoteExecutionFixture):
    def saved_source(self):
        (tool,) = self.profile.remote_tools
        return tool._binding_observation(maintenance=True, admitted_run=True)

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


class SQLiteSavedSourceTests(PublicSavedFactsContract, SavedSourceContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen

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


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSavedSourceTests(PublicSavedFactsContract, SavedSourceContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


class ScalarSavedFactsContract:
    def test_saved_source_without_optional_reader_keeps_scalar_dispatch(self):
        from branespace.data_layer.common.agent_custody.graph_sets.catalogs import (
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


class SQLitePublicContextFallbackTests(
    SavedContextReaderChecks, RemoteExecutionFixture, unittest.TestCase
):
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
        from branespace.data_layer.common.agent_custody.currentness import read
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
