"""Compose native grant projections and protected revision heads for exact selectors."""

from branespace.data_layer.common.transactions.fact_readers import (
    _authority_rename,
    decode_heads,
    grant_value,
)


def grant_parts(components, selectors, *, protected, known=None):
    parts = []
    for index, grant in enumerate(selectors):
        prefix = f"authority_grant_{index}_"
        head = None
        if protected and known is not None:
            head = (-1, -1) if known[index] is None else known[index].head
        raw = [components.head_parts(grant=grant)] if protected else []
        raw.append(components.grants.current_grant_query_parts(grant, known_head=head))
        for ctes, keys, fields, joins, parameters in raw:
            keys = [
                key.replace(
                    "SELECT 'operation_grant','1',NULL",
                    "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position",
                )
                for key in keys
            ]
            part = _authority_rename(
                (ctes, keys, fields, joins, parameters), "retention_", prefix + "retention_"
            )
            parts.append(_authority_rename(part, "operation_", prefix))
    return tuple(parts)


def grant_head_parts(components, selectors):
    return tuple(
        _authority_rename(
            components.head_parts(grant=grant), "retention_", f"authority_grant_{index}_retention_"
        )
        for index, grant in enumerate(selectors)
    )


def admitted_grants(store, selectors, scope, components):
    """A newly read exact head can confirm a previously validated grant in this snapshot."""
    from branespace.data_layer.common.transactions.admission_rows import observed_visit_heads
    from branespace.data_layer.common.transactions.fact_readers import fixed_fact_program

    phase = getattr(store._transactions, "_storage_phase", None)
    observation = getattr(phase, "observation", None)
    if (
        scope is None
        or not getattr(observation, "grant_heads", ())
        or phase.session.scoped_permissions is not store
        or not fixed_fact_program(components)
        or observed_visit_heads(store, "scoped_permissions") is None
    ):
        return {}
    result = {}
    for selector, rows in observation.grant_heads:
        if selector not in selectors:
            continue
        _, head = decode_heads(rows, grant=selector)
        known = scope.known(selector)
        if known is not None and head == known.head:
            result[selector] = known.value
    return result


def selected_grant_rows(rows, index):
    """Keep only one grant's raw evidence. Validation happens when its caller asks."""
    prefix = f"authority_grant_{index}_"
    selected = []
    for row in rows:
        role = row["record_role"]
        if not role.startswith(prefix):
            continue
        record = {key: row[key] for key in ("record_key", "record_position")}
        for key in tuple(row.keys()):  # SQLite Row iterates values when used directly.
            if key.startswith(prefix):
                name = key.removeprefix(prefix)
                record[name if name.startswith("retention_") else "operation_" + name] = row[key]
        role = role.removeprefix(prefix)
        record["record_role"] = role if role.startswith("retention_") else "operation_" + role
        selected.append(record)
    return tuple(selected)


def decode_grant(rows, grant, components, *, scope, known=None):
    heads = tuple(row for row in rows if row["record_role"].startswith("retention_"))
    payload = tuple(row for row in rows if not row["record_role"].startswith("retention_"))
    decode = components.grants.decode_current_grant_records
    if scope is None:
        return decode(payload, grant)
    _, head = decode_heads(heads, grant=grant)
    return grant_value(scope, grant, head, known, payload, decode)
