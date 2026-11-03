"""Bounded raw resource facts whose complete native mutation clock is unchanged.

The caller still acquires current storage admission and validates the native
snapshot at every boundary. These detached records are not an authority result.
"""

from dataclasses import replace

from branespace.data_layer.authorization_journal.phase import queries
from branespace.data_layer.transactions.observations import detached
from branespace.data_layer.transactions.phase import require_observation
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

from .decoding import _copy

MAX_RETAINED_BYTES = 4 * 1024 * 1024


def copy_facts(facts, observation):
    """Keep the closed factory identity while detaching every mutable DTO backing."""
    current, inputs, activations, invocation, permissions, frontier = detached(
        (
            facts.current,
            facts.inputs,
            facts.activations,
            facts.invocation,
            facts.permissions,
            facts.frontier,
        )
    )
    return replace(
        facts,
        storage_observation=observation,
        ceremony=_copy(facts.ceremony, observation),
        current=current,
        inputs=inputs,
        activations=activations,
        invocation=invocation,
        permissions=permissions,
        frontier=frontier,
        _writer_origin=None,
        _projection=None,
    )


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
