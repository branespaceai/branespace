"""Fixed generic Job/event commands sharing one selected-storage writer."""

from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.extensions.runtime import (
    require_non_empty,
    validate_job_state,
    validate_payload,
)
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService


class ObservedRuntimeJobCommands:
    """Keep domain rules in RuntimeService and SQL ownership in the adapter.

    No provider or application callback runs inside a command. Detach caller
    mappings before entering the fixed write boundary; prior unowned mutations
    and failures are never acknowledged by a later successful command.
    """

    def __init__(self, *, runtime, events, transactions):
        self._transactions = transactions
        self._runtime, self._events = runtime, events
        self._service = RuntimeService(runtime=runtime, events=events, transactions=transactions)

    def _require_participants(self):
        for participant in (self._runtime, self._events):
            if (
                participant._connection is not self._transactions._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Job command participants belong to another owner.")

    def create_job_in_current_transaction(self, *, scope, job_type, payload, actor_id):
        job_type = str.__str__(require_non_empty("job_type", job_type))
        payload = to_json_compatible(payload)
        validate_payload(payload)
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_job_in_current_transaction(
                scope=scope, job_type=job_type, payload=payload, actor_id=actor_id
            )

    def transition_job_in_current_transaction(self, *, scope, job_id, state, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        state = validate_job_state(state)
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.transition_job_in_current_transaction(
                scope=scope, job_id=job_id, state=state, actor_id=actor_id
            )
