"""Profile grants through separate actual CLI owners and a synthetic trusted terminal."""

import io
import json
import unittest
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.main import main
from branespace.app.cli.sequential import function_tool_run as tool_cli
from branespace.app.services.agents.sequential_presets import function_tool_grant_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sequential_presets.function_tool_grant_storage import (
    _prepare_cli_grant_review,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_cli_roles,
)
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_typed_coordinator as typed,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as remote,
)
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)


class TypedProfileGrantCliTests(unittest.TestCase):
    def setUp(self):
        typed.local_authority_setup(self)
        self.displays = []

    def command(self, action, *, selection=0):
        owner = self

        class Terminal:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def present_and_confirm_prepared(self, **values):
                owner.displays.append(values["display_bytes"])
                return True

            def present_and_select_exact(self, **values):
                owner.displays.append(values["display_bytes"])
                return selection

        out, err = io.StringIO(), io.StringIO()
        with (
            redirect_stdout(out),
            redirect_stderr(err),
            patch(
                "branespace.app.cli.commands.agentic.agent_tool_setup.open_local_computer_execution_controlling_terminal",
                Terminal,
            ),
        ):
            code = main(
                [
                    "agent-tools",
                    "grant-requirements",
                    action,
                    "--home",
                    str(self.harness.home),
                    "--plugin-source-root",
                    str(self.harness.root),
                    "--preset",
                    self.profile.record.preset_id,
                    "--expected-preset-revision",
                    self.profile.record.revision,
                    "--computer-allowance",
                    "1",
                    "--delegation-lifetime-seconds",
                    "300",
                ]
            )
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        return json.loads(out.getvalue())

    def test_inspect_authorize_and_revoke_use_fresh_exact_requirements_without_starting_a_run(self):
        jobs = self.harness.store.list_jobs()
        runs = tuple(self.harness.store.list_runs_for_job(job.id) for job in jobs)
        first = self.command("list")
        self.assertTrue(any(row["role"] == "leaf_effect" for row in first["requirements"]))
        self.command("authorize-all")
        active = self.command("list")
        self.assertTrue(all(row["grant_status"] == "active" for row in active["requirements"]))
        self.assertNotEqual(first["binding_digest"], active["binding_digest"])
        self.assertNotEqual(
            first["grant_requirements_snapshot_id"], active["grant_requirements_snapshot_id"]
        )
        # ADR-159 v4 preserves reviewed disclosure intent across ordinary mounts;
        # exact Run bindings and the new requirement review retain fresh custody.
        before_context = next(
            row for row in first["requirements"] if row["role"] == "conversation_context"
        )
        next_context = next(
            row for row in active["requirements"] if row["role"] == "conversation_context"
        )
        self.assertEqual(before_context["grant_status"], "missing")
        self.assertEqual(
            next_context["grant"]["authority_scope_schema_id"],
            "agent.run.conversation_context_egress_authority_scope.v5",
        )
        self.assertEqual(before_context["grant"], next_context["grant"])
        self.command("revoke", selection=active["requirements"].index(next_context))
        last = self.command("list")
        revoked_context = next(
            row for row in last["requirements"] if row["role"] == "conversation_context"
        )
        self.assertEqual(revoked_context["grant"], next_context["grant"])
        self.assertGreater(revoked_context["grant_revision"], next_context["grant_revision"])
        for row in last["requirements"]:
            self.assertEqual(
                row["grant_status"],
                "revoked" if row["role"] == "conversation_context" else "active",
            )
        self.assertEqual(self.harness.store.list_jobs(), jobs)
        self.assertEqual(tuple(self.harness.store.list_runs_for_job(job.id) for job in jobs), runs)
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())
        self.assertTrue(all(display.isascii() for display in self.displays))


class OriginalMCPGrantReviewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = remote.RemoteFunctionToolAuthorityTests()
        self.addCleanup(self.fixture.doCleanups)
        profile = profile_fixture.FunctionToolProfilePreparationTests
        options = profile_fixture.options_fixture
        with (
            patch.object(options, "_install", with_context_install(options._install)),
            patch.object(profile, "harness", with_context_profile(profile.harness)),
        ):
            self.fixture.setUp()
        self.harness = self.fixture.harness
        self.roles = self.enterContext(
            prepare_function_tool_cli_roles(**self.fixture.role_selectors())
        )
        self.acquisitions, self.active, self.displays = [], [], []

    @contextmanager
    def observe_leases(self):
        original = ConnectionOwner.lease

        @contextmanager
        def lease(owner, *args, **kwargs):
            self.acquisitions.append(owner)
            with original(owner, *args, **kwargs) as value:
                self.active.append(owner)
                try:
                    yield value
                finally:
                    self.active.remove(owner)

        with patch.object(ConnectionOwner, "lease", lease):
            yield
        self.assertEqual(self.active, [])

    def authorize(self, authority, inspection):
        return authority.authorize_all(
            grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
            expected_preset_revision=inspection.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def review_at_terminal(self, during_prompt=lambda: None):
        test = self

        class Terminal:
            def present_and_confirm_prepared(self, **values):
                test.assertEqual(test.active, [])
                test.assertEqual(len(test.acquisitions), 1)
                test.displays.append(values["display_bytes"])
                during_prompt()
                test.assertEqual(test.active, [])
                return True

        @contextmanager
        def terminal():
            yield Terminal()

        with (
            ExitStack() as resources,
            self.observe_leases(),
            patch.object(tool_cli, "open_local_computer_execution_controlling_terminal", terminal),
        ):
            tool_cli._review_missing_grants(resources, self.roles)

    def test_custom_destination_getter_cannot_enter_shared_review_read(self):
        tool = self.roles.profile.remote_tools[0]

        def custom_destination(_):
            self.fail("Eligibility invoked a replaceable destination getter")

        with patch.object(type(tool), "_review_destination", property(custom_destination)):
            self.assertIsNone(
                function_tool_grant_storage._review_provider(
                    self.roles.profile,
                    self.roles.computer,
                    self.roles.memory,
                )
            )

    def test_original_review_joins_requirements_compaction_mcp_and_revisions(self):
        before = self.harness.events.list_events()
        normal = FunctionToolProfileAuthority(
            profile=self.roles.profile,
            computer=self.roles.computer,
            memory=self.roles.memory,
        )
        self.addCleanup(normal.close)
        expected = normal.inspect()
        with self.observe_leases():
            authority, actual = _prepare_cli_grant_review(self.roles)
        self.addCleanup(authority.close)
        self.assertEqual(len(self.acquisitions), 1)

        def content(inspection):
            return replace(
                inspection,
                grant_requirements_snapshot_id="",
                expires_in_seconds=0,
                requirements=tuple(
                    replace(item, requirement_id="") for item in inspection.requirements
                ),
            )

        self.assertEqual(content(actual), content(expected))
        self.assertIsNotNone(actual.compaction_configuration_revision)
        self.assertEqual(
            {item.role for item in actual.requirements},
            {
                "model_tools",
                "conversation_context",
                "context_compaction",
                "compaction_summary",
                "agent_use",
                "leaf_effect",
            },
        )
        self.assertEqual(self.harness.events.list_events(), before)

    def test_prompt_is_outside_review_and_authorization_keeps_its_probe_and_writer(self):
        self.review_at_terminal()
        self.assertEqual(len(self.displays), 1)
        self.assertEqual(len(self.acquisitions), 3)
        authority, review = _prepare_cli_grant_review(self.roles)
        self.addCleanup(authority.close)
        self.assertTrue(all(item.grant_status == "active" for item in review.requirements))
        self.assertEqual(self.harness.requests(), [])
        self.assertFalse(self.harness.computer_calls.exists())

    def test_revoke_regrant_during_prompt_requires_a_new_review(self):
        authority, review = _prepare_cli_grant_review(self.roles)
        self.addCleanup(authority.close)
        self.authorize(authority, review)
        current = authority.inspect()
        provider, history = authority._storage_provider, authority._history

        @contextmanager
        def commands():
            with function_tool_grant_storage.grant_writer(provider, history) as (session, scope):
                yield (
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ),
                    scope,
                )

        def facts():
            with function_tool_grant_storage.grant_read(provider, history) as session:
                return tuple(session.events.list_events()), tuple(
                    session.scoped_permissions.get_current_with_event_revision(**asdict(item.grant))
                    for item in current.requirements
                )

        with commands() as (service, scope):
            service.revoke_in_current_transaction(
                scope=scope,
                **asdict(current.requirements[0].grant),
                actor_id="local.node.operator",
            )
        target = current.requirements[-1]
        exact = authority._snapshots[current.grant_requirements_snapshot_id].requirements[-1]
        before_cycle, _ = facts()
        after_cycle = []

        def cycle():
            with commands() as (service, scope):
                service.revoke_in_current_transaction(
                    scope=scope,
                    **asdict(target.grant),
                    actor_id="local.node.operator",
                )
            with commands() as (service, scope):
                service.grant_many_in_current_transaction(
                    scope=scope,
                    requests=(exact.request,),
                    actor_id="local.node.operator",
                )
            after_cycle.extend(facts()[0])

        with self.assertRaisesRegex(
            FunctionToolAuthorityConflict, "tool_profile_grant_revision_conflict"
        ):
            self.review_at_terminal(cycle)
        events, states = facts()
        self.assertEqual(events, tuple(after_cycle))
        cycle_events = after_cycle[len(before_cycle) :]
        self.assertEqual(
            [event.event_type for event in cycle_events],
            [
                "kernel.permission.scoped_revoked",
                "kernel.permission.scoped_granted",
            ],
        )
        self.assertEqual(cycle_events[0].payload, cycle_events[1].payload)
        self.assertEqual(states[-1][0].status.value, "active")
        self.assertEqual(states[-1][0].authority_scope, exact.request.authority_scope)
        self.assertGreater(states[-1][1], target.grant_revision)
        self.assertEqual(states[0][0].status.value, "revoked")

    def test_profile_change_back_during_prompt_does_not_publish_grants(self):
        original = self.fixture.profile.record.document.display_name
        after_cycle = []

        def cycle():
            for name in ("Changed during prompt", original):
                profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                    self.fixture,
                    self.harness,
                    display_name=name,
                )
            after_cycle.extend(self.harness.events.list_events())

        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self.review_at_terminal(cycle)
        self.assertEqual(tuple(self.harness.events.list_events()), tuple(after_cycle))
        self.assertEqual(self.harness.requests(), [])

    def test_self_restoring_custom_deriver_keeps_ordinary_dispatch(self):
        original = FunctionToolProfileAuthority._derive
        calls = []

        def derive(owner, *args, **kwargs):
            self.assertEqual(self.active, [])
            self.assertNotIn("storage_session", kwargs)
            calls.append(owner)
            FunctionToolProfileAuthority._derive = original
            return original(owner, *args, **kwargs)

        with self.observe_leases(), patch.object(FunctionToolProfileAuthority, "_derive", derive):
            authority, review = _prepare_cli_grant_review(self.roles)
        self.addCleanup(authority.close)
        self.assertEqual(calls, [authority])
        self.assertGreater(len(self.acquisitions), 1)
        self.assertTrue(review.requirements)

    def test_unconfirmed_review_cleanup_withholds_inspection(self):
        before = self.harness.events.list_events()

        def unavailable(_session):
            self.assertEqual(self.active, [])
            raise TransactionOutcomeUnknownError("Synthetic unconfirmed review cleanup")

        with (
            self.observe_leases(),
            patch.object(function_tool_grant_storage, "_require_cleanup", unavailable),
            self.assertRaises(FunctionToolAuthorityOutcomeUnknown),
        ):
            _prepare_cli_grant_review(self.roles)
        self.assertEqual(len(self.acquisitions), 1)
        self.assertEqual(self.harness.events.list_events(), before)
