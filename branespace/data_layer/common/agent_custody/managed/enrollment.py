"""Canonical origin checks for enrolled nodes and retained prior attempts."""


def node_origin_mismatch(node, created, latest, source):
    immutable = (*node.authority_scope.payload(), "node_id", "ownership_relation_id", "purpose")
    return (
        created.id != node.enrollment_event_id
        or created.source != source
        or created.payload.get("state") != "active"
        or created.payload.get("revision") != 1
        or any(created.payload.get(key) != node.payload()[key] for key in immutable)
        or (node.revision == 1) != (created.id == latest.id)
    )


def attempt_origin_mismatch(binding, authority, created, latest, source):
    immutable = (
        *binding.payload(),
        "authority_id",
        "node_relation_id",
        "credential_id",
        "verifier_digest",
        "purpose",
    )
    return (
        created.id != authority.retained_event_id
        or created.source != source
        or created.payload.get("intake_state") != "active"
        or created.payload.get("custody_state") != "unresolved"
        or created.payload.get("revision") != 1
        or any(created.payload.get(key) != authority.payload()[key] for key in immutable)
        or (authority.revision == 1) != (created.id == latest.id)
    )


def credential_mismatch(row, event, expected, allowed_types, source):
    return (
        row is None
        or event is None
        or event.event_type not in allowed_types
        or event.source != source
        or any(
            row[key] != value or event.payload.get(key) != value for key, value in expected.items()
        )
    )
