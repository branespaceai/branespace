"""Real catalog and Profile preparation feed an atomic, selector-only grant review."""

from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sequential_presets import function_tool_grant_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesUnavailable,
    prepare_function_tool_cli_roles,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.data_layer.sqlite.governance.permissions import scoped_store as scoped
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)


class RemoteFunctionToolAuthorityTests(unittest.TestCase):
    def setUp(self, *, with_memory=False, tool_names=("first", "second")):
        remote_fixture.RemoteFunctionToolPreparationTests.setUp(
            self, remote_only=True, with_memory=with_memory, tool_names=tool_names
        )
        self.profile = prepare_function_tool_profile(
            **remote_fixture.RemoteFunctionToolPreparationTests.arguments(self)
        )
        memory = None
        if with_memory:
            self.grant_roles_lifetime = self.enterContext(ExitStack())
            roles = self.grant_roles_lifetime.enter_context(
                prepare_function_tool_cli_roles(**self.role_selectors())
            )
            self.profile, self.computer, memory = roles.profile, roles.computer, roles.memory
        else:
            self.computer = profile_fixture.FunctionToolProfilePreparationTests.computer(
                self, self.harness
            )
        self.clock = 100.0
        self.grants = FunctionToolProfileAuthority(
            profile=self.profile,
            computer=self.computer,
            memory=memory,
            monotonic=lambda: self.clock,
        )
        self.addCleanup(self.grants.close)

    def authorize(self, inspection, **overrides):
        arguments = (
            dict(
                grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
                expected_preset_revision=inspection.preset_revision,
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            )
            | overrides
        )
        return self.grants.authorize_all(**arguments)

    def states(self, inspection):
        return tuple(
            scoped.SQLiteScopedPermissionGrantStore(
                self.harness.connection
            ).get_current_with_event_revision(**asdict(item.grant))
            for item in inspection.requirements
        )

    def revoke(self, inspection, requirement, **overrides):
        return self.grants.revoke(
            **(
                dict(
                    requirement_id=requirement.requirement_id,
                    expected_preset_revision=inspection.preset_revision,
                    expected_grant_revision=requirement.grant_revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.cli",
                )
                | overrides
            )
        )

    def kernel_revoke(self, requirement):
        return ScopedPermissionGrantService(
            grants=scoped.SQLiteScopedPermissionGrantStore(self.harness.connection),
            events=self.harness.events,
            transactions=self.harness.transactions,
        ).revoke(**asdict(requirement.grant), actor_id="local.node.operator")

    def role_selectors(self, **changes):
        return (
            dict(
                home=self.profile.home,
                plugin_source_roots=self.profile.source_roots,
                mounted_runtime=self.profile.mounted_runtime,
                preset_id=self.profile.record.preset_id,
                expected_revision=self.profile.record.revision,
                remote_catalog=self.catalog,
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
            | changes
        )

    def test_role_preparation_matches_granted_policy_across_fresh_computer_custody(self):
        before = self.harness.events.list_events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Role preparation performed DNS")
        ):
            with prepare_function_tool_cli_roles(**self.role_selectors()) as roles:
                roles.require_current()
                self.assertEqual(roles.binding, self.grants._binding)
                self.assertNotEqual(
                    roles.computer._challenge_token_for_currentness(),
                    self.computer._challenge_token_for_currentness(),
                )
                self.assertEqual(self.harness.events.list_events(), before)
                self.authorize(self.grants.inspect())
                authority = FunctionToolProfileAuthority(
                    profile=roles.profile, computer=roles.computer
                )
                self.addCleanup(authority.close)
                self.assertTrue(
                    all(item.grant_status == "active" for item in authority.inspect().requirements)
                )
                with (
                    ThreadPoolExecutor(max_workers=1) as pool,
                    self.assertRaises(FunctionToolRunRolesUnavailable),
                ):
                    pool.submit(roles.require_current).result()
                for operation in (lambda: pickle.dumps(roles), lambda: copy.copy(roles)):
                    with self.assertRaises(TypeError):
                        operation()
            with self.assertRaises(FunctionToolRunRolesUnavailable):
                roles.require_current()
            with self.assertRaises(FunctionToolAuthorityUnavailable):
                authority.inspect()
            # A different computer policy gets a distinct context grant; the
            # model/tools permission never stands in for complete Run authority.
            with prepare_function_tool_cli_roles(
                **self.role_selectors(computer_allowance=2)
            ) as changed:
                self.assertNotEqual(changed.binding.digest, self.grants._binding.digest)
                authority = FunctionToolProfileAuthority(
                    profile=changed.profile, computer=changed.computer
                )
                self.addCleanup(authority.close)
                statuses = {
                    item.role: item.grant_status for item in authority.inspect().requirements
                }
                self.assertEqual(statuses["model_tools"], "active")
                self.assertEqual(statuses["conversation_context"], "missing")
            self.grants.inspect()  # Exact cleanup did not revoke the original preparation.
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())

    def test_stale_profile_blocks_new_grants_but_captured_revocation_needs_no_live_provider(self):
        inspected = self.grants.inspect()
        self.authorize(inspected)
        current = self.grants.inspect()
        profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
            self, self.harness, display_name="Changed Profile"
        )
        before = self.harness.events.list_events()
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self.authorize(current)
        self.assertEqual(self.harness.events.list_events(), before)
        self.catalog.close()
        dependents = self.grants.leaf_dependents(
            requirement_id=current.requirements[3].requirement_id
        )
        self.assertEqual(
            [item.preset_id for item in dependents.profiles], [self.profile.record.preset_id]
        )
        self.assertNotEqual(dependents.profiles[0].preset_revision, current.preset_revision)
        self.assertEqual(self.harness.events.list_events(), before)
        self.revoke(current, current.requirements[3])
        self.assertEqual(self.states(current)[3][0].status.value, "revoked")
        self.assertEqual(len(self.harness.events.list_events()), len(before) + 1)
        self.clock += 60
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self.grants.leaf_dependents(requirement_id=current.requirements[3].requirement_id)

    def test_lost_commit_acknowledgement_is_inspectable_and_same_key_never_rewrites_grants(self):
        inspected = self.grants.inspect()
        original = function_tool_grant_storage._require_cleanup
        calls = []

        def lose_ack(session):
            original(session)
            calls.append(session)
            if len(calls) == 2:
                raise OSError("private cleanup failure")

        key = str(uuid4())
        with (
            patch.object(function_tool_grant_storage, "_require_cleanup", lose_ack),
            self.assertRaisesRegex(
                FunctionToolAuthorityOutcomeUnknown,
                "tool_profile_grant_outcome_unknown",
            ),
        ):
            self.authorize(inspected, idempotency_key=key)
        states = self.states(inspected)
        self.assertTrue(all(row[0].status.value == "active" for row in states))
        before = self.harness.events.list_events()
        self.assertTrue(self.authorize(inspected, idempotency_key=key).duplicate)
        self.assertEqual(self.states(inspected), states)
        self.assertEqual(self.harness.events.list_events(), before)

    def test_origin_affinity_copy_and_foreign_selector_checks_precede_mutation(self):
        inspected = self.grants.inspect()
        before = self.harness.events.list_events()
        with patch.object(
            self.grants, "_command", side_effect=AssertionError("Denied command reached storage")
        ):
            for origin in (None, "plugin.callback", "remote.http"):
                with (
                    self.subTest(origin=origin),
                    self.assertRaisesRegex(
                        FunctionToolAuthorityUnavailable, "tool_profile_grant_command_denied"
                    ),
                ):
                    self.authorize(inspected, command_origin=origin)
                with (
                    self.subTest(origin=origin),
                    self.assertRaisesRegex(
                        FunctionToolAuthorityUnavailable, "tool_profile_grant_command_denied"
                    ),
                ):
                    self.revoke(inspected, inspected.requirements[3], command_origin=origin)
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            executor.submit(self.grants.inspect).result()
        for action in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.subTest(action=action), self.assertRaises(TypeError):
                action(self.grants)
        for overrides in (
            {"grant_requirements_snapshot_id": str(uuid4())},
            {"expected_preset_revision": "rev_" + "f" * 32},
        ):
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(FunctionToolAuthorityConflict),
            ):
                self.authorize(inspected, **overrides)
        self.assertEqual(self.harness.events.list_events(), before)
        self.assertEqual(self.states(inspected), ((None, None),) * 6)
