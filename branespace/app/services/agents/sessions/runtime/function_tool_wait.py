"""Wait for hosted submission receipts and initial consent on their owning lifetimes."""

import time
from concurrent.futures import FIRST_COMPLETED, wait
from datetime import UTC, datetime

from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialWebDecisionRejected,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolPreparationExpired,
)
from branespace.app.services.governance.local_access.web_shell_presenter.waiting import ReviewWake
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def submission_receipt(turn, caller_shutdown, response_timeout, surface):
    if caller_shutdown is None:
        return turn._submitted.result(timeout=response_timeout)
    # A durable queue or schedule already owns this dispatch. The browser's
    # response window does not limit how long its preparation may run.
    wait((turn._submitted, caller_shutdown, turn._submission_shutdown), return_when=FIRST_COMPLETED)
    if not turn._submitted.done():
        from .function_tool_web import FunctionToolWebTurnOutcomeUnknown

        raise FunctionToolWebTurnOutcomeUnknown()
    receipt = turn._submitted.result()
    turn._require_surface(preliminary=True, **surface)
    return receipt


def await_initial(self, owner, service, claimed):
    changes = getattr(service._execution.provider, "local_changes", None)
    wake = ReviewWake(self._condition, changes=changes)
    remove = self._wake.subscribe(lambda: wake.signal("publication"))
    try:
        return _await(self, owner, service, claimed, wake)
    finally:
        remove()
        wake.close()


def _await(self, owner, service, claimed, wake):
    from .function_tool_web import (
        FunctionToolWebInitialDecisionReceipt,
        FunctionToolWebTurnUnavailable,
    )

    while not self._stop.is_set():
        observed = wake.checkpoint()
        try:
            settled = _settle_cancellation(service, claimed)
        except CoreStorageUnavailable, TransactionScopeError:
            self._require_initial_wait_current(owner)
            wake.failed()
            _wait(wake, observed, owner)
            continue
        if settled is not None:
            self._publish("finished")
            return None
        with self._condition:
            command, self._pending = self._pending, None
            self._deciding = command is not None
        if command is None:
            self._require_initial_wait_current(owner)
            _wait(wake, observed, owner)
            continue
        try:
            result = owner.decide_web_and_consume(
                challenge_packet=command.packet,
                decision=command.decision,
                presenter_proof=command.proof,
            )
        except FunctionToolInitialWebDecisionRejected:
            with self._condition:
                self._deciding = False
            command.reply.set_result(
                FunctionToolWebInitialDecisionReceipt("rejected", command.packet.challenge_id)
            )
            continue
        challenge = result.challenge
        command.reply.set_result(
            FunctionToolWebInitialDecisionReceipt(
                result.state.value,
                command.packet.challenge_id,
                None if challenge is None else challenge.payload["job_id"],
                None if challenge is None else challenge.payload["run_id"],
            )
        )
        return result
    raise FunctionToolWebTurnUnavailable()


def _wait(wake, observed, owner):
    # Rejected decisions may have acquired facts since the previous wait.
    source = owner._prepared.conversation_source
    observations = getattr(getattr(source, "context_owner", None), "prompt_observations", None)
    if observations is not None:
        observations.discard_prompt_facts()
    wake.wait(observed, _deadline(owner))


def require_current_deadlines(prepared, now):
    from .function_tool_review import (
        FunctionToolWebTurnUnavailable,
        _FunctionToolInitialApprovalExpired,
    )

    plan = prepared.prepare_result.plan.payload
    if now < datetime.fromisoformat(plan["issued_at"]):
        raise FunctionToolWebTurnUnavailable()
    if now >= datetime.fromisoformat(plan["challenge_expires_at"]):
        raise _FunctionToolInitialApprovalExpired()
    for tool in prepared.profile.remote_tools:
        try:
            tool._require_lifetime_current()
        except RemoteFunctionToolPreparationExpired as expired:
            raise _FunctionToolInitialApprovalExpired() from expired


def _deadline(owner):
    prepared = owner._prepared
    expires = prepared.prepare_result.plan.payload["challenge_expires_at"]
    remaining = (datetime.fromisoformat(expires) - datetime.now(UTC)).total_seconds()
    for tool in prepared.profile.remote_tools:
        remaining = min(
            remaining,
            (tool._cutoff_ns - time.monotonic_ns()) / 1e9,
            tool._expires_at_epoch_ms / 1000 - time.time(),
        )
    return time.monotonic() + max(0, remaining)


def _settle_cancellation(service, claimed):
    from branespace.app.services.agents.sessions.lifecycle.command_support import (
        _require_claimed_record,
        _require_current_claim,
        _timestamp_milliseconds,
    )
    from branespace.app.services.agents.sessions.personal.storage import personal_turn_session
    from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState

    _require_claimed_record(claimed, generation_id=claimed.claimed_generation_id)
    _timestamp_milliseconds(service._clock())
    with personal_turn_session(
        service._execution, readonly=True, profiles=(claimed.execution_profile,)
    ) as phase:
        current = phase.turns.get(claimed.turn_id)
        if current is not None and current.state is AgentSessionTurnState.RUNNING:
            _require_current_claim(
                current, claimed=claimed, generation_id=claimed.claimed_generation_id
            )
            return None
    # A cancellation still has to be observed again and settled in its writer.
    return service.settle_requested_cancellation(
        claimed=claimed,
        generation_id=claimed.claimed_generation_id,
    )
