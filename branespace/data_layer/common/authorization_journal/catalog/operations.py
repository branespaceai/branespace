"""Validation of canonical catalog events against their stored projections."""


def has_catalog_projection(store, current, first, participants, brane, relation, kind):
    if current is None:
        if brane is not None or relation is not None:
            raise ValueError
        return False
    store._require_brane(brane, first)
    if relation is None or (
        relation.relation_type,
        relation.participants,
        relation.source_event_id,
        relation.weight,
        relation.schema_version,
    ) != (kind, participants, first.id, 1.0, 1):
        raise ValueError
    return True


def readiness_mismatch(original, value, readiness, selected_definitions, matches):
    return (
        readiness.record.payload["authority_scope"] != value["authority_scope"]
        or readiness.record.payload["connection_id"] != value["connection_id"]
        or readiness.record.payload["connection_revision"] != value["connection_revision"]
        or readiness.record.grant != original.record.grant
        or not matches(
            readiness,
            selected_definitions,
            original_catalog_digest=original.terminal_fact["catalog_digest"],
        )
    )


def observation_conflict(store, currentness, parse):
    if currentness is None:
        raise ValueError
    if currentness["conflict_payload_json"] is None:
        return False
    fact = parse(currentness["conflict_payload_json"], maximum_bytes=32_768)
    # Validate the conflicting canonical lineage and projections before
    # interpreting it. Corruption also blocks admission.
    current = store.get(fact["operation_id"])
    if current is None or current.state != "observed":
        raise ValueError
    return True
