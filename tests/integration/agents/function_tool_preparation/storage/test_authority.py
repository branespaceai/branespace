"""Real selected Profile grant review, mutation, detached revocation and replay."""

import asyncio
import os
import unittest
from contextlib import contextmanager
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.sequential_presets import (
    function_tool_authority,
    function_tool_grant_storage,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import (
    test_grant_review_resources,
    test_preparation,
)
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

    def test_review_and_writer_own_their_phases_without_nested_sessions(self):
        owner = self.authority()
        phases = []
        provider_type = type(self.provider)
        original = provider_type.phase_session

        @contextmanager
        def acquire(provider, **values):
            self.assertIs(provider, self.provider)
            phases.append(values.get("readonly", False))
            with original(provider, **values) as phase:
                yield phase

        with (
            patch.object(provider_type, "session", side_effect=AssertionError("Unowned session")),
            patch.object(provider_type, "phase_session", acquire),
        ):
            review = owner.inspect()
            self.assertEqual(phases, [True])
            phases.clear()
            result = owner.authorize_all(**self.command(review))
            self.assertEqual(phases, [True, False])
            self.assertFalse(result.duplicate)
            self.assertEqual(len(result.grant_states), len(review.requirements))
            active = owner.inspect()
            phases.clear()
            owner.revoke(**self.revoke_command(active))
            self.assertEqual(phases, [False])
        self.assertEqual(self.states(active)[0][0].status.value, "revoked")

    def test_review_and_mutation_read_fresh_exact_grant_sets(self):
        owner = self.authority()
        observations = []
        acquire = function_tool_authority.read_current_grant_set

        def read_set(store, selectors):
            result = acquire(store, selectors)
            observations.append((selectors, result))
            return result

        with patch.object(function_tool_authority, "read_current_grant_set", read_set):
            review = owner.inspect()
            result = owner.authorize_all(**self.command(review))
            active = owner.inspect()
            revoked = owner.revoke(**self.revoke_command(active))
        selectors = tuple(item.grant for item in review.requirements)
        self.assertEqual([keys for keys, _ in observations], [selectors] * 4 + [selectors[:1]] * 2)
        self.assertEqual(
            [
                [None if record is None else record.status.value for record, _ in rows]
                for _, rows in observations
            ],
            [[None] * len(selectors)] * 2
            + [["active"] * len(selectors)] * 2
            + [["active"], ["revoked"]],
        )
        self.assertEqual(
            tuple(
                (key, *pair)
                for key, pair in zip(
                    selectors,
                    observations[2][1],
                    strict=True,
                )
            ),
            result.grant_states,
        )
        self.assertGreater(observations[-1][1][0][1], observations[-2][1][0][1])
        self.assertEqual(revoked.grant_states[0][1].status.value, "revoked")
        self.assertEqual(self.states(active)[0], observations[-1][1][0])

    def test_grant_batch_preserves_foreign_scalar_receiver_refusal(self):
        owner = self.authority()
        owner.authorize_all(**self.command(owner.inspect()))
        requirements = owner._requirements
        wanted = tuple(item.request.grant for item in requirements)
        with self.provider.session(readonly=True) as other:
            foreign = other.scoped_permissions
        refused = (ScopedPermissionGrantReadError, TransactionScopeError)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.scoped_permissions
            with patch.object(
                store, "get_current_with_event_revision", foreign.get_current_with_event_revision
            ):
                with self.assertRaises(refused):
                    store.get_current_with_event_revision(**asdict(wanted[0]))
                with self.assertRaises(refused):
                    store.get_current_set_with_event_revisions(grants=wanted)
                with self.assertRaises(refused):
                    owner._read_states(store, requirements)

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

    def test_receipt_failure_rolls_back_all_grants_and_same_command_can_be_retried(self):
        owner, review, command = self.review_command()
        before = self.events()
        with self.provider.session() as session:
            receipts = type(session.idempotency)
        with (
            patch.object(receipts, "complete", side_effect=ValueError("injected")),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            owner.authorize_all(**command)
        self.assertEqual(self.events(), before)
        self.assertTrue(all(record is None for record, _ in self.states(review)))
        self.assertFalse(owner.authorize_all(**command).duplicate)

    def test_currentness_validation_cannot_add_events_to_the_grant_writer(self):
        owner, review, command = self.review_command()
        before = self.events()
        original = owner._require_current

        def mutate(session, scope=None):
            original(session, scope)
            if scope is not None:
                session.events.append(
                    event_type="test.profile_grant.unowned",
                    actor_id=None,
                    source="test",
                    payload={"schema_version": 1},
                )

        with (
            patch.object(owner, "_require_current", mutate),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            owner.authorize_all(**command)
        self.assertEqual(self.events(), before)
        self.assertTrue(all(record is None for record, _ in self.states(review)))
        self.assertFalse(owner.authorize_all(**command).duplicate)

    def test_completed_authorization_replay_never_renews_a_revoked_grant(self):
        owner, _, command = self.review_command()
        owner.authorize_all(**command)
        active = owner.inspect()
        owner.revoke(**self.revoke_command(active))
        before = self.events()
        self.assertTrue(owner.authorize_all(**command).duplicate)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.states(active)[0][0].status.value, "revoked")

    def test_detached_review_can_revoke_after_runtime_stops_using_its_captured_store(self):
        owner, active = self.active_review()
        review = owner._detach_review(active.grant_requirements_snapshot_id)
        asyncio.run(self.mounted.stop())
        detached = FunctionToolProfileAuthority._from_detached_review(
            review, monotonic=owner._clock
        )
        self.addCleanup(detached.close)
        command = self.revoke_command(active)
        self.assertFalse(detached.revoke(**command).duplicate)
        before = self.events()
        self.assertTrue(detached.revoke(**command).duplicate)
        self.assertEqual(self.events(), before)

    def test_foreign_store_cannot_use_detached_review_to_revoke_matching_keys(self):
        owner, active = self.active_review()
        review = owner._detach_review(active.grant_requirements_snapshot_id)
        foreign = self.enterContext(select_core_storage(self.source.home)).conversation_storage()
        substituted = replace(review, storage_provider=foreign)
        detached = FunctionToolProfileAuthority._from_detached_review(
            substituted, monotonic=owner._clock
        )
        self.addCleanup(detached.close)
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            detached.revoke(**self.revoke_command(active))
        self.assertTrue(all(record.status.value == "active" for record, _ in self.states(active)))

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

    def test_profile_dependency_change_cannot_authorize_a_captured_review(self):
        owner = self.authority()
        review = owner.inspect()
        fixture.replace_settings(self, owner._profile.agent.caller_activation)
        before = self.events()
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            owner.authorize_all(**self.command(review))
        self.assertEqual(self.events(), before)
        self.assertTrue(all(record is None for record, _ in self.states(review)))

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

    def test_computer_policy_from_foreign_namespace_cannot_bind_to_this_profile(self):
        foreign = self.enterContext(select_core_storage(self.source.home)).conversation_storage()
        before = self.events()
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self.authority(computer_provider=foreign)
        self.assertEqual(self.events(), before)

    def test_threaded_web_review_authorize_and_revoke_preserve_selected_storage(self):
        case = test_preparation.FunctionToolProfilePreparationTests()
        case.addCleanup = self.addCleanup
        _, service, _, request = case.web_review(self)
        resources = self.mounted.computer_resources
        before = set(resources._preparations)
        review = service.inspect(**request)
        self.assertEqual(set(resources._preparations), before)
        command = (
            test_grant_review_resources.FunctionToolGrantReviewResourceTests.authorize_command(
                request, review
            )
        )
        self.assertFalse(service.authorize_all(**command).duplicate)
        active = service.inspect(**request)
        revoke = test_grant_review_resources.FunctionToolGrantReviewResourceTests.revoke_command(
            request, active, active.inspection.requirements[0]
        )
        self.assertFalse(service.revoke(**revoke).duplicate)
        events = self.events()
        self.assertTrue(service.authorize_all(**command).duplicate)
        self.assertEqual(self.events(), events)
        self.assertEqual(self.states(active.inspection)[0][0].status.value, "revoked")
        self.assertEqual(set(resources._preparations), before)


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
