"""Fixed canonical commands sharing one selected-storage writer."""

from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.extensions.runtime import (
    require_non_empty,
    validate_job_state,
    validate_move_state_value,
    validate_payload,
    validate_run_state_value,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    validate_relation_participants,
    validate_relation_schema_version,
    validate_relation_weight,
)
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.runtime.service import RuntimeService


class ObservedRuntimeCommands:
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
                raise TransactionScopeError("Runtime command participants belong to another owner.")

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

    def create_run_in_current_transaction(self, *, scope, job_id, actor_id):
        job_id = str.__str__(require_non_empty("job_id", job_id))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_run_in_current_transaction(
                scope=scope, job_id=job_id, actor_id=actor_id,
            )

    def transition_run_in_current_transaction(self, *, scope, run_id, state, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        state, actor_id = validate_run_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.transition_run_in_current_transaction(
                scope=scope, run_id=run_id, state=state, actor_id=actor_id,
            )

    def create_move_in_current_transaction(self, *, scope, run_id, move_type, payload, actor_id):
        run_id = str.__str__(require_non_empty("run_id", run_id))
        move_type = str.__str__(require_non_empty("move_type", move_type))
        payload = to_json_compatible(payload)
        validate_payload(payload)
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_move_in_current_transaction(
                scope=scope, run_id=run_id, move_type=move_type, payload=payload, actor_id=actor_id,
            )

    def transition_move_in_current_transaction(self, *, scope, move_id, state, actor_id):
        move_id = str.__str__(require_non_empty("move_id", move_id))
        state, actor_id = validate_move_state_value(state), _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.transition_move_in_current_transaction(
                scope=scope, move_id=move_id, state=state, actor_id=actor_id,
            )


class ObservedBraneCommands:
    """Canonical graph writes; kernel rules remain in BraneRegistryService."""

    def __init__(self, *, branes, relations, events, transactions):
        self._transactions = transactions
        self._branes, self._relations, self._events = branes, relations, events
        self._service = BraneRegistryService(
            branes=branes, relations=relations, events=events, transactions=transactions,
        )

    def _require_participants(self):
        for participant in (self._branes, self._relations, self._events):
            if (participant._connection is not self._transactions._connection
                    or getattr(participant, "_transactions", self._transactions) is not self._transactions):
                raise TransactionScopeError("Graph command participants belong to another owner.")

    def create_brane_in_current_transaction(self, *, scope, brane_type, actor_id):
        brane_type = str.__str__(require_non_empty("brane_type", brane_type))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_brane_in_current_transaction(
                scope=scope, brane_type=brane_type, actor_id=actor_id,
            )

    def create_relation_in_current_transaction(
        self, *, scope, relation_type, participants, actor_id, weight=1.0, schema_version=1,
    ):
        relation_type = str.__str__(require_non_empty("relation_type", relation_type))
        participants = tuple(participants)
        validate_relation_participants(participants)
        participants = tuple(_participant(item) for item in participants)
        validate_relation_participants(participants)
        weight = validate_relation_weight(weight)
        schema_version = int.__int__(validate_relation_schema_version(schema_version))
        actor_id = _actor_id(actor_id)
        self._require_participants()
        with repository_write(self, scope):
            return self._service.create_relation_in_current_transaction(
                scope=scope, relation_type=relation_type, participants=participants,
                actor_id=actor_id, weight=weight, schema_version=schema_version,
            )

    def get_brane(self, brane_id):
        self._require_participants()
        return self._service.get_brane(brane_id)


def _actor_id(value):
    value = validate_optional_actor_id(value)
    return None if value is None else str.__str__(value)


def _participant(item):
    captured = RelationParticipant(
        str.__str__(item.role), item.target_type, str.__str__(item.target_id), item.position,
    )
    return RelationParticipant(captured.role, captured.target_type, captured.target_id,
                               int.__int__(captured.position))
