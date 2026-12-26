"""Canonical checks and projection fields for enrolled nodes and retained prior attempts."""

from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE, PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    ATTEMPT_AUTHORITY_BRANE_TYPE,
    ATTEMPT_NODE_RELATION,
    NODE_BRANE_TYPE,
    NODE_OWNERSHIP_RELATION,
    EnrolledNodeError,
    NodeAuthorityScope,
    NodeEnrollment,
    PriorAttemptAuthority,
    PriorAttemptBinding,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType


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


def node_projection_values(node):
    return {key: value for key, value in node.payload().items() if key != "purpose"} | {
        "enrollment_event_id": node.enrollment_event_id,
        "source_event_id": node.source_event_id,
    }


def attempt_projection_values(authority):
    return {key: value for key, value in authority.payload().items() if key != "purpose"} | {
        "retained_event_id": authority.retained_event_id,
        "source_event_id": authority.source_event_id,
    }


def require_current_fact(payload, source_event_id, latest):
    if (
        latest.source != IDENTITY_EVENT_SOURCE
        or latest.id != source_event_id
        or latest.payload != payload
    ):
        raise EnrolledNodeError("Executor authority contradicts current canonical history.")


def authority_scope(row):
    return NodeAuthorityScope(
        row["store_id"],
        row["history_id"],
        row["context_id"],
        PrincipalScope(row["principal_id"], row["private_space_id"]),
    )


def checked_node(store, row, created, latest) -> NodeEnrollment | None:
    if row is None and created is None and latest is None:
        return None
    if row is None or created is None or latest is None:
        raise EnrolledNodeError("Enrolled node projection needs repair.")
    node = NodeEnrollment(
        row["node_id"],
        row["ownership_relation_id"],
        store._scope(row),
        row["credential_id"],
        row["verifier_digest"],
        row["state"],
        row["revision"],
        row["enrollment_event_id"],
        row["source_event_id"],
    )
    store._current_fact(node.payload(), node.source_event_id, latest)
    if node_origin_mismatch(node, created, latest, IDENTITY_EVENT_SOURCE):
        raise EnrolledNodeError("Enrolled node contradicts enrollment history.")
    store._graph(
        node.node_id,
        NODE_BRANE_TYPE,
        node.ownership_relation_id,
        NODE_OWNERSHIP_RELATION,
        (
            RelationParticipant(
                "owner",
                RelationTargetType.BRANE,
                node.authority_scope.principal_scope.principal_id,
                1,
            ),
            RelationParticipant("node", RelationTargetType.BRANE, node.node_id, 2),
        ),
        created.sequence,
    )
    store._credential_fact(node.credential_id, node.verifier_digest, node.node_id, "new_work")
    return node


def checked_attempt(store, row, created, latest, *, scope) -> PriorAttemptAuthority | None:
    if row is None and created is None and latest is None:
        return None
    if row is None or created is None or latest is None:
        raise EnrolledNodeError("Prior attempt projection needs repair.")
    binding = PriorAttemptBinding(
        store._scope(row),
        row["node_id"],
        row["operation_id"],
        row["attempt_id"],
        row["origin_generation"],
        row["evidence_contract"],
    )
    authority = PriorAttemptAuthority(
        row["authority_id"],
        row["node_relation_id"],
        binding,
        row["credential_id"],
        row["verifier_digest"],
        row["intake_state"],
        row["custody_state"],
        row["revision"],
        row["retained_event_id"],
        row["source_event_id"],
    )
    store._current_fact(authority.payload(), authority.source_event_id, latest)
    if attempt_origin_mismatch(binding, authority, created, latest, IDENTITY_EVENT_SOURCE):
        raise EnrolledNodeError("Prior attempt authority contradicts retained history.")
    # Enrollment revocation does not erase already-dispatched attempt custody.
    node = store.get_node(binding.node_id, scope=scope)
    if node is None or node.authority_scope != binding.authority_scope:
        raise EnrolledNodeError("Prior attempt has inconsistent origin identity.")
    store._graph(
        authority.authority_id,
        ATTEMPT_AUTHORITY_BRANE_TYPE,
        authority.node_relation_id,
        ATTEMPT_NODE_RELATION,
        (
            RelationParticipant("node", RelationTargetType.BRANE, binding.node_id, 1),
            RelationParticipant("authority", RelationTargetType.BRANE, authority.authority_id, 2),
        ),
        created.sequence,
    )
    store._credential_fact(
        authority.credential_id,
        authority.verifier_digest,
        binding.node_id,
        "prior_attempt_evidence",
    )
    return authority
