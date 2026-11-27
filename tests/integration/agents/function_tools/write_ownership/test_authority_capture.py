"""Initial authority captures retain custom dispatch and cleanup deadlines."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.preparation import authority, initial
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import test_live_owner
from tests.integration.agents.function_tools.remote_storage import test_launch
from tests.integration.agents.function_tools.write_ownership.read_preparation import (
    active_read,
    expire_during_cleanup,
    generation_refusal,
)


class InitialAuthorityCaptureTests(unittest.TestCase):
    def setUp(self):
        self.case = test_launch.SQLiteRemoteLaunchTests("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.arrange_profile()
        self.owner = self.case.prepare_owner()

    def capture(self):
        return authority.capture_function_tool_initial_authority(self.case.prepared)

    def assert_no_execution(self):
        self.assertEqual(self.case.source.requests(), [])
        self.assertFalse(self.case.source.computer_calls.exists())
        with self.case.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_jobs(), ())

    def test_inert_owner_defers_live_authority_to_challenge_preparation(self):
        from branespace.app.services.agents.runs.function_tools.preparation import owner

        with patch.object(
            initial.PreparedFunctionToolInitialConsent,
            "require_current",
            side_effect=initial.FunctionToolInitialConsentUnavailable("stale"),
        ) as current:
            inert = owner.FunctionToolInitialRunOwner(
                guard=owner._GUARD, prepared=self.case.prepared
            )
            self.addCleanup(inert.close)
            current.assert_not_called()
            with self.assertRaises(initial.FunctionToolInitialConsentUnavailable):
                inert._prepare()
            current.assert_called_once()
        self.assertFalse(inert._preparation_written)
        self.assert_no_execution()

    def test_grant_derivation_defers_consent_admission_to_its_capture_owner(self):
        with patch.object(
            initial.PreparedFunctionToolInitialConsent,
            "require_current",
            side_effect=initial.FunctionToolInitialConsentUnavailable("stale"),
        ) as current:
            derived = FunctionToolProfileAuthority.from_initial_consent(self.case.prepared)
            self.addCleanup(derived.close)
            self.assertIs(derived._binding, self.case.prepared.binding)
            current.assert_not_called()
            with self.assertRaises(initial.FunctionToolInitialConsentUnavailable):
                self.capture()
            current.assert_called_once()
        self.assert_no_execution()

    @contextmanager
    def acquisitions(self):
        original, acquired = ConnectionOwner.lease, []

        @contextmanager
        def counted(owner, *args, **kwargs):
            acquired.append(owner)
            with original(owner, *args, **kwargs) as handle:
                yield handle

        with patch.object(ConnectionOwner, "lease", counted):
            yield acquired

    def test_capture_matches_ordinary_facts_in_one_owned_read(self):
        factory = FunctionToolProfileAuthority.__dict__["from_initial_consent"]

        def ordinary(kind, prepared, **arguments):
            self.assertEqual(arguments, {})
            return factory.__func__(kind, prepared)

        with patch.object(
            FunctionToolProfileAuthority, "from_initial_consent", classmethod(ordinary)
        ):
            expected = self.capture()
        with self.acquisitions() as acquired:
            observed = self.capture()
        self.assertEqual(observed, expected)
        self.assertEqual(len(acquired), 1)
        self.assertIs(observed.function_tool_consent, self.case.prepared)
        self.assert_no_execution()

    def _custom_grant_method(self, name, *, restores):
        kind = FunctionToolProfileAuthority
        original, reached = kind.__dict__[name], []
        with active_read(RunStorage, "read") as active:

            def custom(receiver, *args, **arguments):
                reached.append(bool(active))
                self.assertEqual(arguments, {})
                if restores:
                    setattr(kind, name, original)
                method = original.__func__ if isinstance(original, classmethod) else original
                return method(receiver, *args, **arguments)

            replacement = classmethod(custom) if isinstance(original, classmethod) else custom
            with patch.object(kind, name, replacement), self.acquisitions() as acquired:
                observed = self.capture()
        self.assertEqual(reached, [False])
        self.assertGreater(len(acquired), 1)
        self.assertIs(observed.function_tool_consent, self.case.prepared)
        self.assert_no_execution()

    def test_custom_grant_factory_keeps_ordinary_call_shape(self):
        self._custom_grant_method("from_initial_consent", restores=False)

    def test_self_restoring_grant_factory_keeps_ordinary_call_shape(self):
        self._custom_grant_method("from_initial_consent", restores=True)

    def test_custom_grant_deriver_keeps_ordinary_call_shape(self):
        self._custom_grant_method("_derive", restores=False)

    def test_self_restoring_grant_deriver_keeps_ordinary_call_shape(self):
        self._custom_grant_method("_derive", restores=True)

    def test_self_restoring_grant_descriptor_runs_only_on_ordinary_path(self):
        kind, reached = FunctionToolProfileAuthority, []
        original = kind.__dict__["_derive"]
        with active_read(RunStorage, "read") as active:

            def supplied(owner):
                reached.append(bool(active))
                kind._derive = original
                return original.__get__(owner, kind)

            with patch.object(kind, "_derive", property(supplied)), self.acquisitions() as acquired:
                observed = self.capture()
        self.assertEqual(reached, [False])
        self.assertGreater(len(acquired), 1)
        self.assertIs(observed.function_tool_consent, self.case.prepared)
        self.assert_no_execution()

    def test_supplied_options_clock_keeps_ordinary_capture(self):
        options, reached = self.case.catalog_authority._options, []
        with active_read(RunStorage, "read") as active:

            def clock():
                reached.append(bool(active))
                raise RuntimeError("Synthetic supplied clock refusal.")

            with (
                patch.object(options, "_clock", clock),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                self.capture()
        self.assertEqual(reached, [False])
        self.assert_no_execution()

    def test_generic_participants_settle_before_the_fresh_grant_snapshot(self):
        factory = FunctionToolProfileAuthority.__dict__["from_initial_consent"]
        participants, reached = authority._participants, []

        def ordinary(kind, prepared, **arguments):
            self.assertEqual(arguments, {})
            return factory.__func__(kind, prepared)

        with active_read(RunStorage, "read") as active:

            def revoke(prepared, **arguments):
                self.assertEqual(arguments, {})
                reached.append(bool(active))
                result = participants(prepared)
                self._revoke_mcp()
                return result

            with (
                patch.object(
                    FunctionToolProfileAuthority, "from_initial_consent", classmethod(ordinary)
                ),
                patch.object(authority, "_participants", revoke),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                self.capture()
        self.assertEqual(reached, [False])
        self.assert_no_execution()

    def _assert_generation_callback(self, *, restores):
        with (
            generation_refusal(self.case.profile, RunStorage, "read", restores=restores) as reached,
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            self.capture()
        self.assertEqual(reached, [False])
        self.assert_no_execution()

    def test_supplied_generation_callback_keeps_ordinary_capture(self):
        self._assert_generation_callback(restores=False)

    def test_self_restoring_generation_callback_keeps_ordinary_capture(self):
        self._assert_generation_callback(restores=True)

    def test_inherited_catalog_refusals_keep_ordinary_capture(self):
        catalog = self.case.prepared.computer._catalog
        for name in (
            "_require_live_preparation_locked",
            "_require_current_challenge_runtime_identity_locked",
        ):
            with self.subTest(name=name):
                reached = []
                with active_read(RunStorage, "read") as active:

                    def refuse(owner, *args, reached=reached, active=active):
                        reached.append((owner is catalog, bool(active)))
                        raise ValueError("Synthetic inherited custody refusal.")

                    with (
                        patch.object(type(catalog), name, refuse),
                        self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
                    ):
                        self.capture()
                self.assertEqual(reached, [(True, False)])
        self.assert_no_execution()

    def _assert_cleanup_expiry(self, *, backwards):
        with (
            expire_during_cleanup(self.case, RunStorage, "read", backwards=backwards) as closed,
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            self.capture()
        self.assertEqual(closed, [True])
        self.assert_no_execution()

    def test_cleanup_preserves_the_fresh_monotonic_cutoff(self):
        self._assert_cleanup_expiry(backwards=False)

    def test_cleanup_rejects_wall_time_before_the_observation(self):
        self._assert_cleanup_expiry(backwards=True)

    def test_cleanup_loss_withholds_the_capture(self):
        original, reached = ConnectionOwner.lease, []

        @contextmanager
        def lose_cleanup(owner, *args, **kwargs):
            with original(owner, *args, **kwargs) as handle:
                yield handle
            reached.append(True)
            raise OSError("synthetic release acknowledgement lost")

        with (
            patch.object(ConnectionOwner, "lease", lose_cleanup),
            self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
        ):
            self.capture()
        self.assertEqual(reached, [True])
        self.assert_no_execution()

    def test_self_restoring_provider_read_refusal_stays_observable(self):
        provider = self.case.profile.agent.generation._publication_metadata.storage_provider
        kind, reached = type(provider), []
        original = kind.phase_session
        with active_read(RunStorage, "read") as active:

            def refuse(receiver, *args, **arguments):
                if receiver is provider and arguments.get("readonly") is True:
                    reached.append(bool(active))
                    kind.phase_session = original
                    raise RuntimeError("synthetic selected readonly refusal")
                return original(receiver, *args, **arguments)

            with (
                patch.object(kind, "phase_session", refuse),
                self.assertRaises(initial.FunctionToolInitialConsentUnavailable),
            ):
                self.capture()
        self.assertEqual(reached, [False])
        self.assert_no_execution()

    def test_capture_refuses_same_head_canonical_graph_drift(self):
        journal = self.case.profile.remote_tools[0]._binding_observation().journal
        identity = journal.record.payload["operation_id"]
        with self.case.reopen().session() as writer, writer.transaction():
            head = writer.events.head_sequence()
            cursor = writer._connection.execute(
                "DELETE FROM relation_adjacency WHERE relation_id = ?",
                (identity,),
            )
            try:
                self.assertGreater(cursor.rowcount, 0)
            finally:
                cursor.close()
            self.assertEqual(writer.events.head_sequence(), head)
        try:
            with self.assertRaises(initial.FunctionToolInitialConsentUnavailable):
                self.capture()
            self.assert_no_execution()
        finally:
            with self.case.reopen().session() as writer, writer.transaction() as scope:
                self.assertEqual(
                    writer.catalog_operations.rebuild(
                        scope=scope,
                        operation_id=identity,
                    ),
                    journal,
                )

    def _revoke_mcp(self):
        scope = self.case.profile.remote_tools[0].authority_scope
        with self.case.reopen().session() as writer:
            result = ScopedPermissionGrantService(
                grants=writer.scoped_permissions,
                events=writer.events,
                transactions=writer,
            ).revoke(
                caller_plugin_id=self.case.profile.agent.caller_activation.plugin_id,
                capability_name="mcp.tool.invoke",
                risk_class=RiskClass.CRITICAL,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id="fixture.operator",
            )
        self.assertTrue(result.grant_found)
        self.assertFalse(result.already_revoked)
        self.assertEqual(result.record.status.value, "revoked")

    def test_second_capture_rechecks_revocation_during_human_approval(self):
        reached = []

        def approve(presenter, prepared_result):
            self.assertIs(prepared_result, self.case.prepared.prepare_result)
            self._revoke_mcp()
            reached.append(True)
            return True

        with patch(test_live_owner._PRESENTER, approve):
            result = self.owner.present_and_consume()
        self.assertEqual(reached, [True])
        self.assertEqual(result.state.value, "unavailable")
        self.assertIsNone(result.custody)
        self.assert_no_execution()

    def test_consumption_rechecks_revocation_after_the_capture(self):
        original, reached = test_live_owner.owners.capture_function_tool_initial_authority, []

        def revoked(prepared):
            snapshot = original(prepared)
            self._revoke_mcp()
            reached.append(True)
            return snapshot

        with (
            patch(test_live_owner._PRESENTER, return_value=True),
            patch.object(
                test_live_owner.owners, "capture_function_tool_initial_authority", revoked
            ),
        ):
            result = self.owner.present_and_consume()
        self.assertEqual(reached, [True])
        self.assertEqual(result.state.value, "denied")
        self.assertEqual(result.challenge.state.value, "invalidated")
        self.assertIsNone(result.custody)
        self.assert_no_execution()
