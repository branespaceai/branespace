"""Real catalog and Profile preparation feed an atomic, selector-only grant review."""

from __future__ import annotations

import asyncio
import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.agents.sessions.runtime.function_tool_preparation as roles_module
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sequential_presets.function_tool_grant_reviews import (
    FunctionToolGrantReviews,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesUnavailable,
    prepare_function_tool_cli_roles,
    prepare_function_tool_web_roles,
)
from branespace.app.services.agents.tools.preparation.options import _with_ordinal
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.governance.connections import remote_catalog as catalog
from branespace.data_layer.sqlite.governance.permissions import scoped_store as scoped
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_function_tool_context_egress_scope,
    sequential_function_tool_context_egress_scope_v4,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.authority.scopes import CONTEXTUAL_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)
from tests.integration.agents.function_tools.execution import test_remote as execution_fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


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

    def test_explicit_context_grant_survives_actual_runtime_remount_with_new_run_custody(self):
        reviewed = self.grants.inspect()
        self.authorize(reviewed)
        old_binding, old_record = self.grants._binding, self.profile.record
        before = self.harness.events.list_events()
        self.grants.close()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Remount performed DNS")):
            self.profile.require_current()
            asyncio.run(self.harness.mounted.stop())
            with self.assertRaises(FunctionToolProfileUnavailable):
                self.profile.require_current()
            self.catalog.close()
            self.authority.close()
            self.harness.mounted = mount_plugin_runtime(
                home=self.harness.home,
                source_roots=(self.harness.root,),
                loading_result=load_plugin_runtime_providers(
                    home=self.harness.home, plugin_source_roots=(self.harness.root,)
                ),
            )
            self.authority = RemoteCatalogAuthority(
                home=self.harness.home,
                plugin_source_roots=(self.harness.root,),
                mounted_runtime=self.harness.mounted,
            )
            self.addCleanup(self.authority.close)
            self.catalog = RemoteCatalogDiscovery(authority=self.authority)
            self.addCleanup(self.catalog.close)
            with prepare_function_tool_cli_roles(
                **self.role_selectors(
                    mounted_runtime=self.harness.mounted, remote_catalog=self.catalog
                )
            ) as roles:
                roles.require_current()
                self.assertEqual(roles.profile.record, old_record)
                self.assertNotEqual(roles.binding.digest, old_binding.digest)
                for field in ("host_generation_id", "resource_reference"):
                    self.assertNotEqual(
                        roles.binding.computer_binding[field], old_binding.computer_binding[field]
                    )
                self.assertEqual(
                    sequential_function_tool_context_egress_scope_v4(roles.binding).payload,
                    sequential_function_tool_context_egress_scope_v4(old_binding).payload,
                )
                current = FunctionToolProfileAuthority.from_prepared_roles(roles)
                self.addCleanup(current.close)
                inspected = current.inspect()
                self.assertEqual(
                    [item.grant for item in inspected.requirements],
                    [item.grant for item in reviewed.requirements],
                )
                self.assertTrue(
                    all(item.grant_status == "active" for item in inspected.requirements)
                )
            self.assertEqual(self.harness.events.list_events(), before)
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())

    def test_historical_v3_grant_never_substitutes_and_exact_revoke_preserves_v4(self):
        current = self.grants.inspect()
        self.assertEqual(current.requirements[1].role, "conversation_context")
        self.assertEqual(
            current.requirements[1].grant.authority_scope_schema_id,
            "agent.run.conversation_context_egress_authority_scope.v4",
        )
        historical_scope = sequential_function_tool_context_egress_scope(self.grants._binding)
        historical_grant = replace(
            current.requirements[1].grant,
            authority_scope_schema_id=historical_scope.schema_id,
            authority_scope_digest=historical_scope.digest,
        )
        store = scoped.SQLiteScopedPermissionGrantStore(self.harness.connection)
        service = ScopedPermissionGrantService(
            grants=store, events=self.harness.events, transactions=self.harness.transactions
        )
        service.grant(
            **asdict(historical_grant),
            authority_scope=historical_scope.payload,
            actor_id="local.node.operator",
        )
        before = self.harness.events.list_events()
        fresh = self.grants.inspect()
        self.assertEqual(fresh.requirements[1].grant_status, "missing")
        self.assertEqual(self.harness.events.list_events(), before)
        self.authorize(fresh)
        service.revoke(**asdict(historical_grant), actor_id="local.node.operator")
        self.assertEqual(
            store.get_current_with_event_revision(**asdict(historical_grant))[0].status.value,
            "revoked",
        )
        self.assertEqual(self.grants.inspect().requirements[1].grant_status, "active")
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())

    def test_web_role_preparation_requires_current_presenter_and_fences_grant_writes(self):
        origin, scope = "http://127.0.0.1:18873", f"app_home:{self.profile.home}"
        generation = self.profile.mounted_runtime.computer_resources.host_generation_id
        now = [datetime.now(UTC).replace(microsecond=0)]
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            utc_now=lambda: now[0],
        )
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        selectors = self.role_selectors() | dict(
            verified_authority_scope=scope,
            shell_origin=origin,
            presenter_registry=registry,
            presenter_session_id=session.presenter_session_id,
        )
        catalog = self.profile.mounted_runtime.computer_resources
        before = self.harness.events.list_events()
        with patch.object(
            type(catalog),
            "prepare_resource_for_challenge",
            side_effect=AssertionError("Invalid presenter reached computer preparation"),
        ) as prepare_computer:
            for change in (
                {"presenter_session_id": None},
                {"shell_origin": "http://127.0.0.1:18872"},
                {"verified_authority_scope": "app_home:/tmp/wrong-fixture"},
            ):
                with (
                    self.subTest(change=tuple(change)),
                    self.assertRaises(FunctionToolRunRolesUnavailable),
                    prepare_function_tool_web_roles(**(selectors | change)),
                ):
                    self.fail("Invalid presenter was prepared")
            prepare_computer.assert_not_called()
        with prepare_function_tool_web_roles(**selectors) as roles:
            roles.require_current()
            self.assertNotEqual(roles.binding.digest, self.grants._binding.digest)
            authority = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
            self.addCleanup(authority.close)
            reviewed = authority.inspect()
            now[0] += timedelta(days=1)
            with self.assertRaises(FunctionToolRunRolesUnavailable):
                roles.require_current()
            with self.assertRaises(FunctionToolAuthorityUnavailable):
                authority.authorize_all(
                    grant_requirements_snapshot_id=reviewed.grant_requirements_snapshot_id,
                    expected_preset_revision=reviewed.preset_revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.http",
                )
        self.assertEqual(self.harness.events.list_events(), before)
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())

    def test_role_preparation_releases_exact_custody_on_failure_and_rejects_invalid_policy(self):
        catalog = self.profile.mounted_runtime.computer_resources
        before = set(catalog._preparations)
        events = self.harness.events.list_events()
        with (
            patch.object(
                roles_module,
                "prepare_sequential_run_computer_resource",
                side_effect=RuntimeError("private setup failure"),
            ),
            self.assertRaisesRegex(
                FunctionToolRunRolesUnavailable, "^function_tool_run_roles_unavailable$"
            ),
            prepare_function_tool_cli_roles(**self.role_selectors()),
        ):
            self.fail("Failed policy preparation succeeded")
        self.assertEqual(set(catalog._preparations), before)
        for changes in (
            {"computer_allowance": True},
            {"predicate_count": 0},
            {"delegation_lifetime_seconds": 3601},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaises(FunctionToolRunRolesUnavailable),
                prepare_function_tool_cli_roles(**self.role_selectors(**changes)),
            ):
                self.fail("Invalid policy was prepared")
        with (
            self.assertRaisesRegex(RuntimeError, "caller failure"),
            prepare_function_tool_cli_roles(**self.role_selectors()) as roles,
        ):
            raise RuntimeError("caller failure")
        self.assertEqual(set(catalog._preparations), before)
        with self.assertRaises(FunctionToolRunRolesUnavailable):
            roles.require_current()
        self.assertEqual(self.harness.events.list_events(), events)
        self.grants.inspect()

    def test_hosted_grant_review_releases_preparation_before_reply_and_expires_metadata(self):
        origin, scope = "http://127.0.0.1:18873", f"app_home:{self.profile.home}"
        generation = self.profile.mounted_runtime.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        clock = [100.0]
        service = FunctionToolGrantReviews(
            home=self.profile.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            remote_catalog=self.catalog,
            presenter_registry=registry,
            shell_origin=origin,
            monotonic=lambda: clock[0],
        )
        self.addCleanup(service.close)
        surface = dict(
            authority_scope=scope,
            shell_origin=origin,
            presenter_session_id=session.presenter_session_id,
        )
        selection = dict(
            preset_id=self.profile.record.preset_id,
            expected_revision=self.profile.record.revision,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        )
        resources = self.profile.mounted_runtime.computer_resources
        before = set(resources._preparations)
        events = self.harness.events.list_events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Grant endpoint performed DNS")
        ):
            review = service.inspect(**surface, **selection)
            self.assertEqual(set(resources._preparations), before)
            self.assertEqual(review.computer_allowance, 1)
            self.assertEqual(review.predicate_count, 1)
            self.assertEqual(review.computer_approval_class, "per_operation")
            self.assertEqual(
                review.computer_resource_reference, self.profile.computer_resource_reference
            )
            self.assertNotEqual(review.inspection.binding_digest, self.grants._binding.digest)
            self.assertEqual(self.harness.events.list_events(), events)
            command = dict(
                preset_id=selection["preset_id"],
                grant_requirements_snapshot_id=review.inspection.grant_requirements_snapshot_id,
                expected_preset_revision=selection["expected_revision"],
                idempotency_key=str(uuid4()),
            )
            for changed_surface in (
                surface | {"shell_origin": None},
                surface | {"presenter_session_id": str(uuid4())},
            ):
                with self.assertRaises(FunctionToolAuthorityUnavailable):
                    service.authorize_all(**changed_surface, **command)
            granted = service.authorize_all(**surface, **command)
            self.assertFalse(granted.duplicate)
            self.assertEqual(set(resources._preparations), before)
            events = self.harness.events.list_events()
            self.assertTrue(service.authorize_all(**surface, **command).duplicate)
            self.assertEqual(self.harness.events.list_events(), events)
            current = service.inspect(**surface, **selection).inspection
            self.assertTrue(all(item.grant_status == "active" for item in current.requirements))
            self.assertEqual(set(resources._preparations), before)
            leaf = next(item for item in current.requirements if item.role == "leaf_effect")
            result = service.revoke(
                **surface,
                preset_id=current.preset_id,
                requirement_id=leaf.requirement_id,
                expected_preset_revision=current.preset_revision,
                expected_grant_revision=leaf.grant_revision,
                idempotency_key=str(uuid4()),
            )
            self.assertFalse(result.duplicate)
            # Idle expiry drops detached review metadata; computer preparation
            # was already released before each reply.
            released = Event()
            original_expire = service._expire

            def expire():
                original_expire()
                if not service._reviews:
                    released.set()

            with patch.object(service, "_expire", expire):
                clock[0] += 61
                self.assertTrue(released.wait(2), "Idle review metadata did not expire")
            service.close()
            self.assertEqual(set(resources._preparations), before)
            with self.assertRaises(FunctionToolAuthorityUnavailable):
                service.inspect(**surface, **selection)
        self.grants.inspect()
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())

    def test_captured_role_review_rechecks_remote_recipient_before_publication(self):
        with (
            prepare_function_tool_cli_roles(**self.role_selectors()) as roles,
            patch("socket.getaddrinfo", side_effect=AssertionError("Review attempted DNS")),
        ):
            authority = FunctionToolProfileAuthority.from_prepared_roles(roles)
            self.addCleanup(authority.close)
            before = self.harness.events.list_events()
            with (
                patch.object(
                    catalog.SQLiteCatalogOperationStore,
                    "_require_recipient",
                    side_effect=ValueError("Recipient acceptance invalidated"),
                ) as recipient,
                self.assertRaises(FunctionToolAuthorityUnavailable),
            ):
                authority.inspect()
            recipient.assert_called()
            self.assertEqual(authority._snapshots, {})
            self.assertEqual(self.harness.events.list_events(), before)
            # A canonical endpoint change after capture likewise invalidates the
            # saved recipient; reusing metadata never authorizes its replacement.
            update_connection(
                home=self.profile.home,
                plugin_source_roots=self.profile.source_roots,
                connection_id=self.connection.connection_id,
                display_name="Changed recipient",
                settings={"endpoint": "https://mcp.example/changed"},
                secret_refs={},
                command_origin="local.cli",
            )
            changed = self.harness.events.list_events()
            self.assertGreater(len(changed), len(before))
            with self.assertRaises(FunctionToolAuthorityUnavailable):
                authority.inspect()
            self.assertEqual(authority._snapshots, {})
            self.assertEqual(self.harness.events.list_events(), changed)
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())

    def test_exact_complete_grant_set_persists_without_running_tools_or_model(self):
        before = self.harness.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Grant review performed DNS")):
            inspected = self.grants.inspect()
            self.assertEqual(
                [item.role for item in inspected.requirements],
                [
                    "model_tools",
                    "conversation_context",
                    "agent_use",
                    "leaf_effect",
                    "agent_use",
                    "leaf_effect",
                ],
            )
            binding = self.profile.bind_memory_disabled(computer=self.computer)
            self.assertEqual(inspected.binding_digest, binding.digest)
            self.assertEqual(
                inspected.requirements[1].grant.authority_scope_digest,
                sequential_function_tool_context_egress_scope_v4(binding).digest,
            )
            self.assertEqual(
                [item.grant_status for item in inspected.requirements], ["missing"] * 6
            )
            self.assertEqual(self.states(inspected), ((None, None),) * 6)
            self.assertEqual(self.harness.events.list_events(), before)
            key = str(uuid4())
            result = self.authorize(inspected, idempotency_key=key)
            self.assertFalse(result.duplicate)
            states = self.states(inspected)
            self.assertTrue(
                all(record.status.value == "active" and revision > 0 for record, revision in states)
            )
            events = self.harness.events.list_events()[len(before) :]
            self.assertEqual(
                [event.event_type for event in events], ["kernel.permission.scoped_granted"] * 6
            )
            duplicate = self.authorize(inspected, idempotency_key=key)
            self.assertTrue(duplicate.duplicate)
            self.assertEqual(self.states(inspected), states)
            self.assertEqual(len(self.harness.events.list_events()), len(before) + 6)
            for requirement in inspected.requirements[2:]:
                self.assertEqual(requirement.grant.risk_class, RiskClass.CRITICAL)
                self.assertEqual(requirement.destination, "https://mcp.example/endpoint")
                self.assertEqual(requirement.effect_class, "unclassified_external")
                self.assertEqual(requirement.operation_approval_class, "per_operation")
                self.assertEqual(requirement.revocation_scope, "all_exact_grant_dependents")
            self.assertFalse(self.harness.computer_calls.exists())

    def test_failed_third_grant_rolls_back_every_grant_event_and_command_reservation(self):
        inspected = self.grants.inspect()
        before = self.harness.events.list_events()
        original = ScopedPermissionGrantService._grant_in_current_transaction
        attempts = []

        def fail_third(service, *, request, actor_id):
            attempts.append(request)
            if len(attempts) == 3 and failure == "missing_write":
                return None
            result = original(service, request=request, actor_id=actor_id)
            if len(attempts) == 3 and failure == "exception":
                raise RuntimeError("private fault detail")
            return result

        key = str(uuid4())
        for failure, expected_attempts in (("exception", 3), ("missing_write", 6)):
            attempts.clear()
            with (
                self.subTest(failure=failure),
                patch.object(
                    ScopedPermissionGrantService, "_grant_in_current_transaction", fail_third
                ),
                self.assertRaises(FunctionToolAuthorityUnavailable),
            ):
                self.authorize(inspected, idempotency_key=key)
            self.assertEqual(len(attempts), expected_attempts)
            self.assertEqual(self.states(inspected), ((None, None),) * 6)
            self.assertEqual(self.harness.events.list_events(), before)
        self.assertFalse(self.authorize(inspected, idempotency_key=key).duplicate)

    def test_grant_revision_cycle_requires_a_new_complete_review(self):
        inspected = self.grants.inspect()
        self.authorize(inspected)
        current = self.grants.inspect()
        leaf = current.requirements[3]
        self.kernel_revoke(leaf)
        exact = self.grants._snapshots[current.grant_requirements_snapshot_id].requirements[3]
        ScopedPermissionGrantService(
            grants=scoped.SQLiteScopedPermissionGrantStore(self.harness.connection),
            events=self.harness.events,
            transactions=self.harness.transactions,
        ).grant(
            **asdict(leaf.grant),
            authority_scope=exact.request.authority_scope,
            actor_id="local.node.operator",
        )
        self.assertEqual(self.states(current)[3][0].status.value, "active")
        self.assertNotEqual(self.states(current)[3][1], leaf.grant_revision)
        before = self.harness.events.list_events()
        with self.assertRaisesRegex(
            FunctionToolAuthorityConflict, "tool_profile_grant_revision_conflict"
        ):
            self.authorize(current)
        self.assertEqual(self.harness.events.list_events(), before)
        fresh = self.grants.inspect()
        self.authorize(fresh)
        self.assertEqual(self.harness.events.list_events(), before)

    def test_shared_exact_leaf_revocation_does_not_replay_an_old_authorization(self):
        inspected = self.grants.inspect()
        key = str(uuid4())
        self.authorize(inspected, idempotency_key=key)
        clone = self.harness.preset_service.create(
            preset_id="preset_" + uuid4().hex,
            document=self.profile.record.document,
            timestamp="2026-09-06T12:02:00.000Z",
            command_origin="local.cli",
            actor_id="local.node.operator",
        ).record
        other_profile = prepare_function_tool_profile(
            home=self.profile.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            preset_id=clone.preset_id,
            expected_revision=clone.revision,
            remote_catalog=self.catalog,
        )
        other = FunctionToolProfileAuthority(profile=other_profile, computer=self.computer)
        self.addCleanup(other.close)
        other_inspection = other.inspect()
        self.assertNotEqual(inspected.preset_id, other_inspection.preset_id)
        self.assertEqual(
            [item.grant for item in inspected.requirements],
            [item.grant for item in other_inspection.requirements],
        )
        current = self.grants.inspect()
        leaf = current.requirements[3]
        # Same-looking metadata does not make another caller or another tool
        # dependent on this exact permission key. The first page is a miss.
        for preset_id, document in (
            (
                "preset_" + "0" * 32,
                replace(
                    self.profile.record.document,
                    agent_provider_plugin_id="ai.branespace.fixture.another_engine",
                ),
            ),
            (
                "preset_" + "1" * 32,
                replace(
                    self.profile.record.document,
                    function_tool_bindings=SavedToolBindingSet(
                        (
                            _with_ordinal(
                                self.profile.record.document.function_tool_bindings.bindings[1], 1
                            ),
                        )
                    ),
                ),
            ),
        ):
            self.harness.preset_service.create(
                preset_id=preset_id,
                document=document,
                timestamp="2026-09-06T12:03:00.000Z",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
        before = self.harness.events.list_events()
        dependents, cursor = [], None
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("Dependency read performed DNS")
        ):
            for index in range(8):
                page = self.grants.leaf_dependents(
                    requirement_id=leaf.requirement_id,
                    limit=1,
                    after_preset_id=cursor,
                )
                self.assertEqual(page.grant, leaf.grant)
                self.assertEqual(page.coverage, "active_saved_function_tool_profiles")
                self.assertTrue(page.other_paths_may_depend)
                self.assertEqual(page.examined_profile_count, 1)
                if index == 0:
                    self.assertEqual(page.profiles, ())
                    self.assertEqual(page.next_after_preset_id, "preset_" + "0" * 32)
                dependents.extend(page.profiles)
                if page.next_after_preset_id is None:
                    break
                self.assertNotEqual(page.next_after_preset_id, cursor)
                cursor = page.next_after_preset_id
            else:
                self.fail("Dependency pages did not terminate.")
        self.assertEqual(
            {item.preset_id for item in dependents},
            {inspected.preset_id, clone.preset_id},
        )
        for dependent in dependents:
            self.assertEqual(
                [item.binding_id for item in dependent.selections], [leaf.tool_binding_id]
            )
        self.assertEqual(self.harness.events.list_events(), before)
        for options in (
            {"requirement_id": current.requirements[0].requirement_id},
            {"requirement_id": str(uuid4())},
            {"requirement_id": leaf.requirement_id, "limit": True},
            {"requirement_id": leaf.requirement_id, "limit": 101},
            {"requirement_id": leaf.requirement_id, "after_preset_id": "not-a-preset"},
        ):
            with self.assertRaises(FunctionToolAuthorityUnavailable):
                self.grants.leaf_dependents(**options)
        self.revoke(current, leaf)
        self.assertEqual(self.states(other_inspection)[3][0].status.value, "revoked")
        self.assertTrue(self.authorize(inspected, idempotency_key=key).duplicate)
        self.assertEqual(self.states(other_inspection)[3][0].status.value, "revoked")
        self.assertEqual(
            [row[0].status.value for row in self.states(current)],
            ["active"] * 3 + ["revoked"] + ["active"] * 2,
        )
        with self.assertRaises(FunctionToolAuthorityConflict):
            other.authorize_all(
                grant_requirements_snapshot_id=other_inspection.grant_requirements_snapshot_id,
                expected_preset_revision=other_inspection.preset_revision,
                command_origin="local.cli",
                idempotency_key=str(uuid4()),
            )
        with self.assertRaises(FunctionToolAuthorityConflict):
            self.authorize(self.grants.inspect(), idempotency_key=key)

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

    def test_expiry_after_grant_writes_rolls_back_the_complete_set(self):
        inspected = self.grants.inspect()
        before = self.harness.events.list_events()
        original = ScopedPermissionGrantService.grant_many_in_current_transaction

        def expire(service, **arguments):
            result = original(service, **arguments)
            self.clock += 61
            return result

        with (
            patch.object(ScopedPermissionGrantService, "grant_many_in_current_transaction", expire),
            self.assertRaisesRegex(
                FunctionToolAuthorityUnavailable, "tool_profile_requirement_expired"
            ),
        ):
            self.authorize(inspected)
        self.assertEqual(self.harness.events.list_events(), before)
        self.assertEqual(self.states(inspected), ((None, None),) * 6)
        with self.assertRaises(FunctionToolAuthorityConflict):
            self.authorize(inspected)
        self.authorize(self.grants.inspect())

    def test_lost_commit_acknowledgement_is_inspectable_and_same_key_never_rewrites_grants(self):
        inspected = self.grants.inspect()
        original = self.grants._completed
        calls = []

        def lose_ack(*arguments):
            calls.append(arguments)
            result = original(*arguments)
            if len(calls) == 2:
                self.assertTrue(result)
                raise OSError("private readback failure")
            return result

        key = str(uuid4())
        with (
            patch.object(self.grants, "_completed", lose_ack),
            self.assertRaisesRegex(
                FunctionToolAuthorityOutcomeUnknown,
                "tool_profile_grant_acknowledgement_unavailable",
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

    def test_projection_only_grant_cannot_satisfy_inspection_or_atomic_authorization(self):
        inspected = self.grants.inspect()
        requirement = self.grants._snapshots[inspected.grant_requirements_snapshot_id].requirements[
            3
        ]
        with self.harness.transactions.transaction():
            scoped.SQLiteScopedPermissionGrantStore(self.harness.connection).grant(
                **asdict(requirement.request.grant),
                authority_scope=requirement.request.authority_scope,
                granted_by=None,
            )
        before = self.harness.events.list_events()
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self.grants.inspect()
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self.authorize(inspected)
        self.assertEqual(self.harness.events.list_events(), before)
        for item in inspected.requirements[:3] + inspected.requirements[4:]:
            self.assertEqual(
                scoped.SQLiteScopedPermissionGrantStore(
                    self.harness.connection
                ).get_current_with_event_revision(**asdict(item.grant)),
                (None, None),
            )


class FunctionToolProfileGrantExecutionTests(unittest.TestCase):
    def test_explicit_empty_contextual_profile_requires_only_its_two_exact_disclosure_grants(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(
            self, profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE
        )
        profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
            self, harness, function_tool_bindings=SavedToolBindingSet(())
        )
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(grants.close)
        before = harness.events.list_events()
        inspection = grants.inspect()
        self.assertEqual(
            [item.grant.authority_scope_schema_id for item in inspection.requirements],
            [
                "model.infer.contextual_tools.authority_scope.v1",
                "agent.run.conversation_context_egress_authority_scope.v4",
            ],
        )
        self.assertEqual(harness.events.list_events(), before)
        grants.authorize_all(
            grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
            expected_preset_revision=inspection.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        self.assertEqual(
            [event.event_type for event in harness.events.list_events()[len(before) :]],
            ["kernel.permission.scoped_granted"] * 2,
        )

    def test_exact_profile_grants_are_consumed_by_model_mcp_and_model_moves(self):
        fixture = execution_fixture.RemoteFunctionToolExecutionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(remote_only=True)
        harness = fixture.harness
        command = fixture.proposal(index=0)
        with fault_server(
            fixture.base.http,
            lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "Exact grant result"}]}
            ),
        ) as seen:
            result = fixture.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        harness.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Finished",
                "stop_reason": "complete",
            }
        )
        harness.invoke()
        moves = harness.store.list_moves_for_run(harness.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(item.state is MoveState.COMPLETED for item in moves))
        self.assertEqual(
            harness.requests()[-1]["tool_exchange"][-1]["text_content"], "Exact grant result"
        )
        self.assertNotIn("Exact grant result", repr(harness.events.list_events()))

    def test_typed_profile_without_capability_specific_scope_preparation_cannot_authorize(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(self)
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        before = harness.events.list_events()
        with self.assertRaisesRegex(
            FunctionToolAuthorityUnavailable, "tool_profile_leaf_scope_unavailable"
        ):
            FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.assertEqual(harness.events.list_events(), before)
