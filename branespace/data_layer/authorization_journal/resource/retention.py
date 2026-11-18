"""Fresh admission and protected change proofs for inert OAuth provenance.

Resource permission, lease and invocation authority is always reacquired.
"""

from branespace.data_layer.authorization_journal.phase import queries
from branespace.data_layer.transactions.phase import require_observation
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

MAX_RETAINED_BYTES = 4 * 1024 * 1024


def admission(reader, storage, runtime_cursor, *, committed_change=False):
    """Fresh finite admission and runtime-generation proof, with no OAuth payload."""
    components, pins = reader._components, reader._pins
    access = components.access(storage._connection)
    if components.storage_acquire is not None:
        records = components.storage_acquire(
            read=lambda sql, parameters: access.read(sql, parameters, queries.MAX_PHASE_ROWS),
            expected_history=pins[2],
            cursor=runtime_cursor,
        )
        if committed_change:
            # Oracle's existing native admission stages locator and payload.
            # The fixed snapshot retains their original witness; its complete
            # clock is an explicit additional statement, never an omitted row.
            records = (*records, *queries.acquire(
                (components.mutation_parts(),), read=access.read, dialect=access.dialect,
            ))
    else:
        checkpoint = (components.mutation_parts(),) if committed_change else ()
        records = queries.acquire(
            (components.storage_parts(expected_history=pins[2], cursor=runtime_cursor), *checkpoint),
            read=access.read,
            dialect=access.dialect,
        )
    grouped = queries.split_records(tuple(records))
    expected = {"storage", "committed"} if committed_change else {"storage"}
    if any(values for name, values in grouped.items() if name not in expected):
        raise AuthorizationCeremonyUnavailable
    observed = components.storage_decode(
        grouped["storage"],
        expected_identity=pins[0],
        expected_revision=pins[1],
        expected_history=pins[2],
        cursor=runtime_cursor,
    )
    require_observation(observed, identity=pins[0], revision=pins[1], history=pins[2])
    if committed_change:
        return observed, components.mutation_decode(grouped["committed"])
    return observed



def authorization_proof(reader, storage, observation, clock):
    """Use the exact fixed result's clock, or the ordinary coherent-phase proof."""
    from importlib import import_module

    from branespace.data_layer.transactions.observations import observe_closed_prompt_reads

    dialect = reader._components.dialect
    if dialect in ("sqlite", "postgresql"):
        native = import_module(f"branespace.data_layer.{dialect}.transactions.fixed_reads")
        if type(storage) is native._ResourceSession:
            return observe_closed_prompt_reads(storage, dialect=dialect, observation=observation,
                                              clock=clock, dependency="authorization")
    if (storage.transactions._scope is None
            and getattr(storage.transactions, "_read_acquisition", None) is not None
            and reader._components.mutation_parts is not None):
        return observe_closed_prompt_reads(storage, dialect=dialect, observation=observation,
                                          clock=clock, dependency="authorization")
    return storage.observe_prompt_reads(dependency="authorization")
