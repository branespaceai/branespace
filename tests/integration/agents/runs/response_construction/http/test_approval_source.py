from __future__ import annotations

import copy
import os
import pickle
import select
import signal
import tempfile
import unittest
import warnings
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial import (
    approval_abandon as approval_abandon,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    approved_session_handoff as approval_handoff,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    PreparedLocalHttpSequentialResponseConstructionRun,
    PreparedSequentialRunResponseConstructionInitialChallenge,
    _open_approved_sequential_response_construction_initial_challenge,
    _open_prepared_local_http_sequential_response_construction_run,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt,
    prepare_durable_sequential_run_response_construction_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.owner import (
    PreparedSequentialRunResponseConstructionComposition,
    _InitialChallengeRegistrationCustody,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session,
)
from branespace.app.services.agents.runs.sequential.http.construction.ceremony import (
    _preflight_local_http_response_construction_start,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _local_http_surface,
    _SequentialPreparationSurface,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    live_computer_challenge_transition,
    reconcile_live_computer_challenge_owner,
    register_sequential_live_computer_challenge_owner,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionChallengeTokenCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    new_prepared_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationState,
)
from tests.integration.agents.runs.response_construction.preparation.test_preparation import (
    _HANDLER_SOURCE,
    _prepare,
)
from tests.integration.agents.runs.sequential.admission.test_http_preparation import (
    _SHELL_ORIGIN,
    _web_presenter,
    _WebPresenter,
)
from tests.support.agents.sequential.runtime import (
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)

_FIXED = "selected v2 initial Run challenge is unavailable."
_GOAL = "selected-v2-http-source-private-goal-13f682de"
_PREDICATES = (
    {
        "schema_id": "computer.execute.predicate.run_delegated.v1",
        "schema_version": 1,
        "predicate_ordinal": 1,
        "approval_requirement": "run_delegated",
        "predicate_kind": "exact_executable",
        "executable": "/bin/printf",
    },
)


class SequentialResponseConstructionHttpApprovalSourceTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "fork"), "requires fork")
    def test_forked_admission_rejects_before_inherited_approved_lock(self) -> None:
        with _arranged_http_source() as arranged:
            destination, command_input = _published_http_approval(arranged)
            snapshot = (
                destination._state,
                destination._source,
                destination._session_handoff,
                destination._token_custody,
                destination._token_custody.claimed,
            )
            read_fd, write_fd = os.pipe()
            destination._lock.acquire()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                child_pid = os.fork()
            if child_pid == 0:
                os.close(read_fd)
                try:
                    admitted = destination._admits_local_http_start(
                        app_home=arranged.fixture.app_home,
                        command_input=command_input,
                    )
                    outcome = b"wrong-admit" if admitted else b"rejected"
                except BaseException:
                    outcome = b"wrong-error"
                with suppress(BaseException):
                    os.write(write_fd, outcome)
                os._exit(0)
            os.close(write_fd)
            try:
                ready, _, _ = select.select([read_fd], [], [], 2.0)
                if not ready:
                    os.kill(child_pid, signal.SIGKILL)
                    self.fail("forked admission blocked on the inherited Approved lock")
                self.assertEqual(os.read(read_fd, 64), b"rejected")
            finally:
                destination._lock.release()
                os.close(read_fd)
                os.waitpid(child_pid, 0)
            self.assertEqual(
                (
                    destination._state,
                    destination._source,
                    destination._session_handoff,
                    destination._token_custody,
                    destination._token_custody.claimed,
                ),
                snapshot,
            )
            self.assertTrue(
                destination._admits_local_http_start(
                    app_home=arranged.fixture.app_home,
                    command_input=command_input,
                )
            )
            with suppress(BaseException):
                arranged.source._complete_approval_abandon(destination)

    def test_preopened_source_survives_status_return_and_replays_approval_session_ack(self) -> None:
        with _arranged_http_source(interrupt_after_status=True) as arranged:
            source = arranged.source
            destination = _open_approved_sequential_response_construction_initial_challenge()
            for copier in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    copier(source)
            self.assertEqual(source._state, "ready")
            self.assertIs(source._registration_source, arranged.registration)
            self.assertEqual(
                source._prepare_result.plan.payload["command_origin"],
                "local.http",
            )

            borrowed = source._bind_for_verified_approval(destination)
            self.assertEqual(borrowed[0], arranged.fixture.app_home)
            self.assertIs(borrowed[1], arranged.prepare_result)
            self.assertIs(borrowed[2], arranged.prepared)
            self.assertFalse(borrowed[-1])
            self.assertIs(
                source._bind_for_verified_approval(destination)[1], arranged.prepare_result
            )

            receipt = apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
                app_home=arranged.fixture.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.fixture.app_home, arranged.fixture.mounted_runtime.loading_result
                ),
                expected_history=None,
                expected=arranged.prepared.challenge,
                prepare_result=arranged.prepare_result,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at=_later(arranged.prepared.challenge.payload["issued_at"], 1),
            )
            approved = receipt.challenge
            self.assertIs(approved.state, SequentialRunSupervisedChallengeState.APPROVED)

            with self.assertRaises(KeyboardInterrupt):
                source._deposit_approved(destination, approved)
                raise KeyboardInterrupt
            source._deposit_approved(destination, approved)
            self.assertEqual(destination._state, "deposited")
            with self.assertRaises(KeyboardInterrupt):
                source._publish_approved(destination)
                raise KeyboardInterrupt
            source._publish_approved(destination)
            self.assertEqual(source._state, "approved_published")
            self.assertEqual(destination._state, "published")

            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=_later(approved.payload["approved_at"], 1),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=destination,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "initialized")
            live = handoff.claim_initialized()
            self.assertIs(handoff.claim_initialized(), live)
            exact_scrub = approval_handoff._scrub_source

            def interrupted(owner: object) -> None:
                exact_scrub(owner)
                raise KeyboardInterrupt

            with (
                patch.object(approval_handoff, "_scrub_source", side_effect=interrupted),
                self.assertRaisesRegex(RuntimeError, f"^{_FIXED}$"),
            ):
                handoff.acknowledge_initialized(live)
            handoff.acknowledge_initialized(live)
            self.assertEqual(source._state, "acknowledged")
            self.assertEqual(destination._state, "acknowledged")
            self.assertIsNone(source._registration_source)
            self.assertIsNone(source._prepare_result)
            self.assertIsNone(destination._token_custody)
            with suppress(BaseException):
                live._revoke_after_execution()

    def test_http_abandon_requires_cleanup_proof_and_replays_terminal_scrub(self) -> None:
        with _arranged_http_source() as arranged:
            source = arranged.source
            destination = _open_approved_sequential_response_construction_initial_challenge()
            source._bind_for_verified_approval(destination)
            exact_cleanup = approval_abandon._drive_prepared_source_cleanup

            def interrupted_cleanup(owner: object) -> None:
                if not exact_cleanup(owner):
                    raise AssertionError("exact selected-v2 cleanup was not proven")
                raise KeyboardInterrupt

            with (
                patch.object(
                    approval_abandon,
                    "_drive_prepared_source_cleanup",
                    side_effect=interrupted_cleanup,
                ),
                self.assertRaisesRegex(RuntimeError, f"^{_FIXED}$"),
            ):
                source._complete_approval_abandon(destination)
            self.assertIs(source._approval_destination, destination)
            exact_scrub = approval_handoff._scrub_destination

            def interrupted(owner: object) -> None:
                exact_scrub(owner)
                raise KeyboardInterrupt

            with (
                patch.object(approval_handoff, "_scrub_destination", side_effect=interrupted),
                self.assertRaisesRegex(RuntimeError, f"^{_FIXED}$"),
            ):
                source._complete_approval_abandon(destination)
            source._complete_approval_abandon(destination)
            self.assertEqual(source._state, "abandoned")
            self.assertEqual(destination._state, "abandoned")
            self.assertIsNone(source._prepare_result)
            self.assertIsNone(destination._source)


def _published_http_approval(
    arranged: _HttpArrangement,
) -> tuple[object, SequentialHttpConstructionStartIdempotencyInput]:
    source = arranged.source
    destination = _open_approved_sequential_response_construction_initial_challenge()
    source._bind_for_verified_approval(destination)
    approved = (
        apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
            app_home=arranged.fixture.app_home,
            storage_provider=runtime_storage_provider(
                arranged.fixture.app_home, arranged.fixture.mounted_runtime.loading_result
            ),
            expected_history=None,
            expected=arranged.prepared.challenge,
            prepare_result=arranged.prepare_result,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            transitioned_at=_later(arranged.prepared.challenge.payload["issued_at"], 1),
        ).challenge
    )
    source._deposit_approved(destination, approved)
    source._publish_approved(destination)
    command_input = _preflight_local_http_response_construction_start(
        source=source,
        destination=destination,
        challenge_packet=arranged.prepare_result.challenge_packet,
        verified_authority_scope=approved.payload["authority_scope"],
        now=_later(approved.payload["approved_at"], 1),
    )
    return destination, command_input


@contextmanager
def _arranged_http_source(
    *,
    interrupt_after_status: bool = False,
    memory_mode: str = "disabled",
) -> Iterator[_HttpArrangement]:
    with (
        tempfile.TemporaryDirectory() as temporary,
        sequential_runtime_fixture(
            Path(temporary),
            handler_source=_HANDLER_SOURCE,
            goal_text=_GOAL,
            memory_mode=memory_mode,
            with_response_construction_provider=True,
        ) as fixture,
        _web_presenter(fixture) as presenter,
    ):
        surface = _http_surface(fixture, presenter=presenter)
        source = _open_prepared_local_http_sequential_response_construction_run()
        preparation = _prepare(
            fixture,
            provider_ids=(RESPONSE_CONSTRUCTION_PROVIDER_ID,),
            memory_mode=memory_mode,
            surface=surface,
        )
        composition = preparation.attempt.claim_prepared()
        if type(composition) is not PreparedSequentialRunResponseConstructionComposition:
            raise AssertionError("selected-v2 HTTP composition was not retained")
        registration = composition._claim_for_initial_challenge(surface=surface)
        if type(registration) is not _InitialChallengeRegistrationCustody:
            raise AssertionError("selected-v2 HTTP registration custody was not retained")
        source._bind_preparation_registration(registration=registration)
        try:
            if interrupt_after_status:
                status = _produce_http_source(
                    source=source,
                    registration=registration,
                    surface=surface,
                )
                if (
                    status
                    is not SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
                ):
                    raise AssertionError("selected-v2 HTTP producer did not prepare")
                raise KeyboardInterrupt
            _produce_http_source(
                source=source,
                registration=registration,
                surface=surface,
            )
        except KeyboardInterrupt:
            if not interrupt_after_status:
                raise
        if source._state != "ready":
            raise AssertionError("caller-retained HTTP source did not survive producer return")
        preparation.attempt.acknowledge_registration(
            prepared=composition,
            registration=registration,
        )
        arranged = _HttpArrangement(
            fixture=fixture,
            source=source,
            registration=registration,
            prepare_result=source._prepare_result,
            prepared=source._prepared_challenge,
        )
        try:
            yield arranged
        finally:
            with suppress(BaseException):
                challenge_service._revoke_registered(
                    app_home=fixture.app_home,
                    registered=arranged.prepared.challenge,
                )


def _produce_http_source(
    *,
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    registration: _InitialChallengeRegistrationCustody,
    surface: _SequentialPreparationSurface,
) -> SequentialRunResponseConstructionInitialChallengePreparationState:
    inputs = registration._borrow_for_initial_challenge(surface=surface)
    challenge = new_prepared_sequential_run_response_construction_challenge(
        inputs.prepare_result,
        physical_resource_lock_id=inputs.binding.computer_binding["physical_resource_lock_id"],
    )
    with live_computer_challenge_transition(
        app_home=inputs.app_home,
        authority_scope=challenge.payload["authority_scope"],
        physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
    ):
        persisted = prepare_durable_sequential_run_response_construction_challenge(
            app_home=inputs.app_home,
            **inputs.currentness._storage_inputs(inputs.app_home),
            challenge=challenge,
            now=inputs.issued_at,
        )
        if persisted.state is not SequentialRunChallengePreparationState.PREPARED:
            raise AssertionError("selected-v2 HTTP durable challenge was not prepared")
        reconcile_live_computer_challenge_owner(
            app_home=inputs.app_home,
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        )
        token = SequentialRunResponseConstructionChallengeTokenCustody(
            prepare_result=inputs.prepare_result,
            prepared_challenge=persisted.challenge,
        )
        registry_owner = challenge_service._mint_initial_registry_owner(
            currentness=inputs.currentness,
            memory_owner=inputs.memory_owner,
        )
        register_sequential_live_computer_challenge_owner(
            app_home=inputs.app_home,
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
            challenge_id=challenge.challenge_id,
            expires_at=challenge.payload["expires_at"],
            owner=registry_owner,
            utc_clock=lambda: datetime.now(UTC),
        )
        prepared = PreparedSequentialRunResponseConstructionInitialChallenge(
            state=SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
            challenge=persisted.challenge,
            token_custody=token,
            live_currentness=inputs.currentness,
            memory_owner=inputs.memory_owner,
        )
        source._deposit_registered_preparation(
            registration=registration,
            app_home=inputs.app_home,
            prepare_result=inputs.prepare_result,
            prepared_challenge=prepared,
            binding=inputs.binding,
            authority_scope=inputs.outer_authority,
            computer_policy=inputs.computer_policy,
            computer_limits=inputs.computer_limits,
            memory_owner=inputs.memory_owner,
        )
        registration.transfer_after_registered()
        source._publish_registered_preparation(registration=registration)
    return SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED


def _http_surface(
    fixture: SequentialRuntimeFixture,
    *,
    presenter: _WebPresenter,
) -> _SequentialPreparationSurface:
    return _local_http_surface(
        verified_authority_scope=f"app_home:{fixture.app_home}",
        shell_origin=_SHELL_ORIGIN,
        presenter_registry=presenter.registry,
        presenter_session_id=presenter.session.presenter_session_id,
        computer_predicates=_PREDICATES,
    )


def _later(value: str, seconds: int) -> str:
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return (parsed + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


class _HttpArrangement:
    __slots__ = ("fixture", "prepare_result", "prepared", "registration", "source")

    def __init__(
        self,
        *,
        fixture: SequentialRuntimeFixture,
        source: PreparedLocalHttpSequentialResponseConstructionRun,
        registration: _InitialChallengeRegistrationCustody,
        prepare_result: object,
        prepared: object,
    ) -> None:
        self.fixture = fixture
        self.source = source
        self.registration = registration
        self.prepare_result = prepare_result
        self.prepared = prepared


if __name__ == "__main__":
    unittest.main()
