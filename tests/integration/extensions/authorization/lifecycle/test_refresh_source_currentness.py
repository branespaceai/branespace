"""Refresh borrows loaded declarations while keeping current parents and expiry fences."""

import time
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle import refresh as refresh_attempt
from branespace.app.services.governance.authorizations.lifecycle import refresh_receipts
from branespace.app.services.governance.authorizations.registration import observation
from branespace.app.services.governance.connections import update_connection
from branespace.data_layer.authorization_journal.phase import acquisition
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    maintenance_scope,
    refresh_grant_key,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
    DispatchRefresh,
    PublishRefreshCandidate,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as scenario
from tests.support.substrate.home import sqlite_storage_provider

from . import test_refresh as fixture


class OAuthRefreshSourceCurrentnessTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = fixture.OAuthRefreshTests.initial
    refresh = fixture.OAuthRefreshTests.refresh

    def test_current_facts_are_acquired_at_effect_boundaries_without_open_transactions(self):
        previous, vault = self.initial()
        authority_check = refresh_attempt._RefreshAttempt._check_current
        local_check = refresh_attempt._RefreshAttempt._require_custody_active
        transaction = SQLiteUnitOfWork.transaction
        snapshot = SQLiteConversationSession.read_snapshot
        active, observations, local_checks, effects = [], [], [], []

        def observe(attempt):
            observations.append(True)
            return authority_check(attempt)

        def local(attempt):
            self.assertFalse(active)
            count = len(observations)
            result = local_check(attempt)
            self.assertEqual(len(observations), count)
            local_checks.append(True)
            return result

        def owned(original):
            @contextmanager
            def enter(owner):
                with original(owner) as scope:
                    active.append(True)
                    try:
                        yield scope
                    finally:
                        active.pop()

            return enter

        def external(original):
            def call(*args, **kwargs):
                self.assertFalse(active, "A SQL transaction crossed an external boundary.")
                effects.append(True)
                return original(*args, **kwargs)

            return call

        with ExitStack() as stack:
            stack.enter_context(patch.object(SQLiteUnitOfWork, "transaction", owned(transaction)))
            stack.enter_context(
                patch.object(SQLiteConversationSession, "read_snapshot", owned(snapshot))
            )
            stack.enter_context(
                patch.object(refresh_attempt._RefreshAttempt, "_check_current", observe)
            )
            stack.enter_context(
                patch.object(refresh_attempt._RefreshAttempt, "_require_custody_active", local)
            )
            for name in ("has_secret", "read_secret", "store_secret"):
                stack.enter_context(patch.object(vault, name, external(getattr(vault, name))))
            for owner, name in (
                (refresh_attempt.OAuthPublicDnsResolver, "resolve"),
                (scenario.FakeTlsSocket, "sendall"),
            ):
                stack.enter_context(patch.object(owner, name, external(getattr(owner, name))))
            stack.enter_context(
                self.network(
                    (dict(access_token="phase.fixture", token_type="Bearer", expires_in=3600),)
                )
            )
            result = self.refresh(previous, vault)

        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(len(self.sockets), 1)
        self.assertTrue(effects)
        self.assertTrue(local_checks)
        # The previous full protocol paid for 23 complete authority acquisitions.
        # Vault and transport boundaries still acquire fresh facts; pure custody
        # operations must not add another complete database observation.
        self.assertEqual(len(observations), 11)

    def test_revocation_after_local_protocol_check_blocks_private_read_and_dispatch(self):
        previous, vault = self.initial()
        authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])
        original = refresh_attempt._RefreshAttempt._require_custody_active
        revoked = []

        def revoke(attempt):
            original(attempt)
            if not revoked:
                with sqlite_storage_provider(self.home).session() as session:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")
                revoked.append(True)

        with (
            patch.object(refresh_attempt._RefreshAttempt, "_require_custody_active", revoke),
            patch.object(
                vault, "read_secret", side_effect=AssertionError("revoked vault read")
            ) as read,
            patch("socket.getaddrinfo", side_effect=AssertionError("revoked DNS")) as dns,
        ):
            result = self.refresh(previous, vault)

        self.assertEqual(revoked, [True])
        read.assert_not_called()
        dns.assert_not_called()
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)

    def test_local_protocol_expiry_blocks_private_read_without_an_authority_query(self):
        previous, vault = self.initial()
        original = refresh_attempt._RefreshAttempt._require_custody_active
        monotonic, offset = time.monotonic, [0.0]

        def expire(attempt):
            original(attempt)
            offset[0] = 31.0

        with (
            patch.object(refresh_attempt._RefreshAttempt, "_require_custody_active", expire),
            patch.object(time, "monotonic", side_effect=lambda: monotonic() + offset[0]),
            patch.object(
                vault, "read_secret", side_effect=AssertionError("expired vault read")
            ) as read,
            patch("socket.getaddrinfo", side_effect=AssertionError("expired DNS")) as dns,
            patch.object(
                refresh_attempt._RefreshAttempt,
                "_check_current",
                side_effect=AssertionError("expired protocol loaded authority"),
            ) as observation,
        ):
            result = self.refresh(previous, vault)

        read.assert_not_called()
        dns.assert_not_called()
        observation.assert_not_called()
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)

    def test_revocation_during_provider_computation_is_checked_before_dispatch(self):
        previous, vault = self.initial()
        authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])
        parameters = refresh_attempt.OAuthTokenCustody.parameters

        def revoke_after_parameters(custody):
            material = parameters(custody)
            with sqlite_storage_provider(self.home).session() as session:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")
            return material

        with (
            patch.object(refresh_attempt.OAuthTokenCustody, "parameters", revoke_after_parameters),
            patch.object(vault, "read_secret", wraps=vault.read_secret) as read,
            patch.object(
                refresh_attempt.OAuthPublicDnsResolver,
                "resolve",
                side_effect=AssertionError("revoked dispatch attempted DNS"),
            ) as dns,
        ):
            result = self.refresh(previous, vault)

        read.assert_called_once()
        dns.assert_not_called()
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)

    def test_currentness_observations_do_not_claim_a_database_writer(self):
        previous, vault = self.initial()
        check = refresh_attempt._RefreshAttempt._check_current
        transaction = SQLiteUnitOfWork.transaction
        inspecting, observations = [], []

        def observe(attempt):
            inspecting.append(True)
            observations.append(True)
            try:
                return check(attempt)
            finally:
                inspecting.pop()

        def writer(manager):
            if inspecting:
                raise AssertionError("An OAuth observation claimed the shared Core writer.")
            return transaction(manager)

        with (
            patch.object(refresh_attempt._RefreshAttempt, "_check_current", observe),
            patch.object(SQLiteUnitOfWork, "transaction", writer),
            self.network(
                (
                    {
                        "access_token": "readonly.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            result = self.refresh(previous, vault)
        self.assertTrue(observations)
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(len(self.sockets), 1)

    def test_publication_rejection_before_dispatch_command_records_no_effect(self):
        previous, result = self._reject_runtime_publication(DispatchRefresh)
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)
        self.assertFalse(result.lease.unresolved)
        self.assertEqual(result.custody[-1].state.status, "proven_deleted")
        self.assertEqual(len(self.sockets), 0)

    def test_publication_rejection_before_publish_command_quarantines_candidate(self):
        previous, result = self._reject_runtime_publication(PublishRefreshCandidate)
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertTrue(result.lease.unresolved)
        self.assertTrue(result.effects[-1].state.dispatched)
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "refresh_outcome_unknown")
        self.assertEqual(len(result.validations), len(previous.validations) + 1)
        self.assertEqual(len(self.sockets), 1)

    def test_publication_rejection_after_dispatch_commit_preserves_unknown_outcome(self):
        previous, result = self._reject_runtime_publication(DispatchRefresh, after_commit=True)
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertTrue(result.lease.unresolved)
        self.assertTrue(result.effects[-1].state.dispatched)
        self.assertEqual(result.operations[-1].state.outcome, "outcome_unknown")
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(len(self.sockets), 0)

    def _reject_runtime_publication(self, command_type, *, after_commit=False):
        previous, vault = self.initial()
        transition = refresh_attempt._RefreshAttempt._transition
        adopt = refresh_receipts._adopt
        publication = self.runtime._publication_metadata
        changed = []

        def invalidate(command):
            if type(command) is command_type:
                changed.append(True)
                object.__setattr__(self.runtime, "_publication_metadata", None)

        def before_command(attempt, command):
            invalidate(command)
            return transition(attempt, command)

        def after_acknowledgement(attempt, command, result):
            adopt(attempt, command, result)
            invalidate(command)

        @contextmanager
        def restore_publication():
            try:
                yield
            finally:
                object.__setattr__(self.runtime, "_publication_metadata", publication)

        with (
            restore_publication(),
            patch.object(refresh_receipts, "_adopt", after_acknowledgement)
            if after_commit else patch.object(
                refresh_attempt._RefreshAttempt, "_transition", before_command
            ),
            patch.object(
                refresh_attempt.OAuthPublicDnsResolver,
                "resolve",
                autospec=True,
                side_effect=refresh_attempt.OAuthPublicDnsResolver.resolve,
            ) as dns,
            self.network(
                (
                    {
                        "access_token": "frontier.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(changed, [True])
        if command_type is DispatchRefresh:
            dns.assert_not_called()
        self.assert_durable_current(result)
        return previous, result

    def test_refresh_uses_loaded_declarations_without_repeated_filesystem_discovery(self):
        previous, vault = self.initial()
        with (
            patch.object(
                observation,
                "discover_source_plugins",
                side_effect=AssertionError("refresh rediscovered loaded declarations"),
            ) as discovery,
            self.network(
                (
                    {
                        "access_token": "mounted.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            result = self.refresh(previous, vault)
        discovery.assert_not_called()
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.binding, previous.binding)
        self.assertEqual(result.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1)
        self.assertEqual(len(self.sockets), 1)

    def test_source_selectors_are_seeded_once_but_coordinates_and_selection_are_rechecked(self):
        previous, vault = self.initial()
        with (
            patch.object(
                acquisition.RefreshPhaseReader,
                "_seed",
                autospec=True,
                side_effect=acquisition.RefreshPhaseReader._seed,
            ) as seed,
            patch.object(
                acquisition, "_root_coordinates", wraps=acquisition._root_coordinates
            ) as source,
            patch.object(
                acquisition,
                "decode_current_input_records",
                wraps=acquisition.decode_current_input_records,
            ) as current,
            self.network(
                (
                    {
                        "access_token": "source.reference.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(result.lifecycle.state, "ready")
        seed.assert_called_once()
        # Every full acquisition reconstructs the seed's selectors from fresh
        # canonical inputs; retaining coordinates must not retain authority.
        self.assertEqual(source.call_count, current.call_count + 1)
        self.assertGreater(current.call_count, 1)
        self.assertEqual(len(self.sockets), 1)

    def test_removed_selection_after_source_capture_still_blocks_dispatch(self):
        previous, vault = self.initial()
        original_read = OAuthCredentialVault.read_candidate
        invalidated = []

        def read(*args, **kwargs):
            result = original_read(*args, **kwargs)
            with self._refresh_provider.session() as session, session.transaction() as scope:
                choices = session.registration_selection_store(
                    require_choice_current=lambda *_: self.fail("Clearing a choice admitted one.")
                )
                selection = choices.get_selection(
                    previous.approvals[-1].payload["parents"]["registration_selection_id"]
                )
                choices.clear(
                    scope=scope, expected=choices.get_slot(selection.payload["slot_digest"])
                )
            invalidated.append(True)
            return result

        with (
            patch.object(OAuthCredentialVault, "read_candidate", read),
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("removed selection did DNS")
            ) as dns,
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(invalidated, [True])
        dns.assert_not_called()
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)

    def test_connection_changed_after_vault_read_prevents_dispatch(self):
        previous, vault = self.initial()
        original = OAuthCredentialVault.read_candidate

        def read(*args, **kwargs):
            result = original(*args, **kwargs)
            update_connection(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=self.roots,
                connection_id=self.connection.connection_id,
                display_name="Changed during refresh",
                settings={"endpoint": "https://mcp.example/mcp"},
                secret_refs={},
                command_origin="local.cli",
            )
            return result

        with (
            patch.object(OAuthCredentialVault, "read_candidate", read),
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("changed connection did DNS")
            ) as dns,
        ):
            result = self.refresh(previous, vault)
        dns.assert_not_called()
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)

    def test_response_after_deadline_stays_quarantined_without_retry_or_publication(self):
        previous, vault = self.initial()
        original = refresh_attempt.OAuthTokenHttpTransport.post_once
        monotonic = time.monotonic
        offset = [0.0]

        def post(*args, **kwargs):
            response = original(*args, **kwargs)
            offset[0] = 31.0
            return response

        with (
            self.network(
                (
                    {
                        "access_token": "expired.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(refresh_attempt.OAuthTokenHttpTransport, "post_once", post),
            patch.object(time, "monotonic", side_effect=lambda: monotonic() + offset[0]),
            self.assertLogs(
                "branespace.app.services.governance.authorizations.ceremony.token_diagnostics",
                level="WARNING",
            ) as diagnostic,
        ):
            result = self.refresh(previous, vault)
        self.assertIn("phase=provider_call", diagnostic.output[0])
        self.assertIn("deadline_elapsed=True", diagnostic.output[0])
        self.assertNotIn("expired.refresh.fixture", " ".join(diagnostic.output))
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertEqual(result.pointer, previous.pointer)
        self.assertTrue(result.lease.unresolved)
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "refresh_outcome_unknown")
        self.assertIsNotNone(result.quarantines[-1]["candidate_metadata"])
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(result.effects[-1].trace["diagnostic_code"], "token_provider_failed")
        self.assertEqual(len(self.sockets), 1)


class OAuthRefreshAcquisitionTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    """The actual combined SQL owner acquires facts once and fences each release."""

    def initial(self, **options):
        result = fixture.OAuthRefreshTests.initial(self, **options)
        self.sockets.clear()
        return result

    @contextmanager
    def phase(self, *, before_confirm=None, **options):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAUTH_AUTHORIZATION_PROFILE_ID,
            OAUTH_STEWARD_PLUGIN_ID,
        )

        provider = self._refresh_provider
        if not hasattr(self, "_phase_committed"):
            self._phase_committed = provider.preparation_reader()
            self.addCleanup(self._phase_committed.close)
        entered = []

        def acquire(storage, scope):
            if not hasattr(self, "_phase_acquirer"):
                self._phase_acquirer = storage.oauth_refresh_reader()
            observed, facts = self._phase_acquirer.acquire(
                storage,
                connection_id=self.connection.connection_id,
                profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                plugin_ids=(OAUTH_STEWARD_PLUGIN_ID,),
                **options,
            )
            entered.append(facts)
            return observed, facts

        def confirm(cursor):
            facts = entered[-1]
            if before_confirm is not None:
                before_confirm()
            current = self._phase_committed.observe_phase(facts.confirmation, cursor=cursor)
            self.assertTrue(facts.frontier.same_dependencies(current))
            return current.storage_observation

        with (
            provider.phase_session(readonly=True) as owner,
            owner.observation_phase(acquire, confirm) as (_, _, facts),
        ):
            yield facts

    def trace(self):
        import sqlite3

        statements, connect = [], sqlite3.connect

        def observed_connect(*args, **kwargs):
            connection = connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        return statements, patch("sqlite3.connect", observed_connect)

    def reads(self, statements):
        return sum(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements)

    def assert_failure_context(self, error, expected):
        chain = []
        while error is not None and all(error is not prior for prior in chain):
            chain.append(error)
            error = error.__context__
        self.assertTrue(any(isinstance(error, expected) for error in chain), chain)

    def test_first_seed_and_full_proof_then_each_phase_use_exact_sql_budget(self):
        self.initial()
        statements, trace = self.trace()
        with trace:
            with self.phase() as facts:
                self.assertIsNotNone(facts.inputs)
                self.assertIsNotNone(facts.ceremony.authority)
                self.assertEqual(self.reads(statements), 2)
            self.assertEqual(self.reads(statements), 3)
            statements.clear()
            with self.phase():
                self.assertEqual(self.reads(statements), 1)
            self.assertEqual(self.reads(statements), 2)
        self.assertEqual(self.sockets, [])

    def test_fresh_pointer_noop_and_local_settlement_need_no_refresh_grant(self):
        self.initial(consent=False)
        statements, trace = self.trace()
        with trace:
            with self.phase(fresh_after_epoch_ms=0) as facts:
                self.assertIsNone(facts.inputs)
                self.assertIsNone(facts.ceremony.authority)
                self.assertEqual(self.reads(statements), 1)
            self.assertEqual(self.reads(statements), 2)
            statements.clear()
            with self.phase(live=False) as facts:
                self.assertIsNone(facts.ceremony.authority)
                self.assertEqual(self.reads(statements), 1)
            self.assertEqual(self.reads(statements), 2)
        self.assertEqual(self.sockets, [])

    def test_independent_exit_rejects_revoked_grant_and_preserves_initial_facts(self):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        previous, _ = self.initial()
        authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])

        def revoke():
            with self._refresh_provider.session() as writer:
                ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")

        with (
            self.assertRaises(ProfilePreparationChangesUnavailable),
            self.phase(before_confirm=revoke) as facts,
        ):
            initial_frontier = facts.frontier.dependency_state
        self.assertEqual(facts.frontier.dependency_state, initial_frontier)
        self.assertEqual(self.sockets, [])

    def test_original_runtime_generation_is_fenced_at_entry_and_exit(self):
        from branespace.kernel.domain.extensions.plugins import (
            PLUGIN_DISABLED_EVENT_TYPE,
            PLUGIN_EVENT_SOURCE,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.initial()
        with self.phase() as facts:
            runtime_cursor = facts.frontier.storage_observation.cursor
        # Move the phase-entry cursor beyond the runtime publication without
        # changing any relevant dependency, exercising the separate exit witness.
        with self._refresh_provider.session() as writer, writer.transaction():
            writer.events.append(
                event_type="fixture.observed", source="fixture", actor_id="fixture", payload={}
            )
        with self.phase(runtime_cursor=runtime_cursor):
            pass

        def retire_runtime():
            with self._refresh_provider.session() as writer, writer.transaction():
                writer.events.append(
                    event_type=PLUGIN_DISABLED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload={},
                )

        with (
            self.assertRaises(ProfilePreparationChangesUnavailable),
            self.phase(runtime_cursor=runtime_cursor, before_confirm=retire_runtime),
        ):
            pass
        with (
            self.assertRaises(ConversationStorageError) as failure,
            self.phase(runtime_cursor=runtime_cursor),
        ):
            self.fail("A retired publication released current facts.")
        self.assert_failure_context(failure.exception, CoreStorageUnavailable)
        self.assertEqual(self.sockets, [])
