"""Real mounted discovery uses the captured adapter through consent, effects and cleanup."""

import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.runtime.oauth.metadata_http import OAuthPublicDnsResolver
from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.data_layer.authorization_journal.ceremony.commands.metadata_effects import (
    AuthorizationMetadataEffectStore,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
    OAuthDiscoveryScenario,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)


class DiscoveryWriterContract(SelectionFixture):
    presenter = OAuthDiscoveryScenario.presenter
    documents = OAuthDiscoveryScenario.documents
    network = OAuthDiscoveryScenario.network

    def attempt(self, provider=None):
        return discovery.open_oauth_metadata_discovery(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            core_port=8765,
            source_id=self.source_id,
            expected_source_revision=None,
            connection_id=self.connection.connection_id,
            consumer_class=getattr(self, "consumer_class", "remote_mcp"),
            storage_provider=self.provider if provider is None else provider,
        )

    def select_current(self):
        return self.select(
            query=self.query | {"consumer_class": getattr(self, "consumer_class", "remote_mcp")}
        )

    def inspect(self):
        def denied(*_):
            self.fail("readback attempted admission")

        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = session.authorization_ceremony_store(
                require_parents_current=denied,
                require_presenter_decision=denied,
                require_coordinator_start=denied,
            )
            return store.get_for_connection(
                self.connection.connection_id,
                "connection.authorization.oauth.authorization_code_pkce.v1",
            )

    def test_two_acknowledged_reads_and_cleanup_survive_independent_reopen(self):
        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            first = attempt.read("protected_resource")
            self.assertEqual(len(first.payload["public_document"]["authorization_servers"]), 2)
            second = attempt.read("authorization_server")
            self.assertEqual(second.payload["public_document"]["issuer"], "https://issuer.example")
            self.assertEqual(len(self.inspect().effects), 2)
        current = self.inspect()
        self.assertEqual(current.lifecycle.state, "absent")
        self.assertIsNone(current.lease.operation_id)
        self.assertEqual(
            [e.trace["terminal_state"] for e in current.effects], ["succeeded", "succeeded"]
        )
        self.assertEqual(len(self.sockets), 2)
        for _, socket in self.sockets:
            self.assertEqual(len(socket.sent), 1)
            self.assertNotIn(b"Authorization:", socket.sent[0])
            self.assertTrue(socket.closed)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in session.events.list_events()]
            )
        self.assertNotIn("private-raw-marker", persisted)

    def test_browser_callback_and_exchange_publish_one_reopenable_binding(self):
        self.complete_initial_sign_in(allow_refresh=False)

    def test_initial_publication_and_refresh_permission_commit_together(self):
        self.complete_initial_sign_in(allow_refresh=True)

    def complete_initial_sign_in(self, *, allow_refresh):
        from urllib.parse import parse_qs, urlencode, urlsplit

        from branespace.app.services.governance.authorizations.ceremony import exchange
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.custody.pending import (
            OAuthPrivateVault,
        )
        from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
            PendingVault,
        )

        self.select_current()
        vault, urls = PendingVault(), []
        token = dict(
            access_token="synthetic-selected-access",
            token_type="Bearer",
            expires_in=3600,
            scope="read",
        )
        if allow_refresh:
            token["refresh_token"] = "synthetic-selected-refresh"
        with (
            self.presenter(),
            self.network((*self.documents(), token)),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                exchange, "OAuthCredentialVault", side_effect=lambda: OAuthCredentialVault(vault)
            ),
            patch.object(
                discovery.webbrowser, "open", side_effect=lambda url, **_: urls.append(url) or True
            ),
            self.attempt() as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=allow_refresh)
            attempt.start_browser()
            params = parse_qs(urlsplit(urls[0]).query)
            validated = attempt.accept_callback(
                query=urlencode(
                    dict(
                        iss="https://issuer.example",
                        state=params["state"][0],
                        code="synthetic-code",
                    )
                ).encode(),
                callback_uri=params["redirect_uri"][0],
            )
            completed = exchange.exchange_authorization_code(attempt, validated)
        self.assert_durable_current(completed)
        self.assertEqual(completed.lifecycle.state, "ready")
        self.assertIsNone(completed.lease.operation_id)
        self.assertIsNotNone(completed.pointer)
        self.assertEqual(len(self.sockets), 3)
        self.assertTrue(
            all(
                c.state.status == "proven_deleted"
                for c in completed.custody
                if c.record["bundle_kind"] == "pending"
            )
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
                maintenance_scope,
                refresh_grant_key,
            )

            if allow_refresh:
                approval = next(
                    item
                    for item in completed.approvals
                    if item.digest == completed.binding["ceremony_approval_digest"]
                )
                grant = session.scoped_permissions.get(
                    **refresh_grant_key(
                        maintenance_scope(binding=completed.binding, approval=approval)
                    )
                )
                self.assertIsNotNone(grant)
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in session.events.list_events()]
            )
        for secret in (
            "synthetic-selected-access",
            "synthetic-selected-refresh",
            "synthetic-code",
            "private-raw-marker",
        ):
            self.assertNotIn(secret, persisted)

    def test_denial_has_no_network_effect_and_reopens_as_denied(self):
        self.select_current()
        with (
            self.presenter(accept=False),
            patch.object(
                OAuthPublicDnsResolver, "resolve", side_effect=AssertionError("denial did DNS")
            ) as dns,
            self.assertRaises(discovery.OAuthDiscoveryDeclined),
            self.attempt(),
        ):
            self.fail("denied discovery started")
        dns.assert_not_called()
        current = self.inspect()
        self.assertEqual(current.approvals[-1].payload["state"], "denied")
        self.assertFalse(current.effects)
        self.assertIsNone(current.lease.operation_id)

    def test_pre_effect_checks_are_readonly_and_reject_replaced_selection(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        provider, observed = self.provider, []

        class ObservedProvider:
            def __getattr__(inner, name):
                return getattr(provider, name)

            @contextmanager
            def session(inner, **kwargs):
                observed.append(kwargs.get("readonly", False))
                with provider.session(**kwargs) as session:
                    yield session

            @contextmanager
            def phase_session(inner, **kwargs):
                with provider.phase_session(**kwargs) as owner:

                    @contextmanager
                    def phase(acquire, confirm, *, writer=False):
                        observed.append(not writer)
                        with owner.observation_phase(acquire, confirm, writer=writer) as result:
                            yield result

                    class ObservedOwner:
                        observation_phase = staticmethod(phase)

                        def __getattr__(inner, name):
                            return getattr(owner, name)

                        def read_oauth_source_current(inner, **selectors):
                            observed.append(True)
                            return owner.read_oauth_source_current(**selectors)

                    yield ObservedOwner()

        self.select_current()
        with self.presenter(), self.network(), self.attempt(ObservedProvider()) as attempt:
            attempt.read("protected_resource")
            observed.clear()
            attempt._check_current()
            self.assertEqual(observed, [True])
            self.select_current()
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                attempt._check_current()
            self.assertEqual(len(self.sockets), 1)

    def test_effect_check_closes_snapshot_before_policy_and_reconfirms_changed_source(self):
        from branespace.app.services.governance.authorizations.ceremony import current
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.select_current()
        original, checked, owners = current.require_discovery_parents, [], []
        phase_session = type(self.provider).phase_session

        @contextmanager
        def capture(provider, **options):
            with phase_session(provider, **options) as owner:
                owners.append(owner)
                yield owner

        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")

            def change_source(owner, operation, approval, inputs):
                native = owners[-1]
                self.assertFalse(native._entered)
                session = native._session
                transactions = session.transactions
                self.assertIsNone(transactions._scope)
                self.assertIsNone(transactions._storage_phase)
                self.assertTrue(session._fact_cleanup_receipt.confirmed)
                # Test released custody through the real reader. Native drivers
                # classify a closed transport differently; none may return data.
                with self.assertRaises(Exception) as ended, session.read_snapshot():
                    session.local_identity.read()
                self.assertIn(
                    type(ended.exception).__name__,
                    {
                        "TransactionScopeError",
                        "OperationalError",
                        "InterfaceError",
                        "ProgrammingError",
                    },
                )
                checked.append(True)
                self.select_current()
                return original(owner, operation, approval, inputs)

            with (
                patch.object(type(self.provider), "phase_session", capture),
                patch.object(current, "require_discovery_parents", side_effect=change_source),
                self.assertRaises(
                    (
                        AuthorizationCeremonyUnavailable,
                        discovery.OAuthDiscoveryUnavailable,
                        ProfilePreparationChangesUnavailable,
                    )
                ),
            ):
                attempt._check_current()
            self.assertEqual(checked, [True])
            self.assertEqual(len(self.sockets), 1)

    def test_fixed_effect_check_uses_one_source_observation_and_rejects_later_revocation(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")
            with patch.object(
                type(attempt._source_confirmation),
                "observe_phase",
                side_effect=AssertionError("Fixed currentness acquired a second observation"),
            ):
                attempt._check_current()
                self.select_current()
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    attempt._check_current()
            self.assertEqual(len(self.sockets), 1)

    def test_fixed_source_read_composes_ceremony_and_source_evidence(self):
        from branespace.data_layer.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )

        read, observed = ProjectionAccess.read, []

        def capture(access, *args, **kwargs):
            rows = read(access, *args, **kwargs)
            roles = {row.get("record_role") for row in rows}
            if any(isinstance(role, str) and role.startswith("input_") for role in roles):
                observed.append((access.dialect, roles))
            return rows

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")
            with patch.object(ProjectionAccess, "read", capture):
                attempt._check_current()
            self.assertEqual(len(observed), 1)
            dialect, roles = observed[0]
            # Native plans stay separate where composition regresses execution.
            # SQLite/PostgreSQL acquire the ceremony in this same statement.
            combined = dialect in ("sqlite", "postgresql")
            self.assertEqual("p0" in roles, combined)
            if combined:
                self.assertIn("event", roles)
                self.assertIn("p1", roles)
            self.assertEqual(len(self.sockets), 1)

    def test_fixed_source_read_rejects_missing_source_or_ceremony_witness(self):
        from branespace.data_layer.authorization_journal.ceremony.acquisition import current
        from branespace.data_layer.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        read, decode = ProjectionAccess.read, current.decode_current_records
        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")
            for group in ("input_connection", "event"):
                removed = []

                def omit_witness(access, *args, removed=removed, group=group, **kwargs):
                    rows = read(access, *args, **kwargs)
                    result = []
                    for row in rows:
                        role = row.get("record_role", "")
                        if group != "event" and role == group:
                            removed.append(role)
                        else:
                            result.append(row)
                    return tuple(result)

                def omit_canonical(records, *args, group=group, removed=removed, **kwargs):
                    # Staged engines independently reacquire locator events.
                    # Remove a final canonical witness, after that acquisition.
                    result = []
                    for row in records:
                        if group == "event" and not removed and row["record_role"] == "event":
                            removed.append("event")
                        else:
                            result.append(row)
                    return decode(tuple(result), *args, **kwargs)

                with (
                    self.subTest(group=group),
                    patch.object(ProjectionAccess, "read", omit_witness),
                    patch.object(current, "decode_current_records", omit_canonical),
                    self.assertRaises(AuthorizationCeremonyUnavailable),
                ):
                    attempt._check_current()
                self.assertEqual(len(removed), 1)
                self.assertEqual(len(self.sockets), 1)
            # The fault changed only returned evidence, not canonical storage.
            attempt._check_current()

    def test_initial_and_cleanup_operations_own_their_storage_admission(self):
        provider, original = self.provider, self.attempt

        class OwnedProvider:
            def __getattr__(inner, name):
                return getattr(provider, name)

            def session(inner, **kwargs):
                raise AssertionError("Sign-in opened separate pre-operation admission")

        @contextmanager
        def attempt():
            with original(OwnedProvider()) as value:
                yield value

        with patch.object(self, "attempt", attempt):
            self.complete_initial_sign_in(allow_refresh=True)

    def test_fixed_preparations_and_callback_do_not_use_generic_live_reads(self):
        from branespace.app.services.governance.authorizations.ceremony import current

        read = discovery._DiscoveryAttempt._reader

        def cleanup_read(attempt, work, *, live=True):
            self.assertFalse(live, "A fixed live read entered the generic callback phase")
            return read(attempt, work, live=live)

        with (
            patch.object(discovery._DiscoveryAttempt, "_reader", cleanup_read),
            patch.object(
                current, "read_callback_current", wraps=current.read_callback_current
            ) as callback,
        ):
            self.complete_initial_sign_in(allow_refresh=True)
        self.assertEqual(callback.call_count, 2)
        self.assertIsNone(callback.call_args_list[0].kwargs["expected"])
        self.assertIsNotNone(callback.call_args_list[1].kwargs["expected"])

    def test_fixed_browser_preparation_rejects_missing_canonical_witness(self):
        from branespace.app.services.governance.authorizations.ceremony import current
        from branespace.data_layer.authorization_journal.ceremony.acquisition import current as rows
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        decode, removed = rows.decode_current_records, []

        def omit_canonical(records, *args, **kwargs):
            result = []
            for row in records:
                if not removed and row["record_role"] == "event":
                    removed.append("event")
                else:
                    result.append(row)
            return decode(tuple(result), *args, **kwargs)

        self.select_current()
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            self.attempt() as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=True)
            with (
                patch.object(rows, "decode_current_records", omit_canonical),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                current.read_browser_preparation(attempt)
            self.assertEqual(removed, ["event"])
            current.read_browser_preparation(attempt)

    def test_fixed_browser_preparation_cleanup_failure_preserves_unknown(self):
        from branespace.data_layer.transactions.phase import DeferredStorageSession

        self.select_current()
        with (
            self.presenter(),
            self.network(),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            self.attempt() as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=True)
            with (
                patch.object(
                    DeferredStorageSession,
                    "read_oauth_source_current",
                    side_effect=TransactionRollbackOutcomeUnknownError("lost reply"),
                ),
                self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown),
            ):
                attempt.start_browser()
            self.assertTrue(attempt._uncertain)
            self.assertIsNone(attempt._pending)
            self.assertEqual(len(self.sockets), 2)
        self.assertEqual(self.inspect().lease.operation_id, attempt.operation_id)

    def test_callback_vault_exit_reacquires_and_rejects_changed_selection(self):
        from branespace.app.services.governance.authorizations.ceremony import current

        read, observations = current.read_callback_current, []

        def changed(attempt, *, expected=None):
            observations.append(expected)
            if expected is not None:
                self.select_current()
            return read(attempt, expected=expected)

        with (
            patch.object(current, "read_callback_current", changed),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
        ):
            self.complete_initial_sign_in(allow_refresh=True)
        self.assertEqual(len(observations), 2)
        self.assertIsNone(observations[0])
        self.assertIsNotNone(observations[1])
        self.assertEqual(len(self.sockets), 2)

    def test_protocol_lifetime_check_does_not_read_storage_and_still_expires(self):
        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")
            with patch.object(
                type(self.provider), "session", side_effect=AssertionError("protocol read storage")
            ):
                attempt._require_custody_active(attempt._route)
                with (
                    patch.object(attempt, "_discovery_monotonic_end", 0),
                    self.assertRaises(discovery.OAuthDiscoveryUnavailable),
                ):
                    attempt._require_custody_active(attempt._route)

    def test_unconfirmed_source_snapshot_cleanup_preserves_uncertain_attempt(self):
        from branespace.data_layer.transactions.phase import DeferredStorageSession

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            attempt.read("protected_resource")
            with (
                patch.object(
                    DeferredStorageSession,
                    "read_oauth_source_current",
                    side_effect=TransactionRollbackOutcomeUnknownError("synthetic lost reply"),
                ),
                self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown),
            ):
                attempt._check_current()
            self.assertTrue(attempt._uncertain)
            with self.assertRaises(discovery.OAuthDiscoveryUnavailable):
                attempt._check_current()
            self.assertEqual(len(self.sockets), 1)
        self.assertEqual(self.inspect().lease.operation_id, attempt.operation_id)

    def test_journal_reuses_source_connection_only_inside_its_acquired_phase(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.select_current()
        observed = []
        with self.presenter(), self.network(), self.attempt() as attempt:

            def inspect_source(store, effects, admission, scope, resolve):
                self.assertIsNone(scope)
                projection = store._projection
                self.assertIsNotNone(projection._source_phase)
                observed.append(projection)
                with patch.object(
                    store,
                    "_connection_store",
                    side_effect=AssertionError("Acquired connection was read again"),
                ):
                    for _ in range(3):
                        self.assertEqual(
                            store.require_current_connection(attempt._operation).connection_id,
                            self.connection.connection_id,
                        )

            attempt._reader(inspect_source)
            self.assertIsNone(observed[0]._source_phase)
            self.assertIsNone(observed[0]._observed_inputs)
            # A new phase still acquires its inputs again; the prior observation
            # does not let a replaced registration selection pass currentness.
            self.select_current()
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                attempt._reader(inspect_source)
            self.assertEqual(len(observed), 1)

    def test_selection_changed_during_dns_prevents_network_dispatch(self):
        self.select_current()
        original, calls = OAuthPublicDnsResolver.resolve, []

        def replace_selection(resolver, *args, **kwargs):
            result = original(resolver, *args, **kwargs)
            calls.append(True)
            self.select_current()
            return result

        with (
            self.presenter(),
            self.network(),
            patch.object(OAuthPublicDnsResolver, "resolve", replace_selection),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.attempt() as attempt,
        ):
            attempt.read("protected_resource")
        self.assertEqual(calls, [True])
        self.assertEqual(self.sockets, [])
        current = self.inspect()
        self.assertEqual(current.effects[0].state.stage, "traced")
        self.assertEqual(current.effects[0].trace["terminal_state"], "failed")
        self.assertEqual(current.lifecycle.state, "absent")

    def test_source_facts_copy_is_not_an_acquired_observation(self):
        from dataclasses import replace

        from branespace.data_layer.authorization_journal.phase.source_observation import (
            SourcePhaseReader,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.select_current()
        acquire = SourcePhaseReader.acquire

        def copied(reader, *args, **kwargs):
            observation, facts = acquire(reader, *args, **kwargs)
            return observation, replace(facts)

        with self.presenter(), self.network(), self.attempt() as attempt:
            with (
                patch.object(SourcePhaseReader, "acquire", copied),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                attempt._reader(lambda *_: self.fail("Copied facts admitted a phase"))
            self.assertEqual(self.sockets, [])

    def test_repeated_current_reads_share_one_acquisition_per_phase(self):
        from branespace.data_layer.authorization_journal.ceremony.acquisition import current

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:

            def inspect_current(store, *_):
                first = store.get_current_operation(attempt.operation_id)
                self.assertIsNotNone(first)
                for _ in range(3):
                    self.assertEqual(store.get_current_operation(attempt.operation_id), first)
                return first

            def transition(store, effects, admission, scope, resolve):
                before = inspect_current(store)
                _, operation, _ = attempt._current(store)
                store.cancel_before_exchange(
                    scope=scope,
                    expected_operation=operation,
                    diagnostic_code="interrupted_before_exchange",
                )
                after = inspect_current(store)
                self.assertNotEqual(after, before)
                return after

            with patch.object(current, "load", wraps=current.load) as acquire:
                attempt._reader(inspect_current)
                self.assertEqual(acquire.call_count, 1)
                changed = attempt._writer(transition)
                self.assertEqual(acquire.call_count, 2)
                self.assertEqual(attempt._reader(inspect_current), changed)
                self.assertEqual(acquire.call_count, 3)
                # The test performed the coordinator's cancellation directly.
                attempt._reserved = False

    def test_readonly_parent_callback_cannot_mutate_acquired_source(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()

            def inspect_source(store, effects, admission, scope, resolve):
                self.assertIsNone(scope)

                def changed():
                    store._projection._write(
                        "UPDATE connections SET display_name='unapproved callback write'"
                    )

                with store._boundary():
                    store._run_callback(None, changed)
                self.fail("A write in a read callback was accepted")

            with self.assertRaises(AuthorizationCeremonyUnavailable):
                attempt._reader(inspect_source)
            self.assertEqual(self.inspect(), before)
            # Check the actual connection again in a fresh admitted snapshot.
            attempt._reader(
                lambda store, *_: self.assertEqual(
                    store.require_current_connection(attempt._operation).display_name,
                    self.connection.display_name,
                )
            )
            self.assertEqual(self.sockets, [])

    def test_lost_dispatch_acknowledgement_is_inspectable_and_never_retried(self):
        self.select_current()
        provider = self.provider
        lose = [False]
        original = AuthorizationMetadataEffectStore.dispatch

        def dispatch(store, **kwargs):
            result = original(store, **kwargs)
            lose[0] = True
            return result

        class FaultedProvider:
            def __getattr__(inner, name):
                return getattr(provider, name)

            @contextmanager
            def phase_session(inner, **kwargs):
                with provider.phase_session(**kwargs) as owner:

                    @contextmanager
                    def phase(acquire, confirm, *, writer=False):
                        with owner.observation_phase(acquire, confirm, writer=writer) as result:
                            yield result
                        if lose[0]:
                            lose[0] = False
                            raise TransactionCommitOutcomeUnknownError("synthetic_ack_lost")

                    class FaultedOwner:
                        observation_phase = staticmethod(phase)

                        def __getattr__(inner, name):
                            return getattr(owner, name)

                    yield FaultedOwner()

            @contextmanager
            def session(inner, **kwargs):
                with provider.session(**kwargs) as session:
                    transaction = session.transaction

                    @contextmanager
                    def faulted():
                        with transaction() as scope:
                            yield scope
                        if lose[0]:
                            lose[0] = False
                            raise TransactionCommitOutcomeUnknownError("synthetic_ack_lost")

                    session.transaction = faulted
                    yield session

        with (
            self.presenter(),
            self.network(),
            patch.object(AuthorizationMetadataEffectStore, "dispatch", dispatch),
            self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown),
            self.attempt(FaultedProvider()) as attempt,
        ):
            attempt.read("protected_resource")
        current = self.inspect()
        self.assertEqual(current.effects[0].state.stage, "dispatched")
        self.assertEqual(current.lifecycle.state, "authorizing")
        self.assertFalse(self.sockets)
        with (
            self.presenter(),
            patch.object(
                OAuthPublicDnsResolver,
                "resolve",
                side_effect=AssertionError("uncertain effect replayed"),
            ) as dns,
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.attempt(),
        ):
            self.fail("unresolved writer was stolen")
        dns.assert_not_called()
        self.assertEqual(self.inspect(), current)

    def test_duplicate_effect_identity_blocks_the_next_request_after_reopen(self):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
            EFFECT_RESERVED_EVENT,
        )

        self.select_current()
        with (
            self.presenter(),
            self.network(),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.attempt() as attempt,
        ):
            attempt.read("protected_resource")
            with self.provider.session() as session, session.transaction():
                event = session.events.list_events_by_type(event_types=(EFFECT_RESERVED_EVENT,))[0]
                session.events.append(
                    event_type=event.event_type,
                    source=event.source,
                    actor_id=event.actor_id,
                    payload=event.payload,
                )
            attempt.read("authorization_server")
        self.assertEqual(len(self.sockets), 1)
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.inspect()

    def test_journal_cannot_acknowledge_an_unrelated_write_in_its_source_phase(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()

            def changed(store, effects, admission, scope, resolve):
                resolve()
                _, operation, _ = attempt._current(store)
                store._events.append(
                    event_type="fixture.unrelated.v1",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                return store.cancel_before_exchange(
                    scope=scope,
                    expected_operation=operation,
                    diagnostic_code="interrupted_before_exchange",
                )

            with self.assertRaises(AuthorizationCeremonyUnavailable) as rejected:
                attempt._writer(changed)
            self.assertIsInstance(rejected.exception.__context__, TransactionScopeError)
            self.assertEqual(self.inspect(), before)
            self.assertEqual(self.sockets, [])
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.events.list_events_by_type(event_types=("fixture.unrelated.v1",)), ()
                )

    def test_fixed_source_command_rejects_callback_write_even_after_savepoint_rollback(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        class RolledBackProbe(Exception):
            pass

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before, callbacks = self.inspect(), []

            def command(store, effects, admission, scope, resolve):
                original = store._parents

                def changed(*args):
                    owner = getattr(store._transactions, "_closed_writer_lifetime", None)
                    if store._projection._dialect != "sqlite":
                        self.assertIsNotNone(owner)
                        self.assertTrue(owner._suspended)
                    callbacks.append(True)
                    try:
                        with store._mutation(scope):
                            store._projection._write(
                                "UPDATE connections SET display_name='unapproved callback write'"
                            )
                            raise RolledBackProbe
                    except RolledBackProbe:
                        pass
                    return original(*args)

                _, operation, approval = attempt._current(store)
                with patch.object(store, "_parents", changed):
                    store.require_current_parents(
                        scope=scope,
                        expected_operation=operation,
                        approval=approval,
                    )

            with self.assertRaises(AuthorizationCeremonyUnavailable):
                attempt._writer(command)
            self.assertEqual(callbacks, [True])
            self.assertEqual(self.inspect(), before)
            attempt._reader(
                lambda store, *_: self.assertEqual(
                    store.require_current_connection(attempt._operation).display_name,
                    self.connection.display_name,
                )
            )
            self.assertEqual(self.sockets, [])

    def test_write_after_journal_transition_cannot_be_hidden_by_phase_completion(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()

            def changed(store, effects, admission, scope, resolve):
                _, operation, _ = attempt._current(store)
                store.cancel_before_exchange(
                    scope=scope,
                    expected_operation=operation,
                    diagnostic_code="interrupted_before_exchange",
                )
                store._events.append(
                    event_type="fixture.unrelated.v1",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )

            with self.assertRaises((AuthorizationCeremonyUnavailable, TransactionScopeError)):
                attempt._writer(changed)
            self.assertEqual(self.inspect(), before)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.events.list_events_by_type(event_types=("fixture.unrelated.v1",)), ()
                )
            self.assertEqual(self.sockets, [])

    def test_unavailable_selected_provider_never_starts_a_ceremony(self):
        self.select_current()

        class Unavailable:
            @contextmanager
            def session(inner, **kwargs):
                raise ValueError("selected provider unavailable")
                yield

        with (
            self.presenter(),
            patch.object(
                OAuthPublicDnsResolver, "resolve", side_effect=AssertionError("no storage did DNS")
            ) as dns,
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.attempt(Unavailable()),
        ):
            self.fail("missing provider started")
        dns.assert_not_called()
        self.assertIsNone(self.inspect())


class SQLiteDiscoveryWriterTests(DiscoveryWriterContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLDiscoveryWriterTests(DiscoveryWriterContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class SQLiteTypedDiscoveryWriterTests(
    DiscoveryWriterContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = SelectionFixture.sqlite_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.SQLiteConversationStorageTests.reopen
    consumer_class = "typed_capability"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedDiscoveryWriterTests(
    DiscoveryWriterContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = SelectionFixture.postgres_setup
    arrange = TypedSelectionFixture.arrange
    reopen = storage.PostgreSQLConversationStorageTests.reopen
    consumer_class = "typed_capability"
