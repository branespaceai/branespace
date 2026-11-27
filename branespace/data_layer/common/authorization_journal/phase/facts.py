"""Closed current ceremony facts from one admitted SQL phase acquisition."""

from dataclasses import dataclass

from branespace.data_layer.common.authorization_journal.ceremony.projection import codec, schema
from branespace.data_layer.common.authorization_journal.phase.authority import RefreshAuthorityFacts
from branespace.data_layer.common.authorization_journal.resource.current_query import (
    ResourceIdleFacts,
)
from branespace.data_layer.common.authorization_journal.source.inputs import CurrentSourceInputs
from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_FACTORY = object()


@dataclass(frozen=True, slots=True)
class CeremonyPhaseFacts:
    """Internal acquisition result, never an independently transferable authority.

    The owner binds this exact observation object to the active storage phase.
    The factory decodes canonical records purely; graph validation is performed
    once by the owning journal before it exposes its private current state.
    """

    storage_observation: CurrentStorageObservation
    authorization_id: str
    state: object
    rows: dict
    graph_facts: dict
    authority: RefreshAuthorityFacts | None
    inputs: CurrentSourceInputs | None
    idle: ResourceIdleFacts | None
    _factory: object

    def __post_init__(self):
        if self._factory is not _FACTORY:
            raise AuthorizationCeremonyUnavailable

    @classmethod
    def from_records(
        cls,
        *,
        storage_observation,
        rows,
        events,
        graph_facts,
        authority=None,
        inputs=None,
        idle=None,
    ):
        if (
            type(storage_observation) is not CurrentStorageObservation
            or len(rows[schema.HEAD]) != 1
            or authority is not None
            and type(authority) is not RefreshAuthorityFacts
            or inputs is not None
            and type(inputs) is not CurrentSourceInputs
            or idle is not None
            and type(idle) is not ResourceIdleFacts
        ):
            raise AuthorizationCeremonyUnavailable
        authorization_id = next(iter(rows[schema.HEAD]))
        state = codec.decode_state(rows, events, authorization_id=authorization_id)
        # Row values are scalar immutable projection columns. Copy their
        # containers so subsequent caller bookkeeping cannot rewrite this seed.
        closed_rows = {
            table: {key: dict(row) for key, row in values.items()} for table, values in rows.items()
        }
        closed_graph = {
            name: tuple(dict(row) for row in values) for name, values in graph_facts.items()
        }
        return cls(
            storage_observation,
            authorization_id,
            state,
            closed_rows,
            closed_graph,
            authority,
            inputs,
            idle,
            _FACTORY,
        )

    @classmethod
    def _from_closure(cls, *, storage_observation, closure):
        """Mint this acquisition's facts from privately proven inert provenance."""
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.reuse import (
            CeremonyClosure,
        )
        from branespace.data_layer.common.transactions.observations import detached

        if (
            type(storage_observation) is not CurrentStorageObservation
            or type(closure) is not CeremonyClosure
        ):
            raise AuthorizationCeremonyUnavailable
        state, rows, graph = detached((closure.state, closure.rows, closure.graph))
        return cls(
            storage_observation,
            closure.authorization_id,
            state,
            rows,
            graph,
            None,
            None,
            None,
            _FACTORY,
        )
