"""Real selected Profile grant review, mutation, detached revocation and replay."""

import os
import unittest
from dataclasses import asdict
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.sequential_presets import (
    function_tool_grant_storage,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolProfileAuthority,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile


class AuthorityContract(fixture.ProfileFixture):
    def authority(self, *, computer_provider=None):
        profile = self.prepare()
        catalog = self.mounted.computer_resources
        resource = catalog.prepare_resource_for_challenge(
            resource_reference=profile.computer_resource_reference,
            durable_quarantined_physical_resource_lock_ids=(),
        )
        try:
            computer = prepare_sequential_run_computer_resource(
                app_home=self.home,
                storage_provider=self.provider if computer_provider is None else computer_provider,
                catalog=catalog,
                prepared_resource=resource,
                presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
                approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
                challenge_token=SequentialRunChallengeToken.generate().to_transport_value(),
            )
            self.addCleanup(computer._revoke_initial_challenge_preparation)
        except BaseException as error:
            try:
                catalog.revoke_prepared_resource_for_challenge(resource)
            except BaseException:
                error.add_note("Could not revoke the fixture computer preparation.")
            raise
        authority = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(authority.close)
        return authority

    def command(self, review, key=None):
        return dict(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()) if key is None else key,
            command_origin="local.cli",
        )

    def states(self, review):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return tuple(
                session.scoped_permissions.get_current_with_event_revision(**asdict(item.grant))
                for item in review.requirements
            )

    def revoke_command(self, review):
        item = review.requirements[0]
        return dict(
            requirement_id=item.requirement_id,
            expected_preset_revision=review.preset_revision,
            expected_grant_revision=item.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def test_real_review_grants_and_receipt_survive_reopen_without_dispatch(self):
        owner = self.authority()
        review = owner.inspect()
        self.assertEqual(len(review.requirements), 4)
        self.assertTrue(all(item.grant_status == "missing" for item in review.requirements))
        command = self.command(review)
        self.assertFalse(owner.authorize_all(**command).duplicate)
        before = self.events()
        self.assertTrue(owner.authorize_all(**command).duplicate)
        self.assertEqual(self.events(), before)
        self.assertTrue(all(record.status.value == "active" for record, _ in self.states(review)))
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(session.runtime.list_jobs(), ())

    def review_command(self):
        owner = self.authority()
        review = owner.inspect()
        command = self.command(review)
        return owner, review, command

    def active_review(self):
        owner = self.authority()
        owner.authorize_all(**self.command(owner.inspect()))
        active = owner.inspect()
        return owner, active

    def test_changed_grant_revision_rejects_stale_review(self):
        owner, active = self.active_review()
        with self.reopen().session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).revoke(**asdict(active.requirements[0].grant), actor_id="fixture-operator")
        before = self.events()
        with self.assertRaises(FunctionToolAuthorityConflict):
            owner.authorize_all(**self.command(active))
        self.assertEqual(self.events(), before)

    def test_lost_post_commit_acknowledgement_reconciles_receipt_without_new_grants(self):
        owner, review, command = self.review_command()
        cleanup = function_tool_grant_storage._require_cleanup
        calls = []

        def lose_cleanup(session):
            cleanup(session)
            calls.append(session)
            if len(calls) == 2:
                raise ValueError("injected post-commit cleanup failure")

        with (
            patch.object(function_tool_grant_storage, "_require_cleanup", lose_cleanup),
            self.assertRaises(FunctionToolAuthorityOutcomeUnknown),
        ):
            owner.authorize_all(**command)
        before = self.events()
        self.assertTrue(owner.authorize_all(**command).duplicate)
        self.assertEqual(self.events(), before)
        self.assertTrue(all(record.status.value == "active" for record, _ in self.states(review)))


class SQLiteAuthorityTests(AuthorityContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLAuthorityTests(AuthorityContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_native_grant_workflow_never_attempts_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opening:
            owner = self.authority()
            owner.authorize_all(**self.command(owner.inspect()))
            owner.revoke(**self.revoke_command(owner.inspect()))
            opening.assert_not_called()
