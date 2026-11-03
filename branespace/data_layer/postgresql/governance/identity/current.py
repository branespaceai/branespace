"""Fresh, bounded canonical identity facts; no permission result is retained."""

from branespace.data_layer.postgresql.substrate.events import _event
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
    return statement + f" LIMIT {count}"


def _branch(role, prefix, source):
    fields = [f"'{role}' AS record_role"]
    numeric = {
        ("e", "sequence"): "bigint",
        ("r", "weight"): "double precision",
        ("r", "schema_version"): "bigint",
        ("p", "position"): "bigint",
    }
    for family, names in _COLUMNS.items():
        for name in names:
            value = (
                f"{prefix}.{name}"
                if family == prefix
                else "CAST(NULL AS " + numeric.get((family, name), "text") + ")"
            )
            fields.append(f"{value} AS {family}_{name}")
    return "SELECT " + ",".join(fields) + " FROM " + source


def _query_parts(local):
    def bind(name):
        return "%(" + name + ")s"

    ctes = []
    branches = []
    if local:
        ctes.extend(
            (
                "identity_bindings AS (" + _limit("SELECT * FROM local_identity_bindings", 2) + ")",
                "identity_events AS ("
                + _limit(
                    "SELECT * FROM events WHERE event_type="
                    + bind("identity_kind")
                    + " ORDER BY sequence",
                    2,
                )
                + ")",
                "identity_scope AS ("
                # Binding columns use C collation; physical graph keys use the
                # database default. Match that index collation for acquisition;
                # untouched binding facts and exact Python IDs still validate it.
                + _limit(
                    'SELECT principal_id COLLATE "default" AS principal_id,'
                    'private_space_id COLLATE "default" AS private_space_id FROM identity_bindings',
                    1,
                )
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
    # The exact CASE key excludes the broader target index, which can otherwise
    # scan every resource in this space before rejecting its position-3 edge.
    # Each candidate resolves one unique relation. The inner limit keeps this
    # correlated key probe from becoming a full relations-table hash build.
    ctes.append(
        "identity_owners AS ("
        + _limit(
            "SELECT r.* FROM relation_participants s CROSS JOIN LATERAL ("
            "SELECT * FROM relations WHERE id=s.relation_id AND relation_type="
            + bind("owner_kind")
            + " LIMIT 1) r "
            "WHERE CASE WHEN s.target_type='brane' AND s.role='space' AND s.position=2 "
            "THEN s.target_id END=(SELECT private_space_id FROM identity_scope)",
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
    return tuple(ctes), tuple(branches)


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


def current_identity_query_parts(*, known_revision=None):
    """Bounded canonical identity evidence for one caller-owned composite read."""
    ctes, branches = _query_parts(True)
    ctes = [part.replace("%(owner_kind)s", "%(identity_owner_kind)s") for part in ctes]
    parameters = {
        "identity_owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
        "identity_kind": LOCAL_IDENTITY_EVENT_TYPE,
    }
    if known_revision is not None:
        if type(known_revision) is not int or not -1 <= known_revision < 2**63:
            raise ValueError("Retained identity revision is invalid.")
        parameters["retention_known_identity"] = known_revision
        cold = (
            "NOT EXISTS (SELECT 1 FROM retention_identity_head "
            "WHERE revision=%(retention_known_identity)s)"
        )
        ctes[0] = ctes[0].replace(
            "local_identity_bindings", "local_identity_bindings WHERE " + cold, 1
        )
        ctes[1] = ctes[1].replace("WHERE event_type", "WHERE " + cold + " AND event_type", 1)
    ctes = tuple(ctes)
    # The payload is bounded before numbering. Ordinal keys keep duplicate
    # witnesses distinct even when the outer composer unions its key branches.
    ctes += (
        "identity_payload AS (" + _limit(" UNION ALL ".join(branches), _MAX_ROWS + 1) + ")",
        "identity_rows AS (SELECT identity_payload.*,"
        "ROW_NUMBER() OVER (ORDER BY record_role) AS identity_ordinal FROM identity_payload)",
    )
    role = "'identity_' || identity_rows.record_role"
    return (
        ctes,
        (
            "SELECT " + role + " AS record_role,'1' AS record_key,"
            "identity_ordinal AS record_position FROM identity_rows",
        ),
        tuple(
            f"identity_rows.{family}_{name} AS identity_{family}_{name}"
            for family, names in _COLUMNS.items()
            for name in names
        ),
        (
            "LEFT JOIN identity_rows ON k.record_role="
            + role
            + " AND k.record_key='1' AND k.record_position=identity_rows.identity_ordinal",
        ),
        parameters,
    )


def decode_current_identity_records(records):
    """Decode every witness with the same canonical graph checks as an isolated read."""
    try:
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
        return _decode_local_groups(grouped)
    except LocalIdentityUnavailable:
        raise
    except KeyError, TypeError, ValueError:
        raise LocalIdentityUnavailable("Local identity graph needs repair.") from None


def _groups(connection, *, scope=None):
    parameters = {"owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE}
    if scope is None:
        parameters["identity_kind"] = LOCAL_IDENTITY_EVENT_TYPE
    else:
        parameters.update(principal_id=scope.principal_id, private_space_id=scope.private_space_id)
    records = connection.execute(_LOCAL if scope is None else _SCOPE, parameters).fetchall()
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


def _decode_local_groups(grouped):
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


def read_local_identity(connection):
    try:
        return _decode_local_groups(_groups(connection))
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
