from __future__ import annotations

import copy
import pickle
import tempfile
import unittest
from pathlib import Path
from threading import RLock, Thread
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    PreparedLocalCliSequentialResponseConstructionRun,
    _mint_prepared_local_cli_sequential_response_construction_run,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agents.runs.sequential.construction.production.launch_owner import (
    _open_sequential_response_construction_production_launch_owner,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    consumed_live as consumed_live_module,
)
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
    _SequentialRunResponseConstructionConsumedLiveIdentityFacts,
    _SequentialRunResponseConstructionOperationFacts,
    _SequentialRunResponseConstructionOperationSeal,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
)
from tests.integration.agents.runs.response_construction.sessions.test_initialization import (
    _approved,
    _initialize,
)

_FIXED_CHALLENGE_ERROR = "selected v2 initial Run challenge is unavailable."
_FIXED_LIVE_ERROR = "selected v2 consumed live Run custody is unavailable."


def _initialized_live(approved: object, *, now: str):
    with patch.object(SQLiteConversationSession, "transaction_utc_timestamp", return_value=now):
        result, handoff = _initialize(approved)
    if result.state != "initialized":
        raise AssertionError("selected-v2 session was not initialized")
    live = handoff.claim_initialized()
    handoff.acknowledge_initialized(live)
    return live


def _claimed_launch(live: SequentialRunResponseConstructionConsumedLiveCustody):
    destination = _open_sequential_response_construction_production_launch_owner()
    live._claim_for_worker_launch(destination=destination)
    destination._claim_for_preparation()
    return destination._preparation_inputs()


class _CancelOnSecondEntryLock:
    def __init__(self) -> None:
        self._lock = RLock()
        self._entries = 0

    def __enter__(self) -> None:
        self._entries += 1
        if self._entries == 2:
            raise KeyboardInterrupt
        self._lock.acquire()

    def __exit__(self, *_error: object) -> None:
        self._lock.release()


class SequentialResponseConstructionConsumedLiveSecurityTests(unittest.TestCase):
    def test_bad_mint_does_not_burn_exact_claim_and_rejections_are_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            arranged.currentness._prepared_owner_claimed = False
            copied_authority = SequentialAgentRunAuthorityScope(arranged.authority_scope.payload)
            bad_error = self._mint_error(arranged, authority_scope=copied_authority)
            self._assert_fixed_error_graph(
                bad_error,
                fixed=_FIXED_CHALLENGE_ERROR,
                arranged=arranged,
            )
            self.assertFalse(arranged.currentness._prepared_owner_claimed)

            owner = _mint_prepared_local_cli_sequential_response_construction_run(
                app_home=arranged.base.app_home,
                prepare_result=arranged.prepare_result,
                prepared_challenge=arranged.prepared,
                binding=arranged.binding,
                authority_scope=arranged.authority_scope,
                computer_policy=arranged.owner._computer_policy,
                computer_limits=arranged.owner._computer_limits,
            )
            self.assertIs(type(owner), PreparedLocalCliSequentialResponseConstructionRun)
            duplicate_error = self._mint_error(
                arranged,
                authority_scope=arranged.authority_scope,
            )
            self._assert_fixed_error_graph(
                duplicate_error,
                fixed=_FIXED_CHALLENGE_ERROR,
                arranged=arranged,
            )

    def test_transfer_clears_packet_and_operation_authority_is_opaque_one_use(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            self.assertEqual(approved._state, "published")
            self.assertIs(approved._source, arranged.owner)
            self.assertIs(arranged.owner._approval_destination, approved)
            live = _initialized_live(approved, now=arranged.postapproval_at)
            self.assertIs(type(live), SequentialRunResponseConstructionConsumedLiveCustody)
            self.assertEqual(arranged.owner._state, "acknowledged")
            self.assertEqual(approved._state, "acknowledged")
            for retired in (arranged.owner, approved):
                for name in (
                    "_app_home",
                    "_authority_scope",
                    "_binding",
                    "_computer_limits",
                    "_computer_policy",
                    "_memory_owner",
                ):
                    self.assertIsNone(getattr(retired, name))
            self.assertIsNone(arranged.owner._prepare_result)
            self.assertIsNone(arranged.owner._prepared_challenge)
            self.assertIsNone(approved._challenge)
            self.assertIsNone(approved._token_custody)
            self.assertIsNone(approved._currentness)
            self.assertTrue(arranged.prepared.token_custody.claimed)
            self.assertIsNone(arranged.prepared.token_custody._prepare_result)
            self.assertIsNone(arranged.prepared.token_custody._prepared_challenge)
            self.assertIsNone(arranged.currentness._composition)
            self.assertIsNone(arranged.currentness._mounted_loading_result)
            token = arranged.prepare_result.challenge_packet.challenge_token
            self._assert_token_free_owned_graph(
                live,
                prepare_result=arranged.prepare_result,
                token=token,
            )
            live._require_command_origin_for_production_owner(expected="local.cli")
            with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                live._require_command_origin_for_production_owner(expected="local.http")
            identity_errors: list[BaseException] = []

            def wrong_thread_identity_claim() -> None:
                try:
                    live._claim_identity_facts()
                except BaseException as error:
                    identity_errors.append(error)

            identity_worker = Thread(target=wrong_thread_identity_claim)
            identity_worker.start()
            identity_worker.join()
            self.assertEqual(len(identity_errors), 1)
            self.assertEqual(str(identity_errors[0]), _FIXED_LIVE_ERROR)
            identity = live._claim_identity_facts()
            self.assertIs(
                type(identity),
                _SequentialRunResponseConstructionConsumedLiveIdentityFacts,
            )
            self.assertEqual(identity.challenge_id, arranged.prepared.challenge.challenge_id)
            self.assertEqual(identity.run_id, live._launch.consumed_challenge.payload["run_id"])
            self.assertEqual(identity.memory_mode, "disabled")
            self.assertEqual(identity.command_origin, "local.cli")
            for copier in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.subTest(copier=copier.__name__), self.assertRaises(TypeError):
                    copier(identity)
            with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                live._claim_identity_facts()

            launch, session_claim, memory = _claimed_launch(live)
            self.assertIsNone(memory)
            self.assertEqual(
                session_claim.run.id,
                launch.consumed_challenge.payload["run_id"],
            )
            self.assertEqual(
                launch.computer_plan.payload["delegation_expires_at"],
                session_claim.delegation.scope.expires_at,
            )
            self.assertEqual(
                launch.computer_plan.payload["safe_resource_descriptor"],
                launch.computer._prepared_resource_for_currentness().mounted_resource.descriptor.payload,
            )
            self.assertIsNone(live._launch)
            seal = live._claim_for_response_construction()
            self.assertIs(type(seal), _SequentialRunResponseConstructionOperationSeal)
            self.assertEqual(live._state, "revoked")
            for cleared in ("_launch", "_session", "_memory", "_identity", "_operation"):
                self.assertIsNone(getattr(live, cleared))
            with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                live._claim_for_response_construction()
            for copier in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.subTest(copier=copier.__name__), self.assertRaises(TypeError):
                    copier(seal)

            errors: list[BaseException] = []

            def wrong_thread_claim() -> None:
                try:
                    seal._claim_for_operation_adapter()
                except BaseException as error:
                    errors.append(error)

            worker = Thread(target=wrong_thread_claim)
            worker.start()
            worker.join()
            self.assertEqual(len(errors), 1)
            self.assertEqual(str(errors[0]), _FIXED_LIVE_ERROR)
            facts = seal._claim_for_operation_adapter()
            self.assertIs(type(facts), _SequentialRunResponseConstructionOperationFacts)
            self.assertFalse(hasattr(facts, "request"))
            self.assertFalse(hasattr(facts, "prepare_result"))
            self._assert_token_free_owned_graph(
                facts,
                prepare_result=arranged.prepare_result,
                token=token,
            )
            with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                seal._claim_for_operation_adapter()
            live._revoke_after_execution()

    def test_operation_seal_cannot_be_forged(self) -> None:
        with self.assertRaisesRegex(TypeError, f"^{_FIXED_LIVE_ERROR}$"):
            _SequentialRunResponseConstructionOperationSeal(
                _guard=object(),
                facts=object(),  # type: ignore[arg-type]
            )
        with self.assertRaisesRegex(TypeError, f"^{_FIXED_LIVE_ERROR}$"):
            _SequentialRunResponseConstructionConsumedLiveIdentityFacts(
                _guard=object(),
                challenge_id="challenge",
                invocation_id="invocation",
                job_id="job",
                run_id="run",
                delegation_id="delegation",
                memory_mode="disabled",
                command_origin="local.cli",
            )

    def test_ready_revoke_quarantines_when_provider_revoke_is_interrupted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            live = _initialized_live(approved, now=arranged.postapproval_at)
            computer = live._launch.computer
            with patch.object(
                type(computer),
                "_revoke_initial_challenge_preparation",
                autospec=True,
                side_effect=KeyboardInterrupt,
            ) as revoke:
                live._revoke_after_execution()
            revoke.assert_called_once_with(computer)
            self.assertEqual(live._state, "revoked")
            self.assertIsNone(live._launch)
            self.assertIsNone(live._operation)

    def test_failed_ready_revoke_retains_custody_for_exact_retry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            live = _initialized_live(approved, now=arranged.postapproval_at)
            launch = live._launch
            with patch.object(
                consumed_live_module,
                "_revoke_initial_computer_or_quarantine_evidence_attempt",
                side_effect=[(False, False), (True, False)],
            ) as cleanup:
                with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                    live._revoke_after_execution()
                self.assertEqual(live._state, "cleanup_pending")
                self.assertIs(live._launch, launch)
                self.assertIsNotNone(live._operation)
                live._revoke_after_execution()
            self.assertEqual(cleanup.call_count, 2)
            self.assertEqual(live._state, "revoked")
            self.assertIsNone(live._launch)
            self.assertIsNone(live._operation)

    def test_failed_session_deposit_retains_same_destination_for_retry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            live = _initialized_live(approved, now=arranged.postapproval_at)
            launch = live._launch
            session = live._session
            destination = _open_sequential_response_construction_production_launch_owner()
            with patch.object(
                type(session),
                "_deposit_response_construction_worker_launch_claim",
                autospec=True,
                side_effect=RuntimeError("session deposit failed"),
            ):
                with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                    live._claim_for_worker_launch(destination=destination)
                self.assertIs(live._launch_destination, destination)
                self.assertIs(live._launch, launch)
                with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                    live._revoke_after_execution()
            live._claim_for_worker_launch(destination=destination)
            destination._claim_for_preparation()
            claimed_launch, claimed_session, memory = destination._preparation_inputs()
            self.assertIs(claimed_launch, launch)
            self.assertIsNone(memory)
            self.assertEqual(claimed_session.run.id, launch.consumed_challenge.payload["run_id"])

    def test_registry_cleanup_is_cross_thread_and_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            live = _initialized_live(approved, now=arranged.postapproval_at)
            errors: list[BaseException] = []

            def revoke_from_registry_thread() -> None:
                try:
                    live._revoke_for_live_challenge_registry()
                except BaseException as error:
                    errors.append(error)

            with patch.object(
                consumed_live_module,
                "_revoke_initial_computer_or_quarantine_evidence_attempt",
                side_effect=[(False, False), (True, False)],
            ) as cleanup:
                first = Thread(target=revoke_from_registry_thread)
                first.start()
                first.join()
                self.assertEqual(len(errors), 1)
                self.assertEqual(str(errors[0]), _FIXED_LIVE_ERROR)
                self.assertEqual(live._state, "cleanup_pending")
                second = Thread(target=revoke_from_registry_thread)
                second.start()
                second.join()
            self.assertEqual(cleanup.call_count, 2)
            self.assertEqual(live._state, "revoked")
            self.assertIsNone(live._launch)

    def test_registry_cleanup_tracks_computer_and_memory_independently(self) -> None:
        for failing_resource in ("computer", "memory"):
            with (
                self.subTest(failing_resource=failing_resource),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                approved = _approved(arranged)
                live = _initialized_live(approved, now=arranged.postapproval_at)
                memory = object.__new__(SequentialResponseConstructionBoundMemoryRunCustody)
                live._memory = memory
                live._memory_cleanup_complete = False
                errors: list[BaseException] = []

                def revoke_from_registry_thread(
                    live_owner: SequentialRunResponseConstructionConsumedLiveCustody = live,
                    recorded_errors: list[BaseException] = errors,
                ) -> None:
                    try:
                        live_owner._revoke_for_live_challenge_registry()
                    except BaseException as error:
                        recorded_errors.append(error)

                computer_effect = (
                    [(False, False), (True, False)]
                    if failing_resource == "computer"
                    else [(True, False)]
                )
                memory_effect = (
                    [None]
                    if failing_resource == "computer"
                    else [RuntimeError("memory cleanup failed"), None]
                )
                with (
                    patch.object(
                        consumed_live_module,
                        "_revoke_initial_computer_or_quarantine_evidence_attempt",
                        side_effect=computer_effect,
                    ) as computer_revoke,
                    patch.object(
                        SequentialResponseConstructionBoundMemoryRunCustody,
                        "_revoke_for_live_challenge_registry",
                        side_effect=memory_effect,
                        create=True,
                    ) as memory_revoke,
                ):
                    first = Thread(target=revoke_from_registry_thread)
                    first.start()
                    first.join()
                    self.assertEqual(len(errors), 1)
                    self.assertEqual(str(errors[0]), _FIXED_LIVE_ERROR)
                    self.assertEqual(live._state, "cleanup_pending")
                    self.assertEqual(
                        live._computer_cleanup_complete,
                        failing_resource == "memory",
                    )
                    self.assertEqual(
                        live._memory_cleanup_complete,
                        failing_resource == "computer",
                    )

                    second = Thread(target=revoke_from_registry_thread)
                    second.start()
                    second.join()

                self.assertEqual(len(errors), 1)
                self.assertEqual(
                    computer_revoke.call_count,
                    2 if failing_resource == "computer" else 1,
                )
                self.assertEqual(
                    memory_revoke.call_count,
                    1 if failing_resource == "computer" else 2,
                )
                self.assertEqual(live._state, "revoked")
                self.assertIsNone(live._launch)
                self.assertIsNone(live._memory)

    def test_session_deposit_cancellation_is_recoverable_by_same_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            live = _initialized_live(approved, now=arranged.postapproval_at)
            session = live._session
            destination = _open_sequential_response_construction_production_launch_owner()
            with (
                patch.object(
                    type(session),
                    "_deposit_response_construction_worker_launch_claim",
                    autospec=True,
                    side_effect=KeyboardInterrupt,
                ),
                self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"),
            ):
                live._claim_for_worker_launch(destination=destination)
            self.assertIs(live._launch_destination, destination)
            self.assertIs(live._session, session)
            live._claim_for_worker_launch(destination=destination)
            destination._claim_for_preparation()
            self.assertEqual(live._state, "launched")

    def test_post_session_deposit_cancellation_keeps_both_exact_owners(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            live = _initialized_live(approved, now=arranged.postapproval_at)
            destination = _open_sequential_response_construction_production_launch_owner()
            real_deposit = type(destination)._deposit_consumed_live_worker_launch
            calls = 0

            def deposit_then_cancel(owner: object, **values: object) -> None:
                nonlocal calls
                calls += 1
                real_deposit(owner, **values)
                if calls == 1:
                    raise KeyboardInterrupt

            with patch.object(
                type(destination),
                "_deposit_consumed_live_worker_launch",
                autospec=True,
                side_effect=deposit_then_cancel,
            ):
                with self.assertRaisesRegex(RuntimeError, f"^{_FIXED_LIVE_ERROR}$"):
                    live._claim_for_worker_launch(destination=destination)
                self.assertIsNotNone(live._session_claim)
                self.assertEqual(destination._state, "deposited")
                live._claim_for_worker_launch(destination=destination)
            destination._claim_for_preparation()
            self.assertEqual(calls, 2)
            self.assertEqual(live._state, "launched")

    def _mint_error(
        self,
        arranged: object,
        *,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> TypeError:
        try:
            _mint_prepared_local_cli_sequential_response_construction_run(
                app_home=arranged.base.app_home,
                prepare_result=arranged.prepare_result,
                prepared_challenge=arranged.prepared,
                binding=arranged.binding,
                authority_scope=authority_scope,
                computer_policy=arranged.owner._computer_policy,
                computer_limits=arranged.owner._computer_limits,
            )
        except TypeError as error:
            return error
        raise AssertionError("selected-v2 mint unexpectedly succeeded")

    def _assert_fixed_error_graph(
        self,
        error: TypeError,
        *,
        fixed: str,
        arranged: object,
    ) -> None:
        self.assertEqual(str(error), fixed)
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        forbidden = (
            arranged.prepare_result,
            arranged.preflight,
            arranged.currentness,
            arranged.prepared,
        )
        traceback = error.__traceback__
        while traceback is not None:
            if "/branespace/branespace/" in traceback.tb_frame.f_code.co_filename:
                values = tuple(traceback.tb_frame.f_locals.values())
                self.assertFalse(any(value is secret for value in values for secret in forbidden))
                self.assertNotIn(str(arranged.base.app_home), repr(values))
            traceback = traceback.tb_next

    def _assert_token_free_owned_graph(
        self,
        root: object,
        *,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        token: SequentialRunChallengeToken,
    ) -> None:
        pending = [root]
        seen: set[int] = set()
        token_value = token.to_transport_value()
        while pending:
            current = pending.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            self.assertIsNot(current, prepare_result)
            self.assertIsNot(current, token)
            self.assertIsNot(type(current), SequentialRunResponseConstructionPrepareResult)
            self.assertIsNot(type(current), SequentialRunChallengeToken)
            if type(current).__module__ != (
                "branespace.app.services.agents.runs.sequential.construction.session.consumed_live"
            ):
                continue
            for name in getattr(type(current), "__slots__", ()):
                value = getattr(current, name)
                self.assertNotEqual(value, token_value)
                pending.append(value)


if __name__ == "__main__":
    unittest.main()
