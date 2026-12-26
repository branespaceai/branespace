"""Canonical membership evidence for native stores and fixed entry reads."""

from branespace.kernel.domain.governance.identity import (
    IDENTITY_EVENT_SOURCE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_PROVISIONED,
    MEMBERSHIP_ACTIVATED,
    MEMBERSHIP_REVOKED,
    ManagedIdentityDenied,
    ManagedIdentityError,
    ManagedMembership,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.services.branes.identity_facts import require_relation_fact
from branespace.kernel.services.branes.managed_identity import require_membership_history

_MEMBERSHIP_COLUMNS = (
    "context_id",
    "principal_id",
    "private_space_id",
    "ownership_relation_id",
    "binding_event_id",
    "state",
    "revision",
    "source_event_id",
    "binding_source_event_id",
    "bound_context",
    "bound_issuer",
    "bound_subject",
)


def membership_from_binding(key, record, binding):
    membership = ManagedMembership(
        key,
        PrincipalScope(record["principal_id"], record["private_space_id"]),
        record["ownership_relation_id"],
        record["binding_event_id"],
        record["state"],
        record["revision"],
        record["source_event_id"],
    )
    if (
        binding.id != membership.binding_event_id
        or binding.id != record["binding_source_event_id"]
        or binding.source != IDENTITY_EVENT_SOURCE
        or binding.payload != membership.provision_payload()
    ):
        raise ManagedIdentityError("Managed identity binding contradicts its event.")
    return membership


def require_latest_membership(membership, binding, latest):
    expected_type = (
        MANAGED_PROVISIONED
        if membership.revision == 1
        else MEMBERSHIP_ACTIVATED
        if membership.state == "active"
        else MEMBERSHIP_REVOKED
    )
    expected_payload = (
        membership.provision_payload() if membership.revision == 1 else membership.state_payload()
    )
    if (
        latest is None
        or latest.id != membership.source_event_id
        or latest.source != IDENTITY_EVENT_SOURCE
        or latest.event_type != expected_type
        or latest.payload != expected_payload
        or latest.sequence < binding.sequence
        or (membership.revision == 1 and membership.state != "active")
    ):
        raise ManagedIdentityError("Managed membership contradicts current history.")


def require_membership_owner(membership, binding, relation, relation_source):
    require_relation_fact(
        relation,
        relation_source,
        relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
        participants=(
            RelationParticipant(
                "owner",
                RelationTargetType.BRANE,
                membership.principal_scope.principal_id,
                1,
            ),
            RelationParticipant(
                "space",
                RelationTargetType.BRANE,
                membership.principal_scope.private_space_id,
                2,
            ),
        ),
    )
    if relation_source is None or relation_source.sequence >= binding.sequence:
        raise ManagedIdentityError("Managed identity graph provenance needs repair.")


def read_membership(components, connection, key, history):
    native, bind = components.identity, components.bind
    parameters = {
        "context": key.context_id,
        "issuer": key.issuer,
        "subject": key.subject,
        "provision": MANAGED_PROVISIONED,
        "activated": MEMBERSHIP_ACTIVATED,
        "revoked": MEMBERSHIP_REVOKED,
        "owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    }
    binding_predicate = (
        f"b.context_id={bind('context')} AND b.issuer={bind('issuer')} "
        f"AND b.subject={bind('subject')}"
    )
    if components.dialect in {"mysql", "oracle", "sqlserver"}:
        binding_predicate = "b.binding_key=" + bind("binding_key")
        parameters["binding_key"] = components.managed_identity._binding_key(key)
    projected = components.limit(
        "SELECT m.*,b.source_event_id AS binding_source_event_id,b.context_id AS bound_context,"
        "b.issuer AS bound_issuer,b.subject AS bound_subject "
        "FROM managed_identity_bindings b JOIN managed_memberships m "
        "ON m.context_id=b.context_id AND m.principal_id=b.principal_id "
        "WHERE " + binding_predicate,
        2,
    )
    context = components.json_equal("payload_json", "context_id", bind("context"))
    provision = components.limit(
        f"SELECT * FROM events WHERE event_type={bind('provision')} "
        f"AND {context} "
        f"AND {components.json_equal('payload_json', 'issuer', bind('issuer'))} "
        f"AND {components.json_equal('payload_json', 'subject', bind('subject'))} "
        "ORDER BY sequence",
        2,
    )
    latest = components.limit(
        f"SELECT e.* FROM events e CROSS JOIN identity_scope i WHERE event_type IN ({bind('provision')},"
        f"{bind('activated')},{bind('revoked')}) AND {context} "
        "AND "
        + components.json_equal("payload_json", "principal_id", "i.principal_id")
        + " ORDER BY sequence DESC",
        1,
    )
    ctes, branches = native._query_parts(False)
    ctes, branches = list(ctes), list(branches)
    if not ctes[0].startswith("identity_scope AS ("):
        raise ManagedIdentityError("Managed identity query shape is unavailable.")
    ctes[0] = (
        "identity_scope AS ("
        + components.limit("SELECT principal_id,private_space_id FROM managed_binding", 1)
        + ")"
    )
    ctes = ["managed_binding AS (" + projected + ")", *ctes]
    ctes += ["managed_provision AS (" + provision + ")", "managed_latest AS (" + latest + ")"]
    branches.extend(
        (
            native._branch("managed_provision", "e", "managed_provision e"),
            native._branch("managed_latest", "e", "managed_latest e"),
        )
    )

    # Existing native graph branches retain their exact types and ambiguity
    # bounds. Membership adds scalar columns only, never a JSON aggregation.
    def empty_column(name):
        if components.dialect in {"postgresql", "sqlserver"} and name == "revision":
            value = "CAST(NULL AS bigint)"
        elif components.dialect == "sqlserver":
            value = "CAST(NULL AS nvarchar(2048))"
        else:
            value = "NULL"
        return value + " AS managed_" + name

    nulls = ",".join(empty_column(name) for name in _MEMBERSHIP_COLUMNS)
    branches = [value.replace(" FROM ", "," + nulls + " FROM ", 1) for value in branches]
    empty = native._branch("managed_binding", "m", "managed_binding m")
    branches.append(
        empty.replace(
            " FROM ",
            ","
            + ",".join("m." + name + " AS managed_" + name for name in _MEMBERSHIP_COLUMNS)
            + " FROM ",
            1,
        )
    )
    sql = (
        "WITH "
        + ",".join(ctes)
        + " "
        + components.limit("SELECT * FROM (" + " UNION ALL ".join(branches) + ") managed_facts", 21)
    )
    records = components.read(connection, sql, parameters)
    return _decode(components, records, key, history)


def _decode(components, records, key, history):
    if len(records) > 20:
        raise ManagedIdentityError("Managed identity evidence exceeds its bound.")
    roles = {name: [] for name in ("managed_binding", "managed_provision", "managed_latest")}
    graph = []
    for row in records:
        if row["record_role"] in roles:
            roles[row["record_role"]].append(row)
        else:
            graph.append(row)
    if not roles["managed_binding"] and not roles["managed_provision"]:
        raise ManagedIdentityDenied("No active managed membership is available.")
    if any(len(values) != 1 for values in roles.values()):
        raise ManagedIdentityError("Managed identity binding needs repair.")
    values = {name: roles["managed_binding"][0]["managed_" + name] for name in _MEMBERSHIP_COLUMNS}
    if (values["bound_context"], values["bound_issuer"], values["bound_subject"]) != (
        key.context_id,
        key.issuer,
        key.subject,
    ):
        raise ManagedIdentityError("Managed identity index is inconsistent.")
    membership = ManagedMembership(
        key,
        PrincipalScope(values["principal_id"], values["private_space_id"]),
        values["ownership_relation_id"],
        values["binding_event_id"],
        values["state"],
        values["revision"],
        values["source_event_id"],
    )
    native = components.identity
    provision = components.event(native._record(roles["managed_provision"][0], "e"))
    latest = components.event(native._record(roles["managed_latest"][0], "e"))
    if (
        values["context_id"] != key.context_id
        or provision.id != membership.binding_event_id
        or provision.id != values["binding_source_event_id"]
        or provision.source != IDENTITY_EVENT_SOURCE
        or provision.payload != membership.provision_payload()
    ):
        raise ManagedIdentityError("Managed identity binding contradicts its event.")
    expected = (
        MANAGED_PROVISIONED
        if membership.revision == 1
        else (MEMBERSHIP_ACTIVATED if membership.state == "active" else MEMBERSHIP_REVOKED)
    )
    if (
        latest.id != membership.source_event_id
        or latest.source != IDENTITY_EVENT_SOURCE
        or latest.event_type != expected
        or latest.sequence < provision.sequence
        or latest.payload
        != (
            membership.provision_payload()
            if membership.revision == 1
            else membership.state_payload()
        )
        or membership.revision == 1
        and membership.state != "active"
    ):
        raise ManagedIdentityError("Managed membership contradicts current history.")
    relation, event = native._scope_facts(native._group_records(graph), membership.principal_scope)
    if relation.id != membership.ownership_relation_id or event.sequence >= provision.sequence:
        raise ManagedIdentityError("Managed identity graph provenance needs repair.")
    require_membership_history(membership, latest, history)
    return membership
