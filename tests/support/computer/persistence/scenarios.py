"""Closed domain facts for direct-computer persistence scenarios."""

from __future__ import annotations

from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionIntentFact,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    build_computer_execution_intent_fact,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_terminal_facts import (
    build_computer_execution_terminal_fact,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

from .facts import _PROVENANCE_BY_CHALLENGE_ID


class ComputerExecutionScenario:
    def _prepare(
        self,
        challenge: ComputerSupervisedChallenge,
        *,
        now: str | None = None,
    ) -> ComputerSupervisedChallenge:
        result = self._prepare_result(challenge, now=now)
        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, challenge)
        assert result.challenge is not None
        return result.challenge

    def _prepare_result(
        self,
        challenge: ComputerSupervisedChallenge,
        *,
        now: str | None = None,
    ) -> ComputerChallengePreparationResult:
        with self.transactions.transaction() as scope:
            return self.store.prepare_challenge(
                scope=scope,
                challenge=challenge,
                now=challenge.issued_at if now is None else now,
            )

    def _approve(
        self,
        challenge: ComputerSupervisedChallenge,
        *,
        now: str,
    ) -> ComputerSupervisedChallenge:
        approved = approve_computer_supervised_challenge(challenge, transitioned_at=now)
        with self.transactions.transaction() as scope:
            return self.store.compare_and_set_challenge(
                scope=scope,
                expected=challenge,
                replacement=approved,
            )

    def _record_intent(
        self,
        approved: ComputerSupervisedChallenge,
        *,
        authority_id: str,
        operation_id: str,
        recorded_at: str,
    ) -> tuple[
        ComputerSupervisedChallenge,
        ComputerSupervisedAuthority,
        ComputerExecutionOperationRecord,
        ComputerExecutionIntentFact,
    ]:
        with self.transactions.transaction() as scope:
            return self._record_intent_in_scope(
                scope=scope,
                approved=approved,
                authority_id=authority_id,
                operation_id=operation_id,
                recorded_at=recorded_at,
            )

    def _record_intent_in_scope(
        self,
        *,
        scope: TransactionScope,
        approved: ComputerSupervisedChallenge,
        authority_id: str,
        operation_id: str,
        recorded_at: str,
    ) -> tuple[
        ComputerSupervisedChallenge,
        ComputerSupervisedAuthority,
        ComputerExecutionOperationRecord,
        ComputerExecutionIntentFact,
    ]:
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=recorded_at,
            authority_id=authority_id,
            operation_id=operation_id,
        )
        authority = seal_computer_supervised_authority(consumed)
        limits, policy, binding = _PROVENANCE_BY_CHALLENGE_ID[consumed.challenge_id]
        intent_fact = build_computer_execution_intent_fact(
            challenge=consumed,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            http_idempotency_request_digest=None,
            recorded_at=recorded_at,
        )
        self.store.compare_and_set_challenge(
            scope=scope,
            expected=approved,
            replacement=consumed,
        )
        self.store.create_authority(scope=scope, authority=authority)
        event = self.events.append(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=intent_fact.payload,
        )
        operation = create_intent_computer_execution_operation(
            challenge=consumed,
            authority=authority,
            intent_event_id=event.id,
            http_idempotency_request_digest=None,
            recorded_at=recorded_at,
        )
        self.store.create_intent_operation(scope=scope, operation=operation)
        return consumed, authority, operation, intent_fact

    def _terminalize(
        self,
        operation: ComputerExecutionOperationRecord,
        intent_fact: ComputerExecutionIntentFact,
        *,
        recorded_at: str,
    ) -> tuple[ComputerExecutionOperationRecord, str]:
        _, _, binding = _PROVENANCE_BY_CHALLENGE_ID[operation.challenge_id]
        terminal_fact = build_computer_execution_terminal_fact(
            intent=intent_fact,
            intent_event_id=operation.intent_event_id,
            response=ComputerExecutionResponse.from_payload(
                {"schema_version": 1, "outcome": "launch_failed"},
                contract_id=binding.contract_id,
            ),
            recorded_at=recorded_at,
        )
        with self.transactions.transaction() as scope:
            terminal_event = self.events.append(
                event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload=terminal_fact.payload,
            )
            terminal = terminalize_computer_execution_operation(
                operation,
                terminal_event_id=terminal_event.id,
                provider_outcome=terminal_fact.provider_outcome,
                recorded_at=recorded_at,
            )
            persisted = self.store.terminalize_operation(
                scope=scope,
                expected=operation,
                replacement=terminal,
            )
        return persisted, terminal_event.id
