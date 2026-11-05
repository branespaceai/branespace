from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge_persistence as persistence,
)
from branespace.data_layer.sqlite.agents.challenges import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    sequential_run_response_construction_cli_approval_phrase,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_DELEGATION_SCOPE_SCHEMA_ID,
    SequentialRunDelegationScope,
    new_active_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationState,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.support.substrate.home import initialized_home, sqlite_storage_provider
from tests.unit.agents.run_contracts.test_sequential_response_construction_challenge_states import (
    _fixture,
    _id,
)

_ISSUED = "2026-07-26T12:00:00Z"
_DECIDED = "2026-07-26T12:00:01Z"
_CONSUMED = "2026-07-26T12:00:02Z"
_EXPIRES = "2026-07-26T12:05:00Z"
_DELEGATION_EXPIRES = "2026-07-26T12:10:02Z"
_PRINCIPAL_DIGEST = "sha256:" + ("a" * 64)


class SequentialResponseConstructionChallengeAppPersistenceTests(unittest.TestCase):
    def test_invalid_timestamp_error_graph_drops_the_input_and_context(self) -> None:
        canary = "timestamp-canary-private-7ad67ef1"
        try:
            persistence._require_canonical_timestamp(canary)
        except ValueError as error:
            self.assertEqual(str(error), "v2 challenge transition time is invalid.")
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            traceback = error.__traceback__
        else:
            self.fail("invalid selected-v2 timestamp unexpectedly passed")
        while traceback is not None:
            if traceback.tb_frame.f_code.co_filename == persistence.__file__:
                self.assertNotIn(canary, repr(traceback.tb_frame.f_locals))
            traceback = traceback.tb_next

    def test_prepare_read_and_expiry_access_are_exact_v2(self) -> None:
        _, _, _, challenge = _fixture()
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            prepared = _persist(app_home, challenge)

            self.assertIs(prepared.state, SequentialRunChallengePreparationState.PREPARED)
            self.assertEqual(prepared.challenge, challenge)
            self.assertEqual(
                persistence.read_durable_sequential_run_response_construction_challenge(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    challenge_id=challenge.challenge_id,
                ),
                challenge,
            )
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=_EXPIRES,
            ):
                expired = persistence.access_durable_sequential_run_response_construction_challenge(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    challenge_id=challenge.challenge_id,
                    now=_EXPIRES,
                )

            self.assertIsInstance(
                expired,
                SequentialRunResponseConstructionSupervisedChallenge,
            )
            assert expired is not None
            self.assertIs(expired.state, SequentialRunSupervisedChallengeState.EXPIRED)
            self.assertEqual(
                persistence.read_durable_sequential_run_response_construction_challenge(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    challenge_id=challenge.challenge_id,
                ),
                expired,
            )

    def test_cli_approve_and_deny_are_single_winner_cas_receipts(self) -> None:
        packet, _, result, challenge = _fixture()
        del packet
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            _persist(app_home, challenge)
            phrase = sequential_run_response_construction_cli_approval_phrase(
                result.plan_commitment
            )
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=_DECIDED,
            ):
                winner = persistence.apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    prepare_result=result,
                    approval_phrase=phrase,
                    transitioned_at=_DECIDED,
                )
                loser = persistence.apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    prepare_result=result,
                    approval_phrase=None,
                    transitioned_at=_DECIDED,
                )

            self.assertTrue(winner.applied)
            self.assertFalse(loser.applied)
            self.assertEqual(loser.challenge, winner.challenge)
            self.assertIs(
                winner.challenge.state,
                SequentialRunSupervisedChallengeState.APPROVED,
            )
            self.assertNotIn(phrase, repr(winner))

        _, _, result, challenge = _fixture()
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            _persist(app_home, challenge)
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=_DECIDED,
            ):
                denied = persistence.apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    prepare_result=result,
                    approval_phrase=None,
                    transitioned_at=_DECIDED,
                )

            self.assertTrue(denied.applied)
            self.assertIs(
                denied.challenge.invalidation_code,
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            )

    def test_verified_web_approve_and_deny_are_exact_cas_receipts(self) -> None:
        for decision, expected_state in (
            (
                SequentialRunApprovalDecisionValue.APPROVE,
                SequentialRunSupervisedChallengeState.APPROVED,
            ),
            (
                SequentialRunApprovalDecisionValue.DENY,
                SequentialRunSupervisedChallengeState.INVALIDATED,
            ),
        ):
            with self.subTest(decision=decision.value):
                _, _, result, challenge = _fixture(
                    command_origin="local.http",
                    presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
                    approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
                    presenter_session_id=_id(14),
                )
                with tempfile.TemporaryDirectory() as temporary:
                    app_home = initialized_home(Path(temporary))
                    _persist(app_home, challenge)
                    with patch.object(
                        SQLiteConversationSession,
                        "transaction_utc_timestamp",
                        return_value=_DECIDED,
                    ):
                        receipt = _apply_verified_web_decision(
                            app_home=app_home,
                            expected=challenge,
                            prepare_result=result,
                            decision=decision,
                            transitioned_at=_DECIDED,
                        )

                self.assertTrue(receipt.applied)
                self.assertIs(receipt.challenge.state, expected_state)

    def test_construction_invalidation_is_durable_and_idempotent_for_loser(self) -> None:
        _, _, _, challenge = _fixture()
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            _persist(app_home, challenge)
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=_DECIDED,
            ):
                invalidated = persistence.invalidate_durable_sequential_run_response_construction_challenge(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    invalidation_code=SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
                    transitioned_at=_DECIDED,
                )
                loser = persistence.invalidate_durable_sequential_run_response_construction_challenge(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    invalidation_code=SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED,
                    transitioned_at=_DECIDED,
                )

            self.assertEqual(loser, invalidated)
            self.assertIs(
                invalidated.invalidation_code,
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
            )

        _, _, _, challenge = _fixture()
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            _persist(app_home, challenge)
            original_compare_and_set = SQLiteSequentialRunChallengeStore.compare_and_set

            def write_then_return_expected(
                store,
                *,
                scope,
                expected,
                replacement,
            ):
                original_compare_and_set(
                    store,
                    scope=scope,
                    expected=expected,
                    replacement=replacement,
                )
                return expected

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=_DECIDED,
                ),
                patch.object(
                    SQLiteSequentialRunChallengeStore,
                    "compare_and_set",
                    new=write_then_return_expected,
                ),
                self.assertRaises(
                    persistence.SequentialRunResponseConstructionChallengePersistenceUnavailableError
                ),
            ):
                persistence.invalidate_durable_sequential_run_response_construction_challenge(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    invalidation_code=SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED,
                    transitioned_at=_DECIDED,
                )

            self.assertEqual(
                persistence.read_durable_sequential_run_response_construction_challenge(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    challenge_id=challenge.challenge_id,
                ),
                challenge,
            )

    def test_consume_requires_exact_prepare_result_and_has_one_cas_winner(self) -> None:
        _, _, result, challenge = _fixture()
        _, _, wrong_result, _ = _fixture(
            command_origin="local.http",
            presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            presenter_session_id=_id(14),
        )
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            _persist(app_home, challenge)
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=_DECIDED,
            ):
                approved = persistence.apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    prepare_result=result,
                    approval_phrase=(
                        sequential_run_response_construction_cli_approval_phrase(
                            result.plan_commitment
                        )
                    ),
                    transitioned_at=_DECIDED,
                ).challenge

            with (
                self.assertRaises(
                    persistence.SequentialRunResponseConstructionChallengePersistenceUnavailableError
                ),
                closing(connect_existing_database(database_path(app_home))) as connection,
            ):
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteSequentialRunChallengeStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    _consume_in_transaction(
                        scope=scope,
                        store=store,
                        expected=approved,
                        prepare_result=wrong_result,
                    )

            job_id = _id(20)
            run_id = _id(21)
            delegation_id = _id(22)
            delegation = _delegation(
                approved,
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
            )
            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteSequentialRunChallengeStore(
                    connection,
                    transactions=transactions,
                )
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    connection.execute(
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, 'agent.run.v1', 'running', ?)
                        """,
                        (
                            job_id,
                            encode_canonical_json(
                                {
                                    "schema_id": "agent.run.sequential.job_metadata.v1",
                                    "invocation_id": approved.payload["invocation_id"],
                                    "delegation_id": delegation_id,
                                    "delegation_scope_digest": (delegation.delegation_scope_digest),
                                    "plan_commitment": approved.payload["plan_commitment"],
                                }
                            ),
                        ),
                    )
                    connection.execute(
                        "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
                        (run_id, job_id),
                    )
                    delegations.create(scope=scope, delegation=delegation)
                    winner = _consume_in_transaction(
                        scope=scope,
                        store=store,
                        expected=approved,
                        prepare_result=result,
                    )

            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=app_home,
                storage_provider=_provider(app_home),
                expected_history=None,
                challenge_id=approved.challenge_id,
            )
            self.assertEqual(durable, winner.challenge)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteSequentialRunChallengeStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    loser = _consume_in_transaction(
                        scope=scope,
                        store=store,
                        expected=approved,
                        prepare_result=result,
                    )

            self.assertTrue(winner.applied)
            self.assertFalse(loser.applied)
            self.assertEqual(loser.challenge, winner.challenge)
            self.assertIs(
                winner.challenge.state,
                SequentialRunSupervisedChallengeState.CONSUMED,
            )

    def test_public_failure_is_fixed_unchained_and_has_no_sensitive_locals(self) -> None:
        _, _, result, challenge = _fixture()
        canary = "ADR125-sensitive-app-home-canary"
        try:
            persistence.prepare_durable_sequential_run_response_construction_challenge(
                app_home=Path("/") / canary,
                storage_provider=sqlite_storage_provider(Path("/") / canary),
                expected_history=None,
                challenge=challenge,
                now=_ISSUED,
            )
        except (
            persistence.SequentialRunResponseConstructionChallengePersistenceUnavailableError
        ) as exc:
            error = exc
            error_traceback = exc.__traceback__
        else:
            self.fail("unavailable v2 persistence unexpectedly succeeded")

        self.assertEqual(
            str(error),
            "response-construction challenge persistence is unavailable.",
        )
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        frames: list[dict[str, object]] = []
        traceback = error_traceback
        while traceback is not None:
            if traceback.tb_frame.f_code.co_filename == persistence.__file__:
                frames.append(dict(traceback.tb_frame.f_locals))
            traceback = traceback.tb_next
        self.assertEqual(len(frames), 2)
        for frame_locals in frames:
            self.assertNotIn(canary, repr(frame_locals))
            self.assertFalse(
                any(
                    isinstance(
                        value,
                        SequentialRunResponseConstructionSupervisedChallenge,
                    )
                    for value in frame_locals.values()
                )
            )
            self.assertIsNot(frame_locals.get("prepare_result"), result)

    def test_lost_commit_acknowledgement_is_outcome_unknown(self) -> None:
        _, _, result, challenge = _fixture()
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            _persist(app_home, challenge)
            phrase = sequential_run_response_construction_cli_approval_phrase(
                result.plan_commitment
            )
            provider = _provider(app_home)
            phase = type(provider).phase_session

            @contextmanager
            def lose_commit(provider, **options):
                with phase(provider, **options) as owner:
                    transaction = type(owner).admitted_transaction

                    @contextmanager
                    def unacknowledged(owner, **values):
                        with transaction(owner, **values) as result:
                            yield result
                        raise TransactionCommitOutcomeUnknownError(
                            "synthetic commit acknowledgement"
                        )

                    with patch.object(type(owner), "admitted_transaction", new=unacknowledged):
                        yield owner

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=_DECIDED,
                ),
                patch.object(type(provider), "phase_session", new=lose_commit),
                self.assertRaises(
                    persistence.SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError
                ) as caught,
            ):
                persistence.apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
                    app_home=app_home,
                    storage_provider=_provider(app_home),
                    expected_history=None,
                    expected=challenge,
                    prepare_result=result,
                    approval_phrase=phrase,
                    transitioned_at=_DECIDED,
                )

            self.assertEqual(
                str(caught.exception),
                "response-construction challenge persistence outcome is unknown.",
            )
            self.assertIsNone(caught.exception.__cause__)
            self.assertIsNone(caught.exception.__context__)
            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=app_home,
                storage_provider=_provider(app_home),
                expected_history=None,
                challenge_id=challenge.challenge_id,
            )
            assert durable is not None
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)


def _provider(app_home):
    provider = sqlite_storage_provider(app_home)
    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    return sqlite_storage_provider(app_home, expected_history=history)


def _persist(
    app_home: Path,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
):
    with patch.object(
        SQLiteConversationSession,
        "transaction_utc_timestamp",
        return_value=_ISSUED,
    ):
        return persistence.prepare_durable_sequential_run_response_construction_challenge(
            app_home=app_home,
            storage_provider=_provider(app_home),
            expected_history=None,
            challenge=challenge,
            now=_ISSUED,
        )


def _delegation(
    approved: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    job_id: str,
    run_id: str,
    delegation_id: str,
):
    payload = approved.payload
    return new_active_sequential_run_delegation(
        SequentialRunDelegationScope(
            {
                "schema_id": SEQUENTIAL_RUN_DELEGATION_SCOPE_SCHEMA_ID,
                "schema_version": 1,
                "delegation_id": delegation_id,
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
                "command_origin": payload["command_origin"],
                "authority_scope": payload["authority_scope"],
                "challenge_id": approved.challenge_id,
                "invocation_id": payload["invocation_id"],
                "job_id": job_id,
                "run_id": run_id,
                "execution_profile": payload["execution_profile"],
                "agent_binding_digest": payload["agent_binding_digest"],
                "computer_binding_digest": payload["computer_binding_digest"],
                "physical_resource_lock_id": payload["physical_resource_lock_id"],
                "principal_digest": _PRINCIPAL_DIGEST,
                "policy_digest": payload["policy_digest"],
                "limits_digest": payload["limits_digest"],
                "predicate_count": payload["predicate_count"],
                "plan_commitment": payload["plan_commitment"],
                "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
                "allowance_total": payload["computer_allowance"],
                "concurrency": 1,
                "issued_at": payload["issued_at"],
                "approved_at": payload["approved_at"],
                "consumed_at": _CONSUMED,
                "expires_at": _DELEGATION_EXPIRES,
            }
        )
    )


def _consume_in_transaction(
    *,
    scope,
    store: SQLiteSequentialRunChallengeStore,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result,
):
    return persistence.consume_sequential_run_response_construction_challenge_in_current_transaction_with_receipt(
        scope=scope,
        store=store,
        expected=expected,
        prepare_result=prepare_result,
        job_id=_id(20),
        run_id=_id(21),
        delegation_id=_id(22),
        transitioned_at=_CONSUMED,
    )


def _apply_verified_web_decision(**kwargs):
    kwargs["storage_provider"] = _provider(kwargs["app_home"])
    kwargs["expected_history"] = None
    return persistence.apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
        **kwargs
    )


if __name__ == "__main__":
    unittest.main()
