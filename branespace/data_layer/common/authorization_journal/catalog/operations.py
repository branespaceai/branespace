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
