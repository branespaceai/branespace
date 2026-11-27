"""Compose the closed OAuth read participants into one bounded native statement.

Each participant owns its scalar keys and canonical payload joins. Oracle and SQL Server keep
those joins in separate UNION ALL branches, avoiding optimizer work across
unrelated participants. This module accepts trusted adapter fragments, never SQL
or identifiers supplied by a plugin or request.
"""

from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

# Hard combined cap: ceremony closure <=2,048, current inputs <=96, activation
# <=512. Remaining rows cover admission (including the native migration catalog:
# the current Oracle schema alone supplies 576 migration receipts), resource
# custody, seed coordinates and exact authority. This is not a 64-row admission
# allowance. Overflow always fails; no participant may release a partial proof.
MAX_PHASE_ROWS = 4096


def statement(parts, *, dialect):
    from branespace.data_layer.common.transactions.query_parts import statement as compose

    try:
        return compose(parts, dialect=dialect, maximum_rows=MAX_PHASE_ROWS)
    except ValueError:
        raise AuthorizationCeremonyUnavailable from None


def acquire(parts, *, read, dialect):
    sql, parameters = statement(parts, dialect=dialect)
    # The result and SQL both have a bound, including when native helpers fetch
    # their complete cursor before returning. Overflow is never a partial view.
    return read(sql, parameters, MAX_PHASE_ROWS)


def acquire_admitted(components, *, history, cursor, parts, read):
    from branespace.data_layer.common.transactions.query_parts import admitted_records

    return admitted_records(
        components,
        history=history,
        cursor=cursor,
        parts=parts,
        maximum_rows=MAX_PHASE_ROWS,
        read=lambda sql, values: read(sql, values, MAX_PHASE_ROWS),
    )


def split_records(records):
    """Route rows to their pure owner decoders without interpreting authority."""
    grouped = {
        name: []
        for name in (
            "ceremony",
            "storage",
            "input",
            "activation",
            "authority",
            "seed",
            "resource",
            "committed",
            "permission",
            "projection",
            "receipt",
            "guard",
        )
    }
    for row in records:
        role = row["record_role"]
        if type(role) is not str:
            raise AuthorizationCeremonyUnavailable
        group = next((name for name in grouped if role.startswith(name + "_")), "ceremony")
        grouped[group].append(row)
    return {name: tuple(rows) for name, rows in grouped.items()}
