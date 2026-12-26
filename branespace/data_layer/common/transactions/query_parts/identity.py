"""Bounded identity query parts and canonical private ownership checks."""

from types import MappingProxyType

from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
    read_stored_event,
)
from branespace.kernel.domain.governance.identity import (
    LOCAL_OPERATOR_BINDING,
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    LocalIdentity,
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_local_identity_fact,
    require_relation_fact,
)

_COLUMNS = MappingProxyType(
    {
        "b": (
            "local_binding",
            "principal_id",
            "private_space_id",
            "ownership_relation_id",
            "source_event_id",
        ),
        "e": ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at"),
        "n": ("id", "brane_type", "source_event_id", "created_at"),
        "r": ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version"),
        "p": ("relation_id", "position", "role", "target_type", "target_id"),
    }
)
_ROLES = (
    "binding",
    "local_event",
    "principal",
    "principal_event",
    "space",
    "space_event",
    "owner",
    "owner_event",
    "participant",
)
_MAX_ROWS = 15


def plain_identity_branch(role, prefix, source):
    fields = [f"'{role}' AS record_role"]
    for family, names in _COLUMNS.items():
        for name in names:
            value = f"{prefix}.{name}" if family == prefix else "NULL"
            fields.append(f"{value} AS {family}_{name}")
    return "SELECT " + ",".join(fields) + " FROM " + source


def local_identity_parts(
    *,
    branch,
    limit,
    event_kind,
    condition=None,
    scope="SELECT principal_id,private_space_id FROM identity_bindings",
):
    ctes = [
        "identity_bindings AS ("
        + limit(
            "SELECT * FROM local_identity_bindings" + (" WHERE " + condition if condition else ""),
            2,
        )
        + ")",
        "identity_events AS ("
        + limit(
            "SELECT * FROM events WHERE event_type="
            + event_kind
            + (" AND " + condition if condition else "")
            + " ORDER BY sequence",
            2,
        )
        + ")",
        "identity_scope AS (" + limit(scope, 1) + ")",
    ]
    branches = [
        branch("binding", "b", "identity_bindings b"),
        branch("local_event", "e", "identity_events e"),
    ]
    return ctes, branches


def append_identity_graph(ctes, branches, *, branch, limit):
    # Candidate cardinality remains independent: _scope_facts rejects two owners
    # before interpreting these participants of the first (bounded) candidate.
    ctes.append(
        "identity_participants AS ("
        + limit(
            "SELECT p.* FROM relation_participants p WHERE p.relation_id=("
            + limit("SELECT id FROM identity_owners", 1)
            + ") ORDER BY p.position",
            3,
        )
        + ")"
    )
    for role, coordinate in (("principal", "principal_id"), ("space", "private_space_id")):
        branches.append(
            branch(role, "n", f"branes n WHERE n.id=(SELECT {coordinate} FROM identity_scope)")
        )
        branches.append(
            branch(
                role + "_event",
                "e",
                "events e WHERE e.id=(SELECT source_event_id FROM branes "
                f"WHERE id=(SELECT {coordinate} FROM identity_scope))",
            )
        )
    branches.extend(
        (
            branch("owner", "r", "identity_owners r"),
            branch(
                "owner_event",
                "e",
                "events e WHERE e.id=("
                + limit("SELECT source_event_id FROM identity_owners", 1)
                + ")",
            ),
            branch("participant", "p", "identity_participants p"),
        )
    )


def identity_statement(ctes, branches, *, limit):
    return (
        "WITH "
        + ",".join(ctes)
        + " "
        + limit(
            "SELECT * FROM (" + " UNION ALL ".join(branches) + ") identity_facts", _MAX_ROWS + 1
        )
    )


def numbered_identity_rows(ctes, branches, *, limit, role):
    payload = limit(
        "SELECT * FROM (" + " UNION ALL ".join(branches) + ") identity_payload",
        _MAX_ROWS + 1,
    )
    ctes.append("identity_payload_rows AS (" + payload + ")")
    ctes.append(
        "identity_rows AS (SELECT identity_payload_rows.*,ROW_NUMBER() OVER (ORDER BY "
        "record_role,b_local_binding,e_id,n_id,r_id,p_relation_id,p_position) AS identity_ordinal "
        "FROM identity_payload_rows)"
    )
    keys = [
        "SELECT " + role + " AS record_role,'1' AS record_key,"
        "identity_row.identity_ordinal AS record_position FROM identity_rows identity_row"
    ]
    columns = [
        f"identity_row.{family}_{name} AS identity_{family}_{name}"
        for family, names in _COLUMNS.items()
        for name in names
    ]
    joins = [
        "LEFT JOIN identity_rows identity_row ON k.record_role="
        + role
        + " AND k.record_key='1' AND k.record_position=identity_row.identity_ordinal"
    ]
    return ctes, keys, columns, joins


def _group_records(records):
    if len(records) > _MAX_ROWS:
        raise ResourceAuthorityError("Private identity evidence exceeds its bound.")
    grouped = {role: [] for role in _ROLES}
    for row in records:
        role = row["record_role"]
        if role not in grouped:
            raise ResourceAuthorityError("Private identity evidence is invalid.")
        grouped[role].append(row)
    return grouped


def _record(row, prefix):
    return {name: row[prefix + "_" + name] for name in _COLUMNS[prefix]}


def _one(grouped, role):
    if len(grouped[role]) != 1:
        raise ResourceAuthorityError("Private identity evidence is missing or ambiguous.")
    return grouped[role][0]


def _scope_facts(grouped, scope):
    sequences = []
    for role, expected, kind in (
        ("principal", scope.principal_id, PRINCIPAL_BRANE_TYPE),
        ("space", scope.private_space_id, PRIVATE_SPACE_BRANE_TYPE),
    ):
        brane = Brane(**_record(_one(grouped, role), "n"))
        event = read_stored_event(_record(_one(grouped, role + "_event"), "e"))
        if brane.id != expected:
            raise ResourceAuthorityError("Private identity evidence belongs to another scope.")
        require_brane_fact(brane, event, brane_type=kind)
        sequences.append(event.sequence)
    record = _record(_one(grouped, "owner"), "r")
    participants = tuple(_record(row, "p") for row in grouped["participant"])
    if len(participants) != 2 or any(row["relation_id"] != record["id"] for row in participants):
        raise ResourceAuthorityError("Private space ownership participants are invalid.")
    relation = Relation(
        **record,
        participants=tuple(
            RelationParticipant(
                row["role"],
                RelationTargetType(row["target_type"]),
                row["target_id"],
                row["position"],
            )
            for row in sorted(participants, key=lambda row: row["position"])
        ),
    )
    event = read_stored_event(_record(_one(grouped, "owner_event"), "e"))
    require_relation_fact(
        relation,
        event,
        relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
        participants=(
            RelationParticipant("owner", RelationTargetType.BRANE, scope.principal_id, 1),
            RelationParticipant("space", RelationTargetType.BRANE, scope.private_space_id, 2),
        ),
    )
    if any(sequence >= event.sequence for sequence in sequences):
        raise ResourceAuthorityError("Private space ownership precedes its canonical identities.")
    return relation, event


def local_identity(grouped):
    if not grouped["binding"] and not grouped["local_event"]:
        return None
    record = _record(_one(grouped, "binding"), "b")
    event = read_stored_event(_record(_one(grouped, "local_event"), "e"))
    if record.pop("local_binding") != LOCAL_OPERATOR_BINDING:
        raise LocalIdentityUnavailable("Local identity binding is invalid.")
    identity = LocalIdentity(**record)
    scope = PrincipalScope(identity.principal_id, identity.private_space_id)
    relation, relation_event = _scope_facts(grouped, scope)
    require_local_identity_fact(identity, event, relation, relation_event)
    return identity


def groups_requiring_binding(records):
    """For nonempty input, require evidence of a local binding."""
    if len(records) > _MAX_ROWS:
        raise ValueError
    restored, ordinals = [], set()
    for row in records:
        role, position = row["record_role"], row["record_position"]
        if (
            role not in {"identity_" + name for name in _ROLES}
            or row["record_key"] != "1"
            or type(position) is not int
            or position < 1
            or position in ordinals
        ):
            raise ValueError
        ordinals.add(position)
        restored.append(
            {
                "record_role": role.removeprefix("identity_"),
                **{
                    f"{family}_{name}": row[f"identity_{family}_{name}"]
                    for family, names in _COLUMNS.items()
                    for name in names
                },
            }
        )
    if ordinals != set(range(1, len(records) + 1)):
        raise ValueError
    grouped = _group_records(restored)
    if records and not grouped["binding"] and not grouped["local_event"]:
        raise ValueError
    return grouped


def groups_allowing_absent_binding(records):
    """Group detached rows even if both the binding and local event are absent."""
    if len(records) > _MAX_ROWS:
        raise ValueError
    decoded, positions = [], []
    for row in records:
        role, position = row["record_role"], row["record_position"]
        if (
            type(role) is not str
            or not role.startswith("identity_")
            or row["record_key"] != "1"
            or type(position) is not int
        ):
            raise ValueError
        positions.append(position)
        value = {
            f"{family}_{name}": row[f"identity_{family}_{name}"]
            for family, names in _COLUMNS.items()
            for name in names
        }
        value["record_role"] = role.removeprefix("identity_")
        decoded.append(value)
    if sorted(positions) != list(range(1, len(records) + 1)):
        raise ValueError
    return _group_records(decoded)
