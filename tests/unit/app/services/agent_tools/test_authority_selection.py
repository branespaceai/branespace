from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.sequential.preparation.initial import authority_selection
from branespace.app.services.agents.runs.sequential.preparation.initial.authority_selection import (
    SequentialAgentRunAuthoritySelectionUnavailable,
    prepare_sequential_agent_run_authority_selection,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from tests.unit.app.services.agent_tools.test_bound_invocations import _prepared


class SequentialAuthoritySelectionPreparationTests(unittest.TestCase):
    def test_missing_or_inactive_v2_worker_profile_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = object.__new__(MountedPluginRuntime)
            with (
                patch.object(
                    authority_selection,
                    "_sequential_exact_host_loading_result",
                    return_value=PluginRuntimeLoadingResult.empty(),
                ),
                patch.object(
                    authority_selection,
                    "_exact_worker_facet",
                    side_effect=LookupError("worker is inactive"),
                ),
                self.assertRaises(SequentialAgentRunAuthoritySelectionUnavailable),
            ):
                prepare_sequential_agent_run_authority_selection(
                    home=root,
                    plugin_source_roots=(root,),
                    mounted_runtime=runtime,
                    agent_provider_id="fixture.agent",
                    model_provider_id="fixture.model",
                    model_id="fixture:model",
                    execution_profile=(
                        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
                    ),
                    memory_selection=None,
                    image_generation_selection=None,
                    web_search_selection=None,
                )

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

    def test_optional_set_reader_cannot_omit_reorder_or_invent_revisions(self):
        from dataclasses import replace

        from branespace.app.services.agents.tools.authority.grants import read_current_grant_set
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

        provider = SimpleNamespace(
            get_current_set_with_event_revisions=Mock(return_value=self.values)
        )
        self.assertEqual(read_current_grant_set(provider, self.grants), self.values)
        provider.get_current_set_with_event_revisions.assert_called_once_with(grants=self.grants)
        # Revocation is a valid raw fact. The authority owner decides denial.
        revoked = replace(
            self.records[0],
            status="revoked",
            revoked_by="fixture.operator",
            revoked_at="2026-01-01T00:01:00.000Z",
        )
        current = ((revoked, 3), (None, None))
        provider.get_current_set_with_event_revisions.return_value = current
        self.assertEqual(read_current_grant_set(provider, self.grants), current)
        for invalid in (
            self.values[:1],
            self.values[::-1],
            list(self.values),
            ((None, 1), self.values[1]),
            ((self.records[0], True), self.values[1]),
        ):
            provider.get_current_set_with_event_revisions.return_value = invalid
            with (
                self.subTest(result=type(invalid).__name__),
                self.assertRaises(ScopedPermissionGrantReadError),
            ):
                read_current_grant_set(provider, self.grants)

    def test_overlapping_authorities_share_one_read_and_preserve_caller_order(self):
        from branespace.app.services.agents.runs.core.authority_commands import (
            read_current_scoped_grants,
        )

        provider = SimpleNamespace(
            get_current_set_with_event_revisions=Mock(return_value=self.values)
        )
        requested = (*self.grants, self.grants[0])
        self.assertEqual(
            read_current_scoped_grants(provider, requested), (*self.records, self.records[0])
        )
        provider.get_current_set_with_event_revisions.assert_called_once_with(grants=self.grants)
        provider.get_current_set_with_event_revisions.return_value = ((None, None), self.values[1])
        self.assertEqual(
            read_current_scoped_grants(provider, requested), (None, self.records[1], None)
        )
        self.assertEqual(provider.get_current_set_with_event_revisions.call_count, 2)

    def test_routing_set_keeps_scope_comparison_and_fresh_authority_reads(self):
        from branespace.app.services.agents.routing_profiles.authority import routing_grant_states
        from branespace.app.services.agents.routing_profiles.errors import RoutingProfileUnavailable

        requests = tuple(
            (
                "routing",
                SimpleNamespace(grant=grant, authority_scope=record.authority_scope),
                "fixture.model",
                "local_process",
            )
            for grant, record in zip(self.grants, self.records, strict=True)
        )
        provider = SimpleNamespace(
            get_current_set_with_event_revisions=Mock(return_value=self.values)
        )
        self.assertEqual(routing_grant_states(provider, requests), self.values)
        provider.get_current_set_with_event_revisions.assert_called_once_with(grants=self.grants)
        requests[0][1].authority_scope = {"provider_id": "another.model"}
        with self.assertRaises(RoutingProfileUnavailable):
            routing_grant_states(provider, requests)
        self.assertEqual(provider.get_current_set_with_event_revisions.call_count, 2)

    def test_consumption_grant_set_keeps_revocation_and_invalidation_code(self):
        from dataclasses import replace

        from branespace.app.services.agents.runs.sequential.preparation.session import (
            challenge_initialization as consumption,
        )

        provider = SimpleNamespace(get_projection_set=Mock(return_value=self.records))
        self.assertEqual(consumption._read_consumption_grants(provider, self.grants), self.records)
        provider.get_projection_set.assert_called_once_with(grants=self.grants)
        code = consumption.SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
        expectation = consumption._SequentialConsumptionGrantExpectation(
            grant=self.grants[0],
            authority_scope=self.records[0].authority_scope,
            invalidation_code=code,
        )
        revoked = replace(
            self.records[0],
            status="revoked",
            revoked_by="fixture.operator",
            revoked_at="2026-01-01T00:01:00.000Z",
        )
        provider.get_projection_set.return_value = (revoked, self.records[1])
        current = consumption._read_consumption_grants(provider, self.grants)
        with self.assertRaises(consumption._SequentialConsumptionAuthorityDrift) as failure:
            consumption._capture_grant_snapshot(record=current[0], expectation=expectation)
        self.assertEqual(failure.exception.invalidation_code, code)
        self.assertEqual(provider.get_projection_set.call_count, 2)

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

    def test_profile_review_reads_a_fresh_grant_set_at_each_observation(self):
        from dataclasses import replace

        from branespace.app.services.agents.sequential_presets.function_tool_authority import (
            FunctionToolProfileAuthority,
        )

        owner = object.__new__(FunctionToolProfileAuthority)
        requirements = tuple(
            SimpleNamespace(
                request=SimpleNamespace(
                    grant=grant,
                    authority_scope=record.authority_scope,
                )
            )
            for grant, record in zip(self.grants, self.records, strict=True)
        )
        single = Mock(side_effect=self.values)
        acquire = Mock(return_value=self.values)
        store = SimpleNamespace(
            get_current_with_event_revision=single, get_current_set_with_event_revisions=acquire
        )
        self.assertEqual(owner._read_states(store, requirements), self.values)
        acquire.assert_called_once_with(grants=self.grants)
        single.assert_not_called()
        revoked = replace(
            self.records[0],
            status="revoked",
            revoked_by="fixture.operator",
            revoked_at="2026-01-01T00:01:00.000Z",
        )
        changed = ((revoked, 3), self.values[1])
        acquire.return_value = changed
        self.assertEqual(owner._read_states(store, requirements), changed)
        self.assertEqual(acquire.call_count, 2)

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

    def test_profile_review_still_rejects_a_different_authority_payload(self):
        from branespace.app.services.agents.sequential_presets.function_tool_authority import (
            FunctionToolAuthorityUnavailable,
            FunctionToolProfileAuthority,
        )

        owner = object.__new__(FunctionToolProfileAuthority)
        requirement = SimpleNamespace(
            request=SimpleNamespace(
                grant=self.grants[0],
                authority_scope={"provider_id": "different.model"},
            )
        )
        store = SimpleNamespace(
            get_current_set_with_event_revisions=Mock(return_value=(self.values[0],))
        )
        with self.assertRaisesRegex(FunctionToolAuthorityUnavailable, "tool_profile_grant_invalid"):
            owner._read_states(store, (requirement,))


if __name__ == "__main__":
    unittest.main()
