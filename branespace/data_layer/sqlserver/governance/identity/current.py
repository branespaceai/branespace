"""Fresh, bounded canonical identity facts; no permission result is retained."""

from branespace.data_layer.sqlserver.database.statements import rows
from branespace.data_layer.sqlserver.substrate.events import _event
from branespace.kernel.domain.governance.identity import (
    LOCAL_IDENTITY_EVENT_TYPE,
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

_COLUMNS = {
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


def _limit(statement, count):
    return statement.replace("SELECT ", f"SELECT TOP ({count}) ", 1)


def _branch(role, prefix, source):
    fields = [f"'{role}' AS record_role"]
    native_types = {
        ("b", "local_binding"): "nvarchar(19)",
        ("e", "sequence"): "bigint",
        ("e", "payload_json"): "nvarchar(max)",
        ("r", "weight"): "float",
        ("r", "schema_version"): "bigint",
        ("p", "position"): "bigint",
        ("p", "target_type"): "nvarchar(24)",
    }
    for family, names in _COLUMNS.items():
        for name in names:
            native_type = native_types.get(
                (family, name), "nvarchar(24)" if name == "created_at" else "nvarchar(512)"
            )
            value = f"{prefix}.{name}" if family == prefix else f"CAST(NULL AS {native_type})"
            fields.append(f"{value} AS {family}_{name}")
    return "SELECT " + ",".join(fields) + " FROM " + source


def _query_parts(local, *, retained=False):
    def bind(name):
        return "%(" + name + ")s"

    cold = (
        "NOT EXISTS (SELECT 1 FROM retention_identity_head WHERE revision="
        + bind("retention_known_identity")
        + ")"
        if retained
        else None
    )
    ctes = []
    branches = []
    if local:
        ctes.extend(
            (
                "identity_bindings AS ("
                + _limit(
                    "SELECT * FROM local_identity_bindings" + (" WHERE " + cold if cold else ""), 2
                )
                + ")",
                "identity_events AS ("
                + _limit(
                    "SELECT * FROM events WHERE event_type="
                    + bind("identity_kind")
                    + (" AND " + cold if cold else "")
                    + " ORDER BY sequence",
                    2,
                )
                + ")",
                "identity_scope AS ("
                + _limit("SELECT principal_id,private_space_id FROM identity_bindings", 1)
                + ")",
            )
        )
        branches.extend(
            (
                _branch("binding", "b", "identity_bindings b"),
                _branch("local_event", "e", "identity_events e"),
            )
        )
    else:
        ctes.append(
            "identity_scope AS (SELECT "
            + bind("principal_id")
            + " AS principal_id,"
            + bind("private_space_id")
            + " AS private_space_id)"
        )
    # The indexed lookup skips ordinary resource ownership, whose
    # space participant is position 3. Other position-2 space relations still
    # require type filtering: O(log N + k), not a globally constant-work claim.
    ctes.append(
        "identity_owners AS ("
        + _limit(
            "SELECT r.* FROM relation_participants s JOIN relations r ON r.id=s.relation_id "
            "WHERE s.target_type='brane' AND s.role='space' AND s.position=2 AND "
            "s.target_id=(SELECT private_space_id FROM identity_scope) "
            "AND r.relation_type=" + bind("owner_kind"),
            2,
        )
        + ")"
    )
    # Candidate cardinality remains independent: _scope_facts rejects two owners
    # before interpreting these participants of the first (bounded) candidate.
    ctes.append(
        "identity_participants AS ("
        + _limit(
            "SELECT p.* FROM relation_participants p WHERE p.relation_id=("
            + _limit("SELECT id FROM identity_owners", 1)
            + ") ORDER BY p.position",
            3,
        )
        + ")"
    )
    for role, coordinate in (("principal", "principal_id"), ("space", "private_space_id")):
        branches.append(
            _branch(role, "n", f"branes n WHERE n.id=(SELECT {coordinate} FROM identity_scope)")
        )
        branches.append(
            _branch(
                role + "_event",
                "e",
                "events e WHERE e.id=(SELECT source_event_id FROM branes "
                f"WHERE id=(SELECT {coordinate} FROM identity_scope))",
            )
        )
    branches.extend(
        (
            _branch("owner", "r", "identity_owners r"),
            _branch(
                "owner_event",
                "e",
                "events e WHERE e.id=("
                + _limit("SELECT source_event_id FROM identity_owners", 1)
                + ")",
            ),
            _branch("participant", "p", "identity_participants p"),
        )
    )
    return ctes, branches


def _statement(local):
    ctes, branches = _query_parts(local)
    return (
        "WITH "
        + ",".join(ctes)
        + " "
        + _limit(
            "SELECT * FROM (" + " UNION ALL ".join(branches) + ") identity_facts", _MAX_ROWS + 1
        )
    )


_LOCAL = _statement(True)
_SCOPE = _statement(False)


def _groups(connection, *, scope=None):
    parameters = {"owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE}
    if scope is None:
        parameters["identity_kind"] = LOCAL_IDENTITY_EVENT_TYPE
    else:
        parameters.update(principal_id=scope.principal_id, private_space_id=scope.private_space_id)
    records = rows(connection, _LOCAL if scope is None else _SCOPE, parameters)
    return _group_records(records)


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
        event = _event(_record(_one(grouped, role + "_event"), "e"))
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
    event = _event(_record(_one(grouped, "owner_event"), "e"))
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


def read_local_identity(connection):
    try:
        return _decode_local_groups(_groups(connection))
    except LocalIdentityUnavailable:
        raise
    except KeyError, TypeError, ValueError:
        raise LocalIdentityUnavailable("Local identity graph needs repair.") from None


def _decode_local_groups(grouped):
    try:
        if not grouped["binding"] and not grouped["local_event"]:
            return None
        record = _record(_one(grouped, "binding"), "b")
        event = _event(_record(_one(grouped, "local_event"), "e"))
        if record.pop("local_binding") != LOCAL_OPERATOR_BINDING:
            raise LocalIdentityUnavailable("Local identity binding is invalid.")
        identity = LocalIdentity(**record)
        scope = PrincipalScope(identity.principal_id, identity.private_space_id)
        relation, relation_event = _scope_facts(grouped, scope)
        require_local_identity_fact(identity, event, relation, relation_event)
        return identity
    except LocalIdentityUnavailable:
        raise
    except KeyError, TypeError, ValueError:
        raise LocalIdentityUnavailable("Local identity graph needs repair.") from None


def require_private_scope(connection, scope):
    try:
        _scope_facts(_groups(connection, scope=scope), scope)
    except ResourceAuthorityError:
        raise
    except KeyError, TypeError, ValueError:
        raise ResourceAuthorityError("Private space ownership is unavailable.") from None


def current_identity_query_parts(*, known_revision=None):
    """Bounded canonical identity evidence for a closed, owned acquisition."""
    if known_revision is not None and (type(known_revision) is not int or known_revision < -1):
        raise ValueError("Retained identity revision is invalid.")
    ctes, branches = _query_parts(True, retained=known_revision is not None)
    replacements = (
        ("%(owner_kind)s", "%(identity_owner_kind)s"),
        ("%(identity_kind)s", "%(identity_event_kind)s"),
    )

    def renamed(statement):
        for before, after in replacements:
            statement = statement.replace(before, after)
        return statement

    ctes = [renamed(part) for part in ctes]
    payload = _limit(
        "SELECT * FROM (" + " UNION ALL ".join(branches) + ") identity_payload",
        _MAX_ROWS + 1,
    )
    ctes.append("identity_payload_rows AS (" + payload + ")")
    ctes.append(
        "identity_rows AS (SELECT identity_payload_rows.*,ROW_NUMBER() OVER (ORDER BY "
        "record_role,b_local_binding,e_id,n_id,r_id,p_relation_id,p_position) AS identity_ordinal "
        "FROM identity_payload_rows)"
    )
    role = "'identity_'+identity_row.record_role"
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
    return (
        ctes,
        keys,
        columns,
        joins,
        {
            "identity_owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            "identity_event_kind": LOCAL_IDENTITY_EVENT_TYPE,
            **({"retention_known_identity": known_revision} if known_revision is not None else {}),
        },
    )


def decode_current_identity_records(records):
    """Decode detached rows without SQL; duplicates remain visible to validation."""
    try:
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
        return _decode_local_groups(_group_records(decoded))
    except LocalIdentityUnavailable:
        raise
    except KeyError, TypeError, ValueError:
        raise LocalIdentityUnavailable("Local identity graph needs repair.") from None
