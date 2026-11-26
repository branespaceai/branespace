"""The real installed Memory owner consumes fresh facts without a borrowed session."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.memory.operation_authority.authority_commands import (
    revoke_memory_observe_authority,
)
from branespace.app.services.memory.operation_coordination.plans import participant_read
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
)
from branespace.app.services.memory.operation_coordination.plans.participant_read import (
    _prepare_memory_participant_read,
)
from branespace.app.services.models.embedding.binding_evidence import ModelEmbeddingBindingError
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.memory.provider_database.test_selected_actual_plugin import (
    InstalledMemoryContract,
)
from tests.integration.relevance.storage.fixture import SQLiteVectorFixture
from tests.support.memory.providers.installed import PLUGIN_ID, source


class ClosedParticipantReadTests(SQLiteVectorFixture, TestCase):
    initialize_plugin = InstalledMemoryContract.initialize_plugin
    materialize = InstalledMemoryContract.materialize
    grant = InstalledMemoryContract.grant
    invoke = InstalledMemoryContract.invoke

    def prepare_owner(self, kind="observe"):
        prepared = self.materialize(kind)
        self.grant(prepared, kind)
        owner = _prepare_memory_participant_read(
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            runtime_snapshot=self.mounted.loading_result,
            participant=prepared.participant,
            mounted_runtime=self.mounted,
        )
        return prepared, owner

    def inspect(self, prepared, owner):
        return owner.inspect(
            prepared.participant,
            home=self.home,
            roots=self.mounted.runtime_inspection.source_roots,
            runtime=self.mounted.loading_result,
        )

    def prepare_facet(self, prepared, owner):
        from branespace.app.services.memory.operation_databases.database_facets import (
            _prepare_memory_operation_database_facet,
        )

        return _prepare_memory_operation_database_facet(
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            participant=prepared.participant,
            participant_type=type(prepared.participant),
            input_owner=owner,
        )

    def test_facet_inspection_consumes_exact_activation_once_then_closes_observation(self):
        from branespace.app.services.memory.operation_coordination.plans import participant_facts
        from branespace.app.services.memory.operation_databases.database_facets import (
            _revalidate_database_facet_participant,
        )

        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        self.assertIsNone(self.inspect(prepared, owner))
        observed = []
        consume = participant_facts._MemoryParticipantObservation.database_configuration

        def capture(observation, **kwargs):
            observed.append(observation)
            return consume(observation, **kwargs)

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with (
            patch.object(owner, "acquire", side_effect=AssertionError("Unexpected generic read")),
            patch.object(
                participant_facts._MemoryParticipantObservation, "database_configuration", capture
            ),
            meter.enabled(),
            meter.measure("facet"),
        ):
            facet = self.prepare_facet(prepared, owner)
            self.assertEqual(_revalidate_database_facet_participant(facet), prepared.participant)
        self.assertEqual(meter.report()["windows"]["facet"]["product"]["execute"], 2)
        self.assertEqual(len(observed), 2)
        for observation in observed:
            self.assertIsNone(observation._facts)
            with self.assertRaises(MemoryOperationPlanError):
                observation._require_open()

    def test_facet_initial_frontier_uses_original_read_without_adopting_partial_facts(self):
        from branespace.app.services.memory.operation_coordination.plans import participant_facts

        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        select = participant_facts._participant_request
        calls = 0

        def absent(owner, publications):
            nonlocal calls
            calls += 1
            request, authority = select(owner, publications)
            return None if calls == 1 else (request, authority)

        with (
            patch.object(participant_facts, "_participant_request", absent),
            patch.object(owner, "acquire", wraps=owner.acquire) as ordinary,
        ):
            self.prepare_facet(prepared, owner)
        self.assertEqual(ordinary.call_count, 1)
        self.assertEqual(calls, 2)

    def test_facet_malformed_activation_and_frontier_replacement_do_not_fallback(self):
        from branespace.app.services.memory.operation_databases.database_facets import (
            _MemoryOperationDatabaseFacetUnavailable,
        )

        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        provider_type = type(owner._storage.storage_provider)
        acquire = provider_type.memory_participant_facts
        before = owner.publication._state.cursor

        def malformed(provider, request):
            return replace(acquire(provider, request), activation_facts=())

        with (
            patch.object(provider_type, "memory_participant_facts", malformed),
            patch.object(owner, "acquire", side_effect=AssertionError("Malformed fallback")),
            self.assertRaises(_MemoryOperationDatabaseFacetUnavailable),
        ):
            self.prepare_facet(prepared, owner)
        self.assertEqual(owner.publication._state.cursor, before)
        self.assertFalse(owner._active)

    def test_recall_facet_uses_selected_activation_without_a_settings_dependency(self):
        from branespace.app.services.memory.operation_coordination.plans import participant_facts

        self.initialize_plugin()
        observed = self.materialize("observe")
        self.grant(observed, "observe")
        result, _ = self.invoke(observed, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        prepared, owner = self.prepare_owner("recall")
        self.assertIsNone(
            owner.participant.selection.dependency.desired_embedding_settings_revision
        )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with (
            patch.object(owner, "acquire", side_effect=AssertionError("Generic Recall read")),
            patch.object(
                participant_facts,
                "_resolve_activated_plugin_settings_schema_from_facts",
                side_effect=AssertionError("Recall acquired a settings requirement"),
            ),
            meter.enabled(),
            meter.measure("facet"),
        ):
            self.prepare_facet(prepared, owner)
            provider_type = type(owner._storage.storage_provider)
            acquire = provider_type.memory_participant_facts

            def absent_settings(provider, request):
                facts = acquire(provider, request)
                return replace(
                    facts,
                    authority=replace(
                        facts.authority,
                        settings=((request.authority.settings_plugin_ids[0], None),),
                    ),
                )

            with patch.object(provider_type, "memory_participant_facts", absent_settings):
                self.prepare_facet(prepared, owner)
        self.assertEqual(meter.report()["windows"]["facet"]["product"]["execute"], 2)

    def test_facet_changed_frontier_uses_full_fallback_then_current_activation(self):
        self.initialize_plugin()
        observed = self.materialize("observe")
        self.grant(observed, "observe")
        result, _ = self.invoke(observed, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        prepared, owner = self.prepare_owner("recall")
        disable_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_id=source.MODEL_PROVIDER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with patch.object(owner, "acquire", wraps=owner.acquire) as ordinary:
            self.prepare_facet(prepared, owner)
            self.assertEqual(ordinary.call_count, 1)
            self.prepare_facet(prepared, owner)
            self.assertEqual(ordinary.call_count, 1)

    def test_facet_rejects_exact_activation_contradiction_and_failed_native_cleanup(self):
        from branespace.app.services.memory.operation_databases.database_facets import (
            _MemoryOperationDatabaseFacetUnavailable,
        )

        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        provider_type = type(owner._storage.storage_provider)
        acquire = provider_type.memory_participant_facts
        before = owner.publication._state.cursor

        def contradictory(provider, request):
            facts = acquire(provider, request)
            item = facts.activation_facts[0]
            return replace(
                facts,
                activation_facts=(
                    replace(
                        item, lifecycle=replace(item.lifecycle, plugin_id="unrequested.plugin")
                    ),
                ),
            )

        with (
            patch.object(provider_type, "memory_participant_facts", contradictory),
            patch.object(owner, "acquire", side_effect=AssertionError("Contradiction fallback")),
            self.assertRaises(_MemoryOperationDatabaseFacetUnavailable),
        ):
            self.prepare_facet(prepared, owner)
        self.assertEqual(owner.publication._state.cursor, before)
        original_phase = provider_type._resource_read_phase

        @contextmanager
        def unconfirmed(provider, **kwargs):
            with original_phase(provider, **kwargs) as native:
                session = native._session
                yield native
            self.assertIs(session._fact_cleanup_receipt.confirmed, True)
            session._fact_cleanup_receipt.confirmed = False

        with (
            patch.object(provider_type, "_resource_read_phase", unconfirmed),
            self.assertRaises(_MemoryOperationDatabaseFacetUnavailable),
        ):
            self.prepare_facet(prepared, owner)
        self.assertEqual(owner.publication._state.cursor, before)
        self.assertFalse(owner._active)

    def test_observe_prehandler_keeps_postcallback_authority_without_duplicate_grant_read(self):
        from branespace.app.services.memory.operation_invocations import observe_outcomes

        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        kwargs = dict(
            app_home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            participant=prepared.participant,
            operation_participant=prepared.participant,
            input_owner=owner,
        )

        def revoke():
            revoke_memory_observe_authority(
                storage_provider=self.provider,
                home=self.home,
                caller_plugin_id=source.CALLER_PLUGIN_ID,
                selection=prepared.participant.selection,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            )

        with patch.object(
            observe_outcomes,
            "_inspect_current_memory_observe_authority",
            side_effect=AssertionError("Duplicate grant read"),
        ):
            self.assertIsNone(
                observe_outcomes._pre_handler_gate(**kwargs, revalidate_outer_flow=lambda: None)
            )
            self.assertEqual(
                observe_outcomes._pre_handler_gate(**kwargs, revalidate_outer_flow=revoke),
                "authority_denied",
            )

    def test_closed_inspection_reads_once_and_rechecks_revocation_and_regrant(self):
        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        for expected in (None, "authority_denied", None):
            with (
                patch.object(
                    participant_read,
                    "permission_read_session",
                    side_effect=AssertionError("Closed inspection opened generic storage"),
                ),
                meter.enabled(),
                meter.measure("inspect"),
            ):
                self.assertEqual(self.inspect(prepared, owner), expected)
            if expected is None:
                revoke_memory_observe_authority(
                    storage_provider=self.provider,
                    home=self.home,
                    caller_plugin_id=source.CALLER_PLUGIN_ID,
                    selection=prepared.participant.selection,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=self.mounted.runtime_inspection.source_roots,
                )
            else:
                self.grant(prepared, "observe")
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(meter.report()["windows"]["inspect"]["product"]["execute"], 3)

    def test_unrelated_runtime_change_uses_original_read_then_returns_to_closed_shape(self):
        self.initialize_plugin()
        observed = self.materialize("observe")
        self.grant(observed, "observe")
        result, _ = self.invoke(observed, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        prepared, owner = self.prepare_owner("recall")
        disable_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_id=source.MODEL_PROVIDER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with patch.object(
            participant_read,
            "permission_read_session",
            wraps=participant_read.permission_read_session,
        ) as ordinary:
            self.assertIsNone(self.inspect(prepared, owner))
            self.assertEqual(ordinary.call_count, 1)
            self.assertIsNone(self.inspect(prepared, owner))
            self.assertEqual(ordinary.call_count, 1)

    def test_settings_republication_keeps_original_sticky_metadata_denial(self):
        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        self.assertIsNone(self.inspect(prepared, owner))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            snapshot = session.settings.get(plugin_id=PLUGIN_ID)
        replace_plugin_settings(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            plugin_id=PLUGIN_ID,
            settings=snapshot.settings,
            expected_revision=snapshot.revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        for _ in range(2):
            with self.assertRaises((MemoryOperationPlanError, ModelEmbeddingBindingError)):
                self.inspect(prepared, owner)

    def test_frontier_change_during_acquisition_never_becomes_new_authority(self):
        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        provider_type = type(owner._storage.storage_provider)
        acquire = provider_type.memory_participant_facts

        def changed(provider, request):
            facts = acquire(provider, request)
            owner.publication._state.cursor = replace(
                owner.publication._state.cursor,
                event_id=str(uuid4()),
            )
            return facts

        with (
            patch.object(provider_type, "memory_participant_facts", changed),
            self.assertRaises(ValueError),
        ):
            self.inspect(prepared, owner)

    def test_different_returned_heads_are_rejected_before_frontier_advancement(self):
        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        provider_type = type(owner._storage.storage_provider)
        acquire = provider_type.memory_participant_facts
        before = owner.publication._state.cursor

        def inconsistent(provider, request):
            facts = acquire(provider, request)
            changes = facts.authority.runtime_changes
            altered = replace(
                changes[-1],
                cursor=replace(
                    changes[-1].cursor,
                    sequence=changes[-1].cursor.sequence + 1,
                    event_id=str(uuid4()),
                ),
            )
            return replace(
                facts, authority=replace(facts.authority, runtime_changes=(*changes[:-1], altered))
            )

        with (
            patch.object(provider_type, "memory_participant_facts", inconsistent),
            self.assertRaises(MemoryOperationPlanError),
        ):
            self.inspect(prepared, owner)
        self.assertEqual(owner.publication._state.cursor, before)

    def test_runtime_owner_retirement_after_native_cleanup_withholds_the_result(self):
        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        provider_type = type(owner._storage.storage_provider)
        acquire = provider_type.memory_participant_facts

        def closed(provider, request):
            facts = acquire(provider, request)
            owner.publication._state.close()
            return facts

        with (
            patch.object(provider_type, "memory_participant_facts", closed),
            self.assertRaises(ValueError),
        ):
            self.inspect(prepared, owner)

    def test_joined_acquisition_yields_the_original_guarded_session_and_rechecks_authority(self):
        self.initialize_plugin()
        prepared, owner = self.prepare_owner()
        sessions = []
        original_read = participant_read.permission_read_session

        @contextmanager
        def existing_read(*args, **kwargs):
            with original_read(*args, **kwargs) as session:
                sessions.append(session)
                yield session

        with (
            patch.object(participant_read, "permission_read_session", existing_read),
            patch.object(
                type(owner._storage.storage_provider),
                "memory_participant_facts",
                side_effect=AssertionError("Joined read opened a separate closed owner"),
            ),
        ):
            for expected in (None, "authority_denied"):
                with owner.acquire() as (session, state):
                    self.assertIs(session, sessions[-1])
                    self.assertEqual(state, expected)
                    self.assertEqual(session.history.current(), owner._storage.history)
                with self.assertRaises(TransactionScopeError):
                    session.history.current()
                if expected is None:
                    revoke_memory_observe_authority(
                        storage_provider=self.provider,
                        home=self.home,
                        caller_plugin_id=source.CALLER_PLUGIN_ID,
                        selection=prepared.participant.selection,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=self.mounted.runtime_inspection.source_roots,
                    )
        self.assertEqual(len(sessions), 2)

    def test_joined_acquisition_keeps_callback_transaction_replacement_guard(self):
        self.initialize_plugin()
        _, owner = self.prepare_owner()
        with (
            self.assertRaises((PermissionGrantReadError, TransactionScopeError)),
            owner.acquire() as (session, state),
        ):
            self.assertIsNone(state)
            session._connection.execute("ROLLBACK")
            session._connection.execute("BEGIN")

    def test_joined_changed_frontier_publishes_only_after_its_original_read_closes(self):
        self.initialize_plugin()
        observed = self.materialize("observe")
        self.grant(observed, "observe")
        result, _ = self.invoke(observed, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        _, owner = self.prepare_owner("recall")
        disable_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_id=source.MODEL_PROVIDER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        original_check = owner._require_participant
        full_sessions = []
        metadata = owner.embedding._route._metadata_observation
        before = (owner.publication._state.cursor, metadata.cursor)

        def check(session=None, **kwargs):
            if session is not None:
                full_sessions.append(session)
            return original_check(session, **kwargs)

        with patch.object(owner, "_require_participant", check):
            with owner.acquire() as (_, state):
                self.assertIsNone(state)
                self.assertEqual(full_sessions, [])
                self.assertEqual((owner.publication._state.cursor, metadata.cursor), before)
            self.assertGreater(owner.publication._state.cursor.sequence, before[0].sequence)
            self.assertGreater(metadata.cursor.sequence, before[1].sequence)
            with owner.acquire() as (_, state):
                self.assertIsNone(state)
                self.assertEqual(full_sessions, [])

    def test_joined_changed_frontier_does_not_publish_after_failed_cleanup(self):
        self.initialize_plugin()
        observed = self.materialize("observe")
        self.grant(observed, "observe")
        result, _ = self.invoke(observed, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        _, owner = self.prepare_owner("recall")
        metadata = owner.embedding._route._metadata_observation
        before = (owner.publication._state.cursor, metadata.cursor)
        disable_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_id=source.MODEL_PROVIDER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        read = participant_read.permission_read_session

        @contextmanager
        def failed_cleanup(*args, **kwargs):
            with read(*args, **kwargs) as session:
                yield session
            raise RuntimeError("Read cleanup acknowledgement lost")

        with (
            patch.object(participant_read, "permission_read_session", failed_cleanup),
            self.assertRaises(RuntimeError),
            owner.acquire() as (_, state),
        ):
            self.assertIsNone(state)
        self.assertEqual((owner.publication._state.cursor, metadata.cursor), before)
