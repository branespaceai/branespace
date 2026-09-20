"""Live, one-use presenter consent for an ordinary conversation construction plan."""

from __future__ import annotations

import hmac
import json
import secrets
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock
from typing import Any
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_current_claim,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProof,
    WebShellPresenterProofTarget,
)
from branespace.data_layer.sqlite.agents.conversation_turns.run_limits import (
    read_sequential_conversation_run_limits,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
)
from branespace.kernel.domain.agents.sessions.response_construction import (
    validate_construction_display,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import freeze_json_like

REVIEW_SCHEMA_ID = "conversation.turn.response_construction_review.v1"
PLAN_SCHEMA_ID = "conversation.turn.response_construction_plan.v1"
DECISION_EVENT_TYPE = "kernel.conversation.turn.response_construction_decided"
_TIMESTAMP = "%Y-%m-%dT%H:%M:%SZ"


class ConversationConstructionReviewError(RuntimeError):
    """A selected response construction has no usable live approval."""

    def __init__(self, reason_code: str = "response_construction_review_unavailable") -> None:
        super().__init__("The response-filter review is no longer available. Submit a new turn.")
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True, repr=False)
class ApprovedConversationConstructionReview:
    plan: Mapping[str, Any]
    event_id: str


@dataclass(slots=True, repr=False)
class _PendingReview:
    claimed: AgentSessionTurnRecord
    plan: Mapping[str, Any]
    require_current: Callable[[], None]
    ready: Event = field(default_factory=Event)
    decision: str | None = None
    approval: ApprovedConversationConstructionReview | None = None
    execution_owner: object | None = None


class ConversationConstructionReviews:
    """Consent is live custody; durable metadata is evidence, never replay authority."""

    def __init__(
        self,
        *,
        home: Path,
        presenter_registry: InMemoryWebShellPresenterRegistry,
        authority_scope: str,
        shell_origin: str,
        host_generation_id: str,
    ) -> None:
        self._home = home
        self._presenters = presenter_registry
        self._authority_scope = authority_scope
        self._shell_origin = shell_origin
        self._generation = host_generation_id
        self._key = secrets.token_bytes(32)
        self._pending: dict[str, _PendingReview] = {}
        self._lock = Lock()

    def wait_for_approval(
        self, *, claimed, prepare_result, construction_display, require_current
    ) -> ApprovedConversationConstructionReview:
        require_current()
        plan = self._make_plan(claimed, prepare_result, construction_display)
        pending = _PendingReview(claimed, plan, require_current)
        with self._lock:
            if claimed.turn_id in self._pending:
                raise ConversationConstructionReviewError()
            self._pending[claimed.turn_id] = pending
        try:
            while True:
                # This may inspect provider/permission currentness. Never call it
                # while holding either the presenter or the review custody lock.
                require_current()
                self._require_claim(claimed)
                self._require_presenter(plan)
                with self._lock:
                    if pending.decision is not None:
                        if pending.decision == "approve" and pending.approval is not None:
                            return pending.approval
                        raise ConversationConstructionReviewError(
                            "response_construction_review_denied"
                        )
                    if _now() >= _timestamp(plan["expires_at"]):
                        raise ConversationConstructionReviewError(
                            "response_construction_review_expired"
                        )
                pending.ready.wait(0.2)
        except BaseException:
            self.finish(turn_id=claimed.turn_id)
            raise

    def response_construction_review(
        self, *, session_id, turn_id, authority_scope, shell_origin, presenter_session_id
    ) -> dict[str, Any]:
        self._require_surface(authority_scope, shell_origin, presenter_session_id)
        with self._lock:
            pending = self._pending.get(turn_id)
        with closing(connect_readonly_database(database_path(self._home))) as connection:
            current = SQLiteAgentSessionTurnStore(connection).get(turn_id)
            if current is None or current.conversation_id != session_id:
                raise ConversationConstructionReviewError()
            terminal = current.state not in {
                AgentSessionTurnState.QUEUED,
                AgentSessionTurnState.RUNNING,
            }
            selected = (
                not terminal
                and current.execution_profile
                in {
                    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
                    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
                }
                and read_sequential_conversation_run_limits(
                    connection, claimed=current
                ).response_operators
                is not None
            )
        state, plan = ("waiting" if selected else "finished"), None
        if pending is not None:
            if (
                pending.plan["presenter_session_id"] != presenter_session_id
                or pending.claimed.conversation_id != session_id
            ):
                raise ConversationConstructionReviewError()
            self._require_presenter(pending.plan)
            with self._lock:
                if (
                    not terminal
                    and pending.decision is None
                    and _now() < _timestamp(pending.plan["expires_at"])
                ):
                    state, plan = "prepared", _copy(pending.plan)
                else:
                    state = "finished"
        return _envelope(session_id, turn_id, state, plan)

    def decide_response_construction(
        self, *, session_id, turn_id, authority_scope, shell_origin, presenter_session_id, proof
    ) -> dict[str, Any]:
        self._require_surface(authority_scope, shell_origin, presenter_session_id)
        exact = WebShellPresenterProof.from_payload(proof)
        with self._lock:
            pending = self._pending.get(turn_id)
        if (
            pending is None
            or pending.claimed.conversation_id != session_id
            or pending.plan["presenter_session_id"] != presenter_session_id
        ):
            raise ConversationConstructionReviewError()
        pending.require_current()
        plan = pending.plan
        target = WebShellPresenterProofTarget(
            presenter_session_id=plan["presenter_session_id"],
            target_kind="run_plan",
            target_id=plan["challenge_id"],
            decision=exact.decision,
            target_commitment=plan["plan_commitment"],
            fingerprint=plan["fingerprint"],
            actor_id=plan["actor_id"],
            authority_scope=plan["authority_scope"],
            shell_origin=plan["shell_origin"],
            presenter_nonce=plan["presenter_nonce"],
            issued_at=plan["issued_at"],
            expires_at=plan["expires_at"],
        )

        def record_decision():
            with self._lock:
                if self._pending.get(turn_id) is not pending or pending.decision is not None:
                    raise ConversationConstructionReviewError()
                # Consume before the transaction: an uncertain commit cannot be
                # retried or release execution from this process-local owner.
                pending.decision = "unavailable"
                try:
                    with (
                        closing(connect_existing_database(database_path(self._home))) as connection,
                        SQLiteUnitOfWork(connection).transaction(),
                    ):
                        self._require_claim(pending.claimed, connection=connection)
                        event = SQLiteEventStore(connection).append(
                            event_type=DECISION_EVENT_TYPE,
                            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
                            source=AGENT_SESSION_TURN_EVENT_SOURCE,
                            payload=self._decision_payload(pending, exact.decision),
                        )
                    with closing(
                        connect_readonly_database(database_path(self._home))
                    ) as connection:
                        self._require_claim(pending.claimed, connection=connection)
                        persisted = SQLiteEventStore(connection).get_event(event.id)
                        if persisted != event:
                            raise ConversationConstructionReviewError()
                    pending.decision = exact.decision
                    if exact.decision == "approve":
                        pending.approval = ApprovedConversationConstructionReview(plan, event.id)
                finally:
                    pending.ready.set()

        self._presenters.apply_verified_proof(
            proof=exact,
            target=target,
            host_generation_id=self._generation,
            approval_cas=record_decision,
        )
        return _envelope(session_id, turn_id, "finished", None)

    def claim_execution(self, review, *, claimed, owner) -> None:
        """Give one approved source exactly one process-local execution owner."""
        if owner is None:
            raise ConversationConstructionReviewError()
        self.require_approved(review, claimed=claimed)
        with self._lock:
            pending = self._pending.get(claimed.turn_id)
            if (
                pending is None
                or pending.approval is not review
                or pending.decision != "approve"
                or pending.execution_owner is not None
            ):
                raise ConversationConstructionReviewError()
            pending.execution_owner = owner

    def require_approved(self, review, *, claimed, execution_owner=None) -> None:
        """Recheck live custody and the exact durable decision before disclosure."""
        with self._lock:
            pending = self._pending.get(claimed.turn_id)
            if (
                type(review) is not ApprovedConversationConstructionReview
                or pending is None
                or pending.claimed != claimed
                or pending.decision != "approve"
                or pending.approval is not review
                or (execution_owner is not None and pending.execution_owner is not execution_owner)
            ):
                raise ConversationConstructionReviewError()
        self._require_presenter(review.plan)
        with (
            closing(connect_readonly_database(database_path(self._home))) as connection,
            sqlite_read_snapshot(connection),
        ):
            self._require_approval_event(connection, pending, review)

    def finish(self, *, turn_id: str) -> None:
        with self._lock:
            pending = self._pending.pop(turn_id, None)
            if pending is not None:
                pending.decision = "finished"
                pending.ready.set()

    def _make_plan(self, claimed, prepare_result, construction_display):
        construction_display = validate_construction_display(construction_display)
        with closing(connect_readonly_database(database_path(self._home))) as connection:
            self._require_claim(claimed, connection=connection)
            selected = read_sequential_conversation_run_limits(connection, claimed=claimed)
        if (
            selected.response_operators is None
            or tuple(construction_display["selection"]["operator_provider_ids"])
            != selected.response_operators
        ):
            raise ConversationConstructionReviewError()
        source = prepare_result.plan.payload
        original_presenter = claimed.web_presenter_session_id
        if original_presenter is None:
            raise ConversationConstructionReviewError()
        selected_presenter = self._presenters.resolve_active_successor(
            presenter_session_id=original_presenter,
            shell_origin=self._shell_origin,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=self._authority_scope,
            host_generation_id=self._generation,
        )
        if (
            selected_presenter is None
            or selected_presenter.presenter_session_id != source["presenter_session_id"]
        ):
            raise ConversationConstructionReviewError()
        presenter = self._require_surface(
            self._authority_scope, self._shell_origin, source["presenter_session_id"]
        )
        issued = _now()
        expires = min(
            issued + timedelta(minutes=5),
            _timestamp(source["challenge_expires_at"]),
            _timestamp(presenter.expires_at),
        )
        if expires <= issued or claimed.claimed_generation_id != self._generation:
            raise ConversationConstructionReviewError()
        plan = {
            "schema_id": PLAN_SCHEMA_ID,
            "schema_version": 1,
            "turn_id": claimed.turn_id,
            "conversation_id": claimed.conversation_id,
            "challenge_id": str(uuid4()),
            "presenter_session_id": presenter.presenter_session_id,
            "presenter_nonce": secrets.token_urlsafe(32),
            "issued_at": issued.strftime(_TIMESTAMP),
            "expires_at": expires.strftime(_TIMESTAMP),
            "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
            "authority_scope": self._authority_scope,
            "shell_origin": self._shell_origin,
            "run_plan_commitment": prepare_result.plan_commitment,
            "construction_display": construction_display,
        }
        encoded = canonical_json_bytes(plan)
        if len(encoded) > 262_144:
            raise ConversationConstructionReviewError()
        digest = hmac.digest(self._key, encoded, "sha256").hex()
        return freeze_json_like(
            {**plan, "plan_commitment": f"hmac-sha256:{digest}", "fingerprint": digest[:16]}
        )

    def _require_surface(self, authority_scope, shell_origin, presenter_session_id):
        if authority_scope != self._authority_scope or shell_origin not in {
            None,
            self._shell_origin,
        }:
            raise ConversationConstructionReviewError()
        presenter = self._presenters.resolve_session(
            presenter_session_id=presenter_session_id,
            shell_origin=self._shell_origin,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=self._authority_scope,
            host_generation_id=self._generation,
        )
        if presenter is None:
            raise ConversationConstructionReviewError()
        return presenter

    def _require_presenter(self, plan):
        return self._require_surface(
            plan["authority_scope"], plan["shell_origin"], plan["presenter_session_id"]
        )

    def _require_claim(self, claimed, *, connection=None):
        if connection is None:
            with closing(connect_readonly_database(database_path(self._home))) as opened:
                self._require_claim(claimed, connection=opened)
            return
        _require_current_claim(
            SQLiteAgentSessionTurnStore(connection).get(claimed.turn_id),
            claimed=claimed,
            generation_id=self._generation,
        )

    def _decision_payload(self, pending, decision):
        plan = pending.plan
        return {
            "schema_id": "conversation.turn.response_construction_decision.v1",
            "schema_version": 1,
            "turn_id": pending.claimed.turn_id,
            "conversation_id": pending.claimed.conversation_id,
            "generation_id": self._generation,
            "challenge_id": plan["challenge_id"],
            "plan_commitment": plan["plan_commitment"],
            "run_plan_commitment": plan["run_plan_commitment"],
            "decision": decision,
        }

    def _require_approval_event(self, connection, pending, review):
        self._require_claim(pending.claimed, connection=connection)
        event = SQLiteEventStore(connection).get_event(review.event_id)
        if (
            event is None
            or event.event_type != DECISION_EVENT_TYPE
            or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or event.actor_id != SEQUENTIAL_RUN_ACTOR_ID
            or event.payload != self._decision_payload(pending, "approve")
        ):
            raise ConversationConstructionReviewError()


def _now():
    return datetime.now(UTC).replace(microsecond=0)


def _timestamp(value):
    return datetime.strptime(value, _TIMESTAMP).replace(tzinfo=UTC)


def _copy(value):
    return json.loads(canonical_json_bytes(value))


def _envelope(session_id, turn_id, state, plan):
    return {
        "schema_id": REVIEW_SCHEMA_ID,
        "schema_version": 1,
        "session_id": session_id,
        "turn_id": turn_id,
        "state": state,
        "review": plan,
    }
