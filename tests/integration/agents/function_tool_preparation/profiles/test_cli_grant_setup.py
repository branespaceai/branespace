"""Profile grants through separate actual CLI owners and a synthetic trusted terminal."""

import io
import json
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.main import main
from branespace.app.services.agents.sequential_presets import function_tool_grant_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityOutcomeUnknown,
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
