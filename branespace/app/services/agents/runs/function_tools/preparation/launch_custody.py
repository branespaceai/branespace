"""One live, nonserializable transfer from initial consent to worker composition."""

from __future__ import annotations

from datetime import UTC, datetime
from threading import RLock, current_thread

from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    SequentialBoundMemoryRunCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionCustody,
)
from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
    read_bound_function_tool_turn,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)

_GUARD = object()
_UNAVAILABLE = "function_tool_initial_launch_unavailable"


class FunctionToolInitialLaunchCustody:
    """Keep the exact resource and runtime fence alive through one launch claim.

    The coordinator must close this custody after execution or an abandoned
    launch. Closing revokes local material only; it does not invent a durable
    terminal outcome for a Run whose initialization already committed.
    """

    def __init__(
        self,
        *,
        guard,
        prepared,
        token,
        session,
        authority,
        runtime_scope,
        memory=None,
        initial_proof_digest=None,
    ):
        if guard is not _GUARD or type(session) is not InitializedSequentialAgentSessionCustody:
            raise RuntimeError(_UNAVAILABLE)
        session._require_exact_consumed_challenge(
            challenge=token.challenge, binding=prepared.binding, authority_scope=authority
        )
        if token.prepare_result is not prepared.prepare_result:
            raise RuntimeError(_UNAVAILABLE)
        if prepared.binding.payload["memory_mode"] == "bound":
            if (
                type(memory) is not SequentialBoundMemoryRunCustody
                or memory._binding is not prepared.binding
                or memory._authority_scope is not authority
                or memory._session_custody is not session
                or memory._consumed_claim is not token
            ):
                raise RuntimeError(_UNAVAILABLE)
        elif memory is not None:
            raise RuntimeError(_UNAVAILABLE)
        self._computer_plan = AgentRunSequentialComputerPlan(
            {
                **prepared.computer_plan.payload,
                "delegation_expires_at": session._delegation_expires_at_for_worker_plan(),
            }
        )
        self._prepared, self._token, self._session = prepared, token, session
        self._turn_storage = {
            "storage_provider": runtime_storage_provider(
                prepared.profile.home, prepared.profile.agent.generation
            ),
            "expected_history": prepared.computer._storage_history,
        }
        self._turn = read_bound_function_tool_turn(
            consent=prepared, challenge=token.challenge, **self._turn_storage
        )
        self._runtime_scope = runtime_scope
        self._memory = memory
        self._initial_proof_digest = initial_proof_digest
        self._thread, self._lock = current_thread(), RLock()
        self._claimed = self._closed = False

    def _claim_for_worker_launch(self):
        with self._lock:
            if current_thread() is not self._thread or self._claimed or self._closed:
                raise RuntimeError(_UNAVAILABLE)
            self._claimed = True
            try:
                return self._runtime_scope._run_while_active(self._claim)
            except Exception:
                raise RuntimeError(_UNAVAILABLE) from None

    def _claim(self):
        prepared = self._prepared
        if (
            prepared.profile.bind(computer=prepared.computer, memory=prepared.memory)
            != prepared.binding
            or datetime.now(UTC)
            >= datetime.fromisoformat(self._computer_plan.payload["delegation_expires_at"])
            or prepared.computer._challenge_token_for_currentness()
            != self._token.challenge_token_transport_value
        ):
            raise RuntimeError(_UNAVAILABLE)
        if (
            read_bound_function_tool_turn(
                consent=prepared, challenge=self._token.challenge, **self._turn_storage
            )
            != self._turn
        ):
            raise RuntimeError(_UNAVAILABLE)
        return (
            prepared,
            self._token,
            self._session.claim_for_worker_launch(),
            self._computer_plan,
        )

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._claimed = True
            try:
                if self._memory is not None:
                    self._memory.revoke_before_runtime_transfer()
                self._prepared.computer._revoke_initial_challenge_preparation()
            finally:
                self._runtime_scope.revoke()
            self._closed = True
            self._prepared = self._token = self._session = self._computer_plan = None
            self._memory = None
            self._turn = None
            self._turn_storage = None

    def __repr__(self):
        return "<private function-tool initial launch custody>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)


def _transfer_function_tool_initial_launch(**values):
    return FunctionToolInitialLaunchCustody(guard=_GUARD, **values)
