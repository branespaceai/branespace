"""Private ownership projected from exact canonical graph facts."""

import json

from pymysql import Connection

from branespace.data_layer.common.transactions.fact_readers import (
    local_identity_proves_private_scope,
)
from branespace.data_layer.common.transactions.phase import read_observed_record, repository_write
from branespace.data_layer.common.transactions.query_parts import owned_resource_statement
from branespace.data_layer.mysql.database.statements import execute, rows
from branespace.data_layer.mysql.governance.identity.current import require_private_scope
from branespace.data_layer.mysql.runtime.exclusions import excluded_conversation_ids
from branespace.data_layer.mysql.substrate.events import _event
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceAuthorityError,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)

_FACT_COLUMNS = {
    "n": ("id", "brane_type", "source_event_id", "created_at"),
    "c": ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at"),
    "r": ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version"),
    "e": ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at"),
    "p": ("position", "role", "target_type", "target_id"),
}
_FACT_SELECT = ",".join(
    f"{alias}.{name} AS {alias}_{name}" for alias, names in _FACT_COLUMNS.items() for name in names
)
_OWNED_RESOURCE_QUERY = owned_resource_statement(
    dialect="mysql",
    ownership_fields=tuple(ResourceOwnership.__dataclass_fields__),
    fact_columns=_FACT_COLUMNS,
)
# Fetch complete canonical evidence together. Candidate ambiguity and excess
# participants remain visible, but an invalid graph cannot expand the result.
_FACT_QUERY = (
    "WITH ownership_candidates AS (SELECT r.id FROM relations r "
    "JOIN relation_participants p ON p.relation_id=r.id "
    "AND p.role='resource' AND p.target_type='brane' "
    "WHERE r.relation_type=%(kind)s AND p.target_id=%(resource_id)s LIMIT 2) "
    "SELECT " + _FACT_SELECT + ","
    "(SELECT COUNT(*) FROM ownership_candidates) AS candidate_count,"
    "(SELECT MIN(id) FROM ownership_candidates) AS candidate_id "
    "FROM branes n "
    "LEFT JOIN events c ON c.id=n.source_event_id "
    "LEFT JOIN relations r ON r.id=%(relation_id)s "
    "LEFT JOIN events e ON e.id=%(event_id)s "
    "LEFT JOIN relation_participants p ON p.relation_id=r.id "
    "WHERE n.id=%(resource_id)s ORDER BY p.position LIMIT 4"
)


_BATCH_QUERY = (
    "WITH wanted AS (SELECT w.resource_id COLLATE utf8mb4_0900_bin AS resource_id,"
    "w.relation_id COLLATE utf8mb4_0900_bin AS relation_id,"
    "w.event_id COLLATE utf8mb4_0900_bin AS event_id "
    "FROM JSON_TABLE(%(wanted)s, '$[*]' COLUMNS(resource_id VARCHAR(36) PATH "
    "'$.resource_id',relation_id VARCHAR(36) PATH '$.relation_id',event_id VARCHAR(36) PATH "
    "'$.event_id')) w) SELECT " + _FACT_SELECT + ","
    "CASE WHEN oc.id IS NULL THEN 0 ELSE 1 END AS candidate_count,oc.id AS candidate_id "
    "FROM wanted w JOIN branes n ON n.id=w.resource_id "
    "LEFT JOIN events c ON c.id=n.source_event_id "
    "LEFT JOIN relations r ON r.id=w.relation_id "
    "LEFT JOIN events e ON e.id=w.event_id "
    "LEFT JOIN LATERAL (SELECT cr.id FROM relation_participants cp "
    "JOIN relations cr ON cr.id=cp.relation_id WHERE cp.target_type='brane' "
    "AND cp.target_id=w.resource_id AND cp.role='resource' AND cr.relation_type=%(kind)s LIMIT 2) oc ON TRUE "
    "LEFT JOIN LATERAL (SELECT * FROM relation_participants "
    "WHERE relation_id=r.id ORDER BY position LIMIT 4) p ON TRUE "
    "ORDER BY n.id,oc.id,p.position"
)


def _fact_record(row, alias):
    return {name: row[alias + "_" + name] for name in _FACT_COLUMNS[alias]}


class MySQLResourceOwnershipStore:
    def __init__(
        self, connection: Connection, transactions: MySQLUnitOfWork, *, local_identity=None
    ) -> None:
        self._connection = connection
        self._transactions = transactions
        self._local_identity = local_identity

    def require_private_scope(self, principal_scope: PrincipalScope) -> None:
        with self._transactions.coherent_read():
            if not local_identity_proves_private_scope(self, principal_scope):
                require_private_scope(self._connection, principal_scope)

    def create(self, ownership: ResourceOwnership, *, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self.require_private_scope(
            PrincipalScope(ownership.principal_id, ownership.private_space_id)
        )
        self._require_ownership_fact(ownership)
        values = {
            "resource_id": ownership.resource_id,
            "principal_id": ownership.principal_id,
            "private_space_id": ownership.private_space_id,
            "ownership_relation_id": ownership.ownership_relation_id,
            "source_event_id": ownership.source_event_id,
        }
        with repository_write(self, scope):
            execute(
                self._connection,
                (
                    "INSERT INTO resource_ownerships (resource_id, principal_id, private_space_id, "
                    "ownership_relation_id, source_event_id) VALUES (%(resource_id)s, "
                    "%(principal_id)s, %(private_space_id)s, %(ownership_relation_id)s, "
                    "%(source_event_id)s)"
                ),
                values,
            )

    def get_owned_many(self, resource_ids, principal_scope):
        from branespace.data_layer.common.transactions.fact_readers import read_owned_records

        return read_owned_records(self, resource_ids, principal_scope, dialect="mysql")

    def get_owned_branes(self, resource_ids, principal_scope):
        from branespace.data_layer.common.transactions.fact_readers import read_owned_records

        return read_owned_records(
            self, resource_ids, principal_scope, dialect="mysql", resources=True
        )

    def get_owned(
        self, resource_id: str, principal_scope: PrincipalScope, *, brane_type: str | None = None
    ) -> ResourceOwnership | None:
        if (
            type(resource_id) is not str
            or type(principal_scope) is not PrincipalScope
            or brane_type is not None
            and (type(brane_type) is not str or not brane_type)
        ):
            raise ResourceAuthorityError("Private ownership selectors are invalid.")
        principal_scope.__post_init__()
        from branespace.data_layer.common.agent_custody.turns.private_owner import (
            owned_resource_key,
        )
        from branespace.data_layer.common.agent_custody.turns.private_visit import (
            admitted_or_current_ownership,
        )

        facts = read_observed_record(
            self,
            participant="ownership",
            key=owned_resource_key(self, resource_id, principal_scope),
            read=lambda: admitted_or_current_ownership(self, resource_id, principal_scope),
        )
        if facts is None:
            return None
        ownership, resource = facts
        if brane_type is not None and resource.brane_type != brane_type:
            raise ResourceAuthorityError("Private resource has a different brane type.")
        return ownership

    def _get_owned(self, resource_id, principal_scope):
        with self._transactions.coherent_read():
            if resource_id in read_observed_record(
                self,
                participant="ownership",
                key=("restored_exclusions",),
                read=lambda: excluded_conversation_ids(self._connection, self._transactions),
            ):
                return None
            parameters = {
                "resource_id": resource_id,
                "principal_id": principal_scope.principal_id,
                "private_space_id": principal_scope.private_space_id,
                "kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
            }
            records = rows(self._connection, _OWNED_RESOURCE_QUERY, parameters)
            if not records:
                return None
            ownership = ResourceOwnership(
                **{
                    name: records[0]["owned_" + name]
                    for name in ResourceOwnership.__dataclass_fields__
                }
            )
            resource = self._require_ownership_records(
                ownership,
                records if records[0]["n_id"] is not None else (),
            )
            return ownership, resource

    def _require_ownership_facts(
        self, ownerships: tuple[ResourceOwnership, ...]
    ) -> tuple[Brane, ...]:
        if (
            type(ownerships) is not tuple
            or len(ownerships) > 101
            or any(type(value) is not ResourceOwnership for value in ownerships)
            or len({value.resource_id for value in ownerships}) != len(ownerships)
        ):
            raise ResourceAuthorityError("Resource ownership page is invalid.")
        if not ownerships:
            return ()
        parameters = {
            "kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
            "wanted": json.dumps(
                [
                    {
                        "resource_id": value.resource_id,
                        "relation_id": value.ownership_relation_id,
                        "event_id": value.source_event_id,
                    }
                    for value in ownerships
                ]
            ),
        }
        grouped = {value.resource_id: [] for value in ownerships}
        records = read_observed_record(
            self,
            participant="ownership",
            key=("ownership_graph", ownerships),
            read=lambda: tuple(rows(self._connection, _BATCH_QUERY, parameters)),
        )
        for record in records:
            resource_id = record["n_id"]
            if resource_id not in grouped or len(grouped[resource_id]) >= 8:
                raise ResourceAuthorityError("Resource ownership evidence exceeds its bound.")
            grouped[resource_id].append(record)
        return tuple(
            self._require_ownership_records(ownership, grouped[ownership.resource_id])
            for ownership in ownerships
        )

    def _require_ownership_fact(self, ownership: ResourceOwnership) -> Brane:
        parameters = {
            "kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
            "resource_id": ownership.resource_id,
            "relation_id": ownership.ownership_relation_id,
            "event_id": ownership.source_event_id,
        }
        records = rows(self._connection, _FACT_QUERY, parameters)
        return self._require_ownership_records(ownership, records)

    @staticmethod
    def _require_ownership_records(ownership, records):
        if (
            len(records) != 3
            or records[0]["candidate_count"] != 1
            or records[0]["candidate_id"] != ownership.ownership_relation_id
        ):
            raise ResourceAuthorityError("Resource ownership is ambiguous or unavailable.")
        first = records[0]
        resource = Brane(**_fact_record(first, "n"))
        created = None if first["c_id"] is None else _event(_fact_record(first, "c"))
        require_brane_fact(resource, created, brane_type=resource.brane_type)
        relation = Relation(
            **_fact_record(first, "r"),
            participants=tuple(RelationParticipant(**_fact_record(row, "p")) for row in records),
        )
        event = None if first["e_id"] is None else _event(_fact_record(first, "e"))
        require_relation_fact(
            relation,
            event,
            relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
            participants=(
                RelationParticipant("resource", RelationTargetType.BRANE, ownership.resource_id, 1),
                RelationParticipant("owner", RelationTargetType.BRANE, ownership.principal_id, 2),
                RelationParticipant(
                    "space", RelationTargetType.BRANE, ownership.private_space_id, 3
                ),
            ),
        )
        if created.sequence >= event.sequence:
            raise ResourceAuthorityError("Resource ownership precedes its canonical resource.")
        return resource
