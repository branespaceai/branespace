"""Public selected function-tool intake through actual context and Run consent."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle import submission
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
    submit_function_tool_web_turn,
)
from branespace.app.services.agents.sessions.personal.submission_owner import (
    _PersonalSubmissionOwner,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_web_roles,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt, RoutingTarget
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_consent,
    test_context,
    test_profile,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN, TIME
from tools.repository.repository_paths import REPOSITORY_ROOT


class IntakeContract(fixture.ProfileFixture):
    authority = test_consent.ConsentContract.authority
    command = test_consent.ConsentContract.command
    prepare_context = test_context.ContextContract.prepare_context
    approve = test_consent.ConsentContract.approve
    consume = test_consent.ConsentContract.consume

    def arrange_intake(self):
        self.grant_owner = self.authority()
        self.profile, self.computer = self.grant_owner._profile, self.grant_owner._computer
        self.grant_owner.authorize_all(**self.command(self.grant_owner.inspect()))
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            storage_provider=self.provider,
        )
        created = self.sessions.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        self.intake = dict(
            service=self.sessions,
            profile=self.profile,
            session_id=created.session.session_id,
            text_blocks=("Public selected function-tool submission.",),
            generation_id=str(uuid4()),
            idempotency_key=str(uuid4()),
        )

    def arrange_scheduled_web_intake(self):
        from branespace.app.services.agents.scheduling.service import ScheduledTasks
        from tests.integration.agents.pending_inputs.test_scheduled_tasks import Calendar

        self.arrange_intake()
        roles, _ = self.web_roles()
        now = datetime(2026, 10, 4, 9, tzinfo=UTC)
        self.schedules = ScheduledTasks(
            self.home, Calendar(), execution=self.sessions._execution, clock=lambda: now
        )
        self.schedules.save(
            schedule_id=str(uuid4()),
            expected_revision=0,
            active=True,
            definition=dict(
                title="Scheduled tool proof",
                provider_id="calendar.fixture",
                rule=dict(
                    frequency="hourly",
                    timezone="UTC",
                    hour=9,
                    minute=0,
                    weekday=0,
                    monthday=1,
                    once_at="",
                ),
                conversation_mode="new",
                family="function_tools",
                submission=dict(
                    preset_id=roles.profile.record.preset_id,
                    expected_revision=roles.profile.record.revision,
                    goal=[dict(type="text", text=text) for text in self.intake["text_blocks"]],
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                ),
            ),
        )
        now += timedelta(hours=1)
        (claim,) = self.schedules.claim_due()
        self.scheduled = self.schedules.bind_session(claim, self.intake["session_id"])
        self.intake["idempotency_key"] = "scheduled-" + claim.occurrence_id
        return roles

    def test_scheduled_acceptance_and_duplicate_preserve_one_turn(self):
        roles = self.arrange_scheduled_web_intake()
        first, claimed = self.submit_web(roles)
        with self.schedules.transaction() as store:
            occurrence = store.occurrence(self.scheduled.occurrence_id)
        self.assertEqual((occurrence.state, occurrence.turn_id), ("running", claimed.turn_id))
        before = self.events()
        duplicate, second_claim = self.submit_web(roles)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn, first.turn)
        self.assertIsNone(second_claim)
        self.assertEqual(self.events(), before)

    def test_scheduled_changed_instructions_cannot_consume_occurrence(self):
        roles = self.arrange_scheduled_web_intake()
        before = self.events()
        self.intake["text_blocks"] = ("Changed scheduled request.",)
        with self.assertRaises(AgentSessionError):
            self.submit_web(roles)
        self.assertEqual(self.events(), before)
        with self.schedules.transaction() as store:
            self.assertEqual(store.occurrence(self.scheduled.occurrence_id), self.scheduled)

    def test_failure_after_schedule_link_rolls_back_turn_claim_and_receipt(self):
        from branespace.app.services.agents.scheduling.storage import PrivateSchedules

        roles = self.arrange_scheduled_web_intake()
        before, reached = self.events(), []
        put = PrivateSchedules.put

        def interrupted(store, value, **changes):
            result = put(store, value, **changes)
            if getattr(result, "state", None) == "running":
                reached.append(result)
                raise OSError("injected before commit")
            return result

        with (
            patch.object(PrivateSchedules, "put", interrupted),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.submit_web(roles)
        self.assertEqual(len(reached), 1)
        self.assertEqual(self.events(), before)
        with self.schedules.transaction() as store:
            self.assertEqual(store.occurrence(self.scheduled.occurrence_id), self.scheduled)
        self.assertEqual(self.sessions.get_session(session_id=self.intake["session_id"]).turns, ())
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(result.turn.turn_id, claimed.turn_id)

    def arrange_routed_web_intake(self):
        self.arrange_intake()
        roles, _ = self.web_roles()
        target = roles.profile.record
        record = RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=self.intake["session_id"],
            router_profile_id="preset_" + "a" * 32,
            router_profile_revision="rev_" + "b" * 32,
            request_key_digest="sha256:" + "c" * 64,
            request_digest="sha256:" + "d" * 64,
            submitted_content_object_id=ObjectId.from_bytes(
                message_content_bytes_from_text_blocks(self.intake["text_blocks"])
            ).value,
        )
        with self.provider.session() as session, session.transaction() as scope:
            store = session.routing_attempts
            self.route_store_type = type(store)
            record, _ = store.reserve(record, scope=scope)
            record = store.advance(record, state="classifying", scope=scope)
            record = store.advance(
                record,
                state="selected",
                selected_target=RoutingTarget(
                    "agent",
                    "agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
                    target.preset_id,
                    target.revision,
                ),
                scope=scope,
            )
            self.route = store.advance(record, state="dispatching", scope=scope)
        self.intake["idempotency_key"] = self.route.target_idempotency_key
        self.intake["_routing_attempt_id"] = self.route.attempt_id
        return roles

    def test_routed_web_target_and_receipt_commit_once_with_foreground_custody(self):
        roles = self.arrange_routed_web_intake()
        first, claimed = self.submit_web(roles)
        self.assertEqual(claimed.state.value, "running")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            route = session.routing_attempts.get(self.route.attempt_id)
            self.assertEqual(route.state, "submitted")
            self.assertEqual(route.turn_id, claimed.turn_id)
        before = self.events()
        duplicate, second_claim = self.submit_web(roles)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn, first.turn)
        self.assertIsNone(second_claim)
        self.assertEqual(self.events(), before)
        with self.assertRaises(AgentSessionBusy):
            submit_function_tool_web_turn(
                **{k: v for k, v in self.intake.items() if k not in {"profile", "text_blocks"}},
                roles=roles,
                text_blocks=("Changed routing input.",),
            )
        self.assertEqual(self.events(), before)

    def test_archiving_conversation_before_routed_acceptance_rejects_new_turn(self):
        roles = self.arrange_routed_web_intake()
        self.sessions.archive_session(
            session_id=self.intake["session_id"],
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key="archive-routed-session",
        )
        before = self.events()
        with self.assertRaises(AgentSessionBusy):
            self.submit_web(roles)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.sessions.get_session(session_id=self.intake["session_id"]).turns, ())

    def test_failure_after_routing_link_rolls_back_turn_claim_and_receipt(self):
        roles = self.arrange_routed_web_intake()
        before, reached = self.events(), []
        advance = self.route_store_type.advance

        def lost_link(store, record, **changes):
            result = advance(store, record, **changes)
            if changes.get("state") == "submitted":
                reached.append(result)
                raise OSError("injected before commit")
            return result

        with (
            patch.object(self.route_store_type, "advance", lost_link),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.submit_web(roles)
        self.assertEqual(len(reached), 1)
        self.assertEqual(self.events(), before)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_attempts.get(self.route.attempt_id), self.route)
        self.assertEqual(self.sessions.get_session(session_id=self.intake["session_id"]).turns, ())
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(result.turn.turn_id, claimed.turn_id)

    def test_public_submission_reaches_context_consent_and_one_bound_run(self):
        self.arrange_intake()
        submitted, self.turn = submit_function_tool_cli_turn(**self.intake)
        self.assertFalse(submitted.duplicate)
        self.assertEqual(submitted.turn.state, "running")
        self.assertEqual(submitted.turn.turn_id, self.turn.turn_id)
        self.consent = self.prepare_context()
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        result = self.consume(captured)
        self.assertEqual(result.state, "initialized", result.reason)
        view = self.sessions.get_turn(
            session_id=self.turn.conversation_id, turn_id=self.turn.turn_id
        )
        self.assertEqual(view.run_id, result.custody.claim_for_worker_launch().run.id)
        self.assertEqual(view.submitted_text_blocks, self.intake["text_blocks"])
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_cli_skill_selection_cannot_skip_the_catalog_for_the_fixed_writer(self):
        self.arrange_intake()
        before = self.events()
        with self.assertRaisesRegex(AgentSessionConflict, "Skill 'missing' is unavailable"):
            submit_function_tool_cli_turn(**(self.intake | {"text_blocks": ("$missing",)}))
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])

    def test_duplicate_returns_one_existing_turn_without_a_new_claim(self):
        self.arrange_intake()
        first, claimed = submit_function_tool_cli_turn(**self.intake)
        before = self.events()
        duplicate, second_claim = submit_function_tool_cli_turn(
            **(self.intake | {"generation_id": str(uuid4())})
        )
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn, first.turn)
        self.assertEqual(duplicate.turn.turn_id, claimed.turn_id)
        self.assertIsNone(second_claim)
        self.assertEqual(self.events(), before)

    def test_competing_prepared_owners_receive_only_one_foreground_claim(self):
        self.arrange_intake()

        def submit():
            service = AgentSessionService(
                app_home=self.home,
                plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
                storage_provider=self.reopen(),
            )
            return submit_function_tool_cli_turn(
                **(
                    self.intake
                    | {"service": service, "profile": self.prepare(), "generation_id": str(uuid4())}
                )
            )

        with ThreadPoolExecutor(max_workers=2) as owners:
            results = tuple(owners.map(lambda _: submit(), range(2)))
        self.assertEqual(sum(claim is not None for _, claim in results), 1)
        self.assertEqual(sum(result.duplicate for result, _ in results), 1)
        self.assertEqual(len({result.turn.turn_id for result, _ in results}), 1)
        view = self.sessions.get_session(session_id=self.intake["session_id"])
        self.assertEqual(len(view.turns), 1)
        self.assertEqual(view.turns[0].state, "running")
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))

    def test_existing_claim_excludes_a_different_input_and_a_changed_retry(self):
        self.arrange_intake()
        submit_function_tool_cli_turn(**self.intake)
        before = self.events()
        with self.assertRaises(AgentSessionConflict):
            submit_function_tool_cli_turn(**(self.intake | {"text_blocks": ("Changed request.",)}))
        with self.assertRaises(AgentSessionBusy):
            submit_function_tool_cli_turn(**(self.intake | {"idempotency_key": str(uuid4())}))
        self.assertEqual(self.events(), before)

    def test_public_cancellation_blocks_context_without_a_run(self):
        self.arrange_intake()
        _, self.turn = submit_function_tool_cli_turn(**self.intake)
        arguments = dict(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        cancelled = self.sessions.cancel_turn(**arguments)
        self.assertEqual(cancelled.turn.state, "cancellation_requested")
        self.assertTrue(self.sessions.cancel_turn(**arguments).duplicate)
        with patch.object(
            MessageContentReader, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(context.FunctionToolTurnContextUnavailable):
                self.prepare_context()
            read.assert_not_called()
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_failure_after_foreground_claim_rolls_back_acceptance_and_receipt(self):
        self.arrange_intake()
        before = self.events()
        claim = submission.claim_turn_in_current_transaction
        reached = []

        def fail_after_claim(**arguments):
            claim(**arguments)
            reached.append(True)
            raise OSError("injected after foreground claim")

        with (
            patch.object(submission, "claim_turn_in_current_transaction", fail_after_claim),
            self.assertRaises(AgentSessionUnavailable),
        ):
            submit_function_tool_cli_turn(**self.intake)
        self.assertEqual(reached, [True])
        self.assertEqual(self.events(), before)
        self.assertEqual(self.sessions.get_session(session_id=self.intake["session_id"]).turns, ())
        accepted, claimed = submit_function_tool_cli_turn(**self.intake)
        self.assertFalse(accepted.duplicate)
        self.assertIsNotNone(claimed)

    def test_lost_commit_acknowledgement_allows_inspection_but_no_second_claim(self):
        self.arrange_intake()
        transaction = _PersonalSubmissionOwner.transaction

        @contextmanager
        def lose_acknowledgement(*arguments, **options):
            with transaction(*arguments, **options) as selected:
                yield selected
            raise TransactionOutcomeUnknownError("injected acceptance acknowledgement loss")

        with (
            patch.object(_PersonalSubmissionOwner, "transaction", lose_acknowledgement),
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            submit_function_tool_cli_turn(**self.intake)
        before = self.events()
        duplicate, claimed = submit_function_tool_cli_turn(**self.intake)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.state, "running")
        self.assertIsNone(claimed)
        self.assertEqual(self.events(), before)
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_foreign_service_store_is_rejected_before_private_object_write(self):
        self.arrange_intake()
        with tempfile.TemporaryDirectory() as directory:
            foreign_home = ensure_home(Path(directory)).resolve()
            initialize_selected_core(foreign_home)
            foreign_storage = self.enterContext(select_core_storage(foreign_home))
            foreign_provider = foreign_storage.conversation_storage()
            foreign = AgentSessionService(
                app_home=self.home,
                plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
                storage_provider=foreign_provider,
            )
            with foreign_provider.session(readonly=True) as session:
                before_foreign = session.events.list_events()
            before = self.events()
            with patch.object(
                self.content_store_type(foreign_provider),
                "publish",
                side_effect=AssertionError("private content"),
            ) as write:
                with self.assertRaises(AgentSessionUnavailable):
                    submit_function_tool_cli_turn(**(self.intake | {"service": foreign}))
                write.assert_not_called()
            self.assertEqual(self.events(), before)
            with foreign_provider.session(readonly=True) as session:
                self.assertEqual(session.events.list_events(), before_foreign)

    def test_missing_private_ownership_blocks_acceptance_before_object_write(self):
        from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
            require_personal_scope,
        )
        from tests.support.agents.inputs.recovery import remove_intake_projection

        self.arrange_intake()
        session_id = self.intake["session_id"]
        with self.provider.session() as session, session.transaction():
            principal = require_personal_scope(session)
            self.assertIsNotNone(session.ownership.get_owned(session_id, principal))
            remove_intake_projection(
                session, table="resource_ownerships", key="resource_id", identity=session_id
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.ownership.get_owned(session_id, principal))
        before = self.events()
        with patch.object(
            self.content_store_type(),
            "publish",
            side_effect=AssertionError("private content"),
        ) as write:
            with self.assertRaises(AgentSessionError):
                submit_function_tool_cli_turn(**self.intake)
            write.assert_not_called()
        self.assertEqual(self.events(), before)

    def test_ordinary_chat_intake_cannot_silently_select_a_function_tool_profile(self):
        self.arrange_intake()
        before = self.events()
        with self.assertRaises(AgentSessionConflict):
            self.sessions.submit_turn(
                session_id=self.intake["session_id"],
                preset_id=self.profile.record.preset_id,
                preset_revision=self.profile.record.revision,
                model_id=None,
                text_blocks=("Do not switch execution profiles implicitly.",),
                command_origin="local.cli",
                authority_scope=f"app_home:{self.home}",
                idempotency_key=str(uuid4()),
            )
        self.assertEqual(self.events(), before)

    def test_invalid_attachment_inputs_are_rejected_before_content_write(self):
        self.arrange_intake()
        before = self.events()
        with patch.object(self.content_store_type(), "publish") as store:
            for attachments, confirmed in ((None, False), ((), 0), ((), True), ((object(),), True)):
                with (
                    self.subTest(attachments=attachments, confirmed=confirmed),
                    self.assertRaises(AgentSessionConflict),
                ):
                    submit_function_tool_cli_turn(
                        **self.intake,
                        attachments=attachments,
                        attachment_egress_confirmed=confirmed,
                    )
            store.assert_not_called()
        self.assertEqual(self.events(), before)

    def test_competing_profile_commit_before_writer_blocks_acceptance(self):
        self.arrange_intake()
        transaction = _PersonalSubmissionOwner.transaction
        before_turns = self.sessions.get_session(session_id=self.intake["session_id"]).turns

        @contextmanager
        def change_profile(*arguments, **options):
            with self.reopen().session() as session:
                fixture.preset_service(session).replace(
                    preset_id=self.preset.preset_id,
                    expected_revision=self.preset.revision,
                    document=replace(self.document, display_name="Changed before writer"),
                    timestamp=TIME,
                    **ORIGIN,
                )
            with transaction(*arguments, **options) as selected:
                yield selected

        with (
            patch.object(_PersonalSubmissionOwner, "transaction", change_profile),
            patch.object(self.content_store_type(), "publish") as store,
            self.assertRaises(AgentSessionConflict),
        ):
            submit_function_tool_cli_turn(**self.intake)
        store.assert_not_called()
        self.assertEqual(
            self.sessions.get_session(session_id=self.intake["session_id"]).turns, before_turns
        )

    def web_roles(self):
        origin, scope = "http://127.0.0.1:18873", f"app_home:{self.home}"
        generation = self.mounted.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        presenter = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        self.web_session = presenter
        roles = self.enterContext(
            prepare_function_tool_web_roles(
                **self.arguments(),
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
                verified_authority_scope=scope,
                shell_origin=origin,
                presenter_registry=registry,
                presenter_session_id=presenter.presenter_session_id,
            )
        )
        return roles, registry

    def submit_web(self, roles):
        return submit_function_tool_web_turn(
            **{key: value for key, value in self.intake.items() if key != "profile"}, roles=roles
        )

    def prepare_web_context(self, roles, claimed, *, per_operation=False):
        predicates = test_consent.values.payloads(self.document.execution_profile)[1][
            "computer_predicates"
        ]
        if per_operation:
            for predicate in predicates:
                predicate["approval_requirement"] = "per_operation"
        return context.prepare_function_tool_web_turn(
            roles=roles,
            claimed=claimed,
            computer_predicates=predicates,
        )

    def test_public_web_intake_retains_presenter_through_context_and_consent(self):
        self.arrange_intake()
        roles, _ = self.web_roles()
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        grants.authorize_all(**(self.command(grants.inspect()) | {"command_origin": "local.http"}))
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.command_origin, "local.http")
        self.assertEqual(claimed.web_presenter_session_id, roles._surface.presenter_session_id)
        prepared = self.prepare_web_context(roles, claimed)
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        plan = prepared.prepare_result.plan.payload
        self.assertEqual(plan["presenter_session_id"], claimed.web_presenter_session_id)
        self.assertEqual(plan["command_origin"], claimed.command_origin)
        self.assertEqual(
            tuple(block["text"] for block in plan["request"]["goal"]), self.intake["text_blocks"]
        )
        before = self.events()
        duplicate, new_claim = self.submit_web(roles)
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(new_claim)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    @contextmanager
    def require_no_borrow_during_native_writer(self):
        from branespace.data_layer.common.transactions.connections import ConnectionOwner

        with self.provider.session(readonly=True) as reader:
            native = type(reader.transactions)
        transaction, lease = native.transaction, ConnectionOwner.lease
        writers, active, acquisitions = [], [], []

        @contextmanager
        def tracked_writer(owner, *arguments, **options):
            with transaction(owner, *arguments, **options) as scope:
                writers.append(owner)
                active.append(owner)
                try:
                    yield scope
                finally:
                    active.pop()

        @contextmanager
        def no_borrowing(owner, *arguments, **options):
            acquisitions.append(owner)
            self.assertFalse(
                active, "Profile validation borrowed storage while holding its native writer"
            )
            with lease(owner, *arguments, **options) as connection:
                yield connection

        with (
            patch.object(native, "transaction", tracked_writer),
            patch.object(ConnectionOwner, "lease", no_borrowing),
        ):
            yield
        self.assertTrue(writers)
        self.assertTrue(acquisitions)

    def test_web_context_checks_profile_on_its_held_writer(self):
        self.arrange_intake()
        roles, _ = self.web_roles()
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        grants.authorize_all(**(self.command(grants.inspect()) | {"command_origin": "local.http"}))
        _, claimed = self.submit_web(roles)
        with self.require_no_borrow_during_native_writer():
            prepared = self.prepare_web_context(roles, claimed)
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        self.assertEqual(self.source.requests(), [])

    def test_web_presenter_loss_inside_writer_rolls_back_acceptance(self):
        self.arrange_intake()
        content_store = self.content_store_type()
        store, claim = content_store.publish, submission.claim_turn_in_current_transaction
        for stage in ("content", "claim"):
            with self.subTest(stage=stage):
                roles, registry = self.web_roles()

                def lose_after_content(
                    *arguments, fault_stage=stage, presenter_registry=registry, **options
                ):
                    result = store(*arguments, **options)
                    if fault_stage == "content":
                        presenter_registry.close()
                    return result

                def lose_after_claim(
                    *, fault_stage=stage, presenter_registry=registry, **arguments
                ):
                    result = claim(**arguments)
                    if fault_stage == "claim":
                        presenter_registry.close()
                    return result

                before = self.events()
                with (
                    patch.object(content_store, "publish", lose_after_content),
                    patch.object(submission, "claim_turn_in_current_transaction", lose_after_claim),
                    self.assertRaises(AgentSessionError),
                ):
                    self.submit_web(roles)
                self.assertEqual(self.events(), before)
                self.assertEqual(
                    self.sessions.get_session(session_id=self.intake["session_id"]).turns, ()
                )
        roles, _ = self.web_roles()
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)

    def test_foreign_or_lost_web_presenter_cannot_read_private_context(self):
        self.arrange_intake()
        roles, registry = self.web_roles()
        _, claimed = self.submit_web(roles)
        foreign, _ = self.web_roles()
        before = self.events()
        with patch.object(
            MessageContentReader, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(context.FunctionToolTurnContextUnavailable):
                self.prepare_web_context(foreign, claimed)
            registry.close()
            with self.assertRaises(context.FunctionToolTurnContextUnavailable):
                self.prepare_web_context(roles, claimed)
            read.assert_not_called()
        self.assertEqual(self.events(), before)

    def test_web_acceptance_checks_profile_on_its_held_writer(self):
        self.arrange_intake()
        roles, _ = self.web_roles()
        with self.require_no_borrow_during_native_writer():
            result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.state.value, "running")
        self.assertEqual(self.source.requests(), [])


class SQLiteIntakeTests(IntakeContract, unittest.TestCase):
    engine = "sqlite"
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLIntakeTests(IntakeContract, unittest.TestCase):
    engine = "postgresql"
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen
