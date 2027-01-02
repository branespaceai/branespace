from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.preparation.initial import authority_selection
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from tests.unit.app.services.agent_tools.test_bound_invocations import _prepared


class SequentialAuthoritySelectionPreparationTests(unittest.TestCase):
    def test_native_tool_selector_requires_exact_provider_plugin_and_model(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        binding = prepared.binding.payload
        exact = (
            binding["provider_id"],
            binding["provider_plugin_id"],
            binding["model_id"],
        )
        with patch.object(
            authority_selection,
            "prepare_sequential_native_tool",
            return_value=prepared,
        ):
            resolved = authority_selection._prepare_optional_tool(
                selection=exact,
                capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                app_home=Path("/tmp"),
                roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
            )
            self.assertIs(resolved, prepared)

            for drifted in (
                ("other.provider", exact[1], exact[2]),
                (exact[0], "other.plugin", exact[2]),
                (exact[0], exact[1], "other-model"),
            ):
                with (
                    self.subTest(selection=drifted),
                    self.assertRaises(ValueError),
                ):
                    authority_selection._prepare_optional_tool(
                        selection=drifted,
                        capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                        app_home=Path("/tmp"),
                        roots=(),
                        mounted_runtime=object.__new__(MountedPluginRuntime),
                    )

        with (
            patch.object(
                authority_selection,
                "prepare_sequential_native_tool",
                return_value=None,
            ),
            self.assertRaises(ValueError),
        ):
            authority_selection._prepare_optional_tool(
                selection=exact,
                capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                app_home=Path("/tmp"),
                roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
            )


class ScopedGrantSetCompositionTests(unittest.TestCase):
    def setUp(self):
        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrantRecord,
            scoped_authority_scope_digest,
        )

        scope = {"provider_id": "fixture.model"}
        self.records = tuple(
            ScopedPermissionGrantRecord(
                caller_plugin_id="fixture.agent",
                capability_name=capability,
                risk_class="high",
                authority_scope_schema_id="fixture.scope.v1",
                authority_scope=scope,
                authority_scope_digest=scoped_authority_scope_digest(scope),
                granted_by="fixture.operator",
                granted_at="2026-01-01T00:00:00.000Z",
            )
            for capability in ("model.infer", "fixture.invoke")
        )
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "0" * 64)
        self.initial = CoreHistoryAdmission(identity, identity.history_id)
        self.grants = tuple(record.to_grant() for record in self.records)
        self.values = tuple((record, index + 1) for index, record in enumerate(self.records))

    def test_provider_without_set_reader_keeps_exact_single_key_dispatch(self):
        from dataclasses import asdict

        from branespace.app.services.agents.tools.authority.grants import read_current_grant_set

        reader = Mock(side_effect=self.values)
        provider = SimpleNamespace(get_current_with_event_revision=reader)
        self.assertEqual(read_current_grant_set(provider, self.grants), self.values)
        self.assertEqual(
            [call.kwargs for call in reader.call_args_list], [asdict(key) for key in self.grants]
        )

    def test_overlapping_authorities_share_one_read_and_preserve_caller_order(self):
        from branespace.app.services.agents.runs.core.authority_commands import (
            read_current_scoped_grants,
        )

        provider = SimpleNamespace(
            get_current_set_with_event_revisions=Mock(return_value=self.values)
        )
        requested = (*self.grants, self.grants[0])
        self.assertEqual(
            read_current_scoped_grants(provider, requested, self.initial),
            (*self.records, self.records[0]),
        )
        provider.get_current_set_with_event_revisions.assert_called_once_with(grants=self.grants)
        provider.get_current_set_with_event_revisions.return_value = ((None, None), self.values[1])
        self.assertEqual(
            read_current_scoped_grants(provider, requested, self.initial),
            (None, self.records[1], None),
        )
        self.assertEqual(provider.get_current_set_with_event_revisions.call_count, 2)

    def _restored_history(self):
        return CoreHistoryAdmission(
            self.initial.identity,
            str(uuid4()),
            transition_event_id=str(uuid4()),
            transition_sequence=2,
            transition_digest="1" * 64,
            cutover_iat=1,
            anchor_id=str(uuid4()),
            anchor_digest="2" * 64,
        )

    def test_restored_set_scalar_and_closed_authority_keep_only_new_occurrences(self):
        from branespace.app.services.agents.runs.core.authority_commands import (
            read_current_scoped_grants,
        )
        from branespace.app.services.agents.tools.authority.grants import read_current_grant_set
        from branespace.app.services.governance.permissions.storage import effective_runtime_grants
        from branespace.kernel.ports.governance.authority_storage import RuntimeScopedGrantFacts

        history = self._restored_history()
        states = (self.values[0], (self.records[1], 3))
        provider = SimpleNamespace(get_current_set_with_event_revisions=Mock(return_value=states))
        scalar = SimpleNamespace(get_current_with_event_revision=Mock(side_effect=states))
        requested = (*self.grants, self.grants[0])
        for store in (provider, scalar):
            self.assertEqual(
                read_current_scoped_grants(store, requested, history), (None, self.records[1], None)
            )
        self.assertEqual(read_current_grant_set(provider, self.grants), states)
        closed = SimpleNamespace(
            request=SimpleNamespace(history=history),
            scoped_grants=tuple(
                RuntimeScopedGrantFacts(record.to_grant(), record, revision)
                for record, revision in states
            ),
        )
        self.assertEqual(effective_runtime_grants(closed), (None, self.records[1]))
        self.assertIs(closed.scoped_grants[0].record, self.records[0])

    def test_tool_checks_require_an_occurrence_after_the_history_transition(self):
        from dataclasses import replace

        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
            FunctionToolSessionUnavailable,
        )
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolAdmissionError,
            FunctionToolRunAdmission,
        )
        from branespace.app.services.agents.tools.authority.admission_facts import (
            require_grant_facts,
        )
        from branespace.app.services.agents.tools.authority.execution_facts import (
            FunctionToolGrantFacts,
        )
        from branespace.app.services.agents.tools.authority.grants import require_grant_set
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.ports.tools.currentness import (
            FunctionToolGrantFacts as ObservedGrant,
        )

        row = self.records[0]
        context = replace(row, authority_scope_schema_id="fixture.context.v1")
        caller, capability, risk = row.caller_plugin_id, row.capability_name, row.risk_class
        scope = FunctionToolGrantFacts(
            row.authority_scope_schema_id,
            row.authority_scope_digest,
            canonical_json_bytes(row.authority_scope),
        )
        expected = SimpleNamespace(
            caller_plugin_id=caller,
            model_scope=scope,
            context_scope=scope._replace(schema_id=context.authority_scope_schema_id),
        )
        restored = CoreHistoryAdmission(
            self.initial.identity,
            str(uuid4()),
            str(uuid4()),
            2,
            "1" * 64,
            1,
            str(uuid4()),
            "2" * 64,
        )
        gate = object.__new__(FunctionToolRunAdmission)
        gate._execution_facts = expected
        live = object.__new__(FunctionToolRunCurrentness)
        live._execution_facts = expected
        authority = SimpleNamespace(payload=row.authority_scope)
        for history, revision, valid in (
            (self.initial, 1, True),
            (restored, 1, False),
            (restored, 2, False),
            (restored, 3, True),
        ):
            state = (row, revision)
            gate._history = history
            live._selected = SimpleNamespace(
                storage=SimpleNamespace(history=history, require_phase=Mock())
            )
            store = SimpleNamespace(
                get_current_with_event_revision=Mock(return_value=state),
                get_current_set_with_event_revisions=Mock(return_value=(state, (context, 3))),
            )
            phase = SimpleNamespace(session=SimpleNamespace(scoped_permissions=store))
            observed = SimpleNamespace(
                history=history, grants=(ObservedGrant(row.to_grant(), *state),)
            )
            requirements = ((capability, risk, scope), (capability, risk, expected.context_scope))
            for check, args in (
                (gate._require_grant_facts, (phase, capability, risk, scope)),
                (require_grant_set, (gate, phase, requirements)),
                (require_grant_facts, (observed, caller, capability, risk, *scope)),
            ):
                with self.subTest(check=check.__name__, valid=valid, revision=revision):
                    if valid:
                        check(*args)
                    else:
                        with self.assertRaisesRegex(
                            FunctionToolAdmissionError, "tool_scoped_grant_required"
                        ):
                            check(*args)
            for check, args, kwargs in (
                (live._require_model_grants, (), {}),
                (live._require_exact_grant, (capability, risk, authority), {"_current": state}),
            ):
                with self.subTest(check=check.__name__, valid=valid, revision=revision):
                    if valid:
                        check(*args, phase=phase, **kwargs)
                    else:
                        with self.assertRaisesRegex(
                            FunctionToolSessionUnavailable, "function_tool_session_grant_changed"
                        ):
                            check(*args, phase=phase, **kwargs)
            self.assertIs(observed.grants[0].record, row)

    def test_substituted_policy_checker_is_called_at_the_original_points(self):
        from branespace.app.services.agents.tools.authority.grants import require_grant_set

        checker = Mock()
        owner = SimpleNamespace(_require_grant_facts=checker)
        phase, facts = object(), object()
        requirements = (("model.infer", "high", facts), ("fixture.invoke", "high", facts))
        require_grant_set(owner, phase, requirements)
        self.assertEqual(
            [call.args for call in checker.call_args_list], [(phase, *row) for row in requirements]
        )

    def test_tool_profile_review_distinguishes_saved_approvals_from_current_access(self):
        from dataclasses import replace

        from branespace.app.services.agents.sequential_presets.function_tool_grant_storage import (
            _review_status,
        )
        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrantStatus,
        )

        history = self._restored_history()
        record = self.records[0]
        revoked = replace(
            record, status=ScopedPermissionGrantStatus.REVOKED, revoked_at=record.granted_at
        )
        self.assertEqual(_review_status(self.initial, record, 1), "active")
        self.assertEqual(_review_status(history, record, 1), "historical")
        self.assertEqual(_review_status(history, record, 2), "historical")
        self.assertEqual(_review_status(history, record, 3), "active")
        self.assertEqual(_review_status(history, revoked, 1), "revoked")
        self.assertEqual(_review_status(history, None, None), "missing")

    def test_restored_profile_grants_require_explicit_revoke_before_batch_approval(self):
        from branespace.app.services.agents.sequential_presets.function_tool_authority import (
            FunctionToolAuthorityConflict,
            FunctionToolProfileAuthority,
        )

        owner = object.__new__(FunctionToolProfileAuthority)
        owner._history = self._restored_history()
        saved = SimpleNamespace(view=SimpleNamespace(grant_revision=2))
        missing = SimpleNamespace(view=SimpleNamespace(grant_revision=None))
        prior = (self.records[0], 2)
        with self.assertRaises(FunctionToolAuthorityConflict):
            owner._require_revisions("authorize_all", {}, (missing, saved), ((None, None), prior))
        owner._require_revisions("revoke", {"expected_grant_revision": 2}, (saved,), (prior,))
        with self.assertRaises(FunctionToolAuthorityConflict):
            owner._require_revisions("revoke", {"expected_grant_revision": 1}, (saved,), (prior,))
        current = SimpleNamespace(view=SimpleNamespace(grant_revision=3))
        owner._require_revisions(
            "authorize_all", {}, (missing, current), ((None, None), (self.records[0], 3))
        )

    def test_profile_review_keeps_duplicate_and_legacy_scalar_dispatch(self):
        from dataclasses import asdict

        from branespace.app.services.agents.sequential_presets.function_tool_authority import (
            FunctionToolProfileAuthority,
        )

        owner = object.__new__(FunctionToolProfileAuthority)
        requirement = SimpleNamespace(
            request=SimpleNamespace(
                grant=self.grants[0],
                authority_scope=self.records[0].authority_scope,
            )
        )
        scalar = Mock(return_value=self.values[0])
        store = SimpleNamespace(get_current_with_event_revision=scalar)
        self.assertEqual(owner._read_states(store, (requirement,)), (self.values[0],))
        store.get_current_set_with_event_revisions = Mock(
            side_effect=AssertionError("duplicate set")
        )
        self.assertEqual(
            owner._read_states(store, (requirement, requirement)), (self.values[0],) * 2
        )
        self.assertEqual(
            [call.kwargs for call in scalar.call_args_list], [asdict(self.grants[0])] * 3
        )
        store.get_current_set_with_event_revisions.assert_not_called()


if __name__ == "__main__":
    unittest.main()
