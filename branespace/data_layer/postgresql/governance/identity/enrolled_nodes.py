"""Canonical-fact-checked node projections on the caller's PostgreSQL connection."""

from psycopg import Connection, IntegrityError

from branespace.data_layer.postgresql.governance.identity.managed_identity import (
    PostgreSQLManagedIdentityStore,
)
from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryReader
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE, PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    ATTEMPT_AUTHORITY_BRANE_TYPE,
    ATTEMPT_AUTHORITY_CHANGED,
    ATTEMPT_AUTHORITY_RETAINED,
    ATTEMPT_NODE_RELATION,
    NODE_BRANE_TYPE,
    NODE_CHANGED,
    NODE_ENROLLED,
    NODE_OWNERSHIP_RELATION,
    EnrolledNodeDenied,
    EnrolledNodeError,
    ExternalIdentityKey,
    ManagedIdentityDenied,
    NodeAuthorityScope,
    NodeEnrollment,
    PriorAttemptAuthority,
    PriorAttemptBinding,
    _node_uuid,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)
from branespace.kernel.services.branes.managed_identity import require_membership_history


class PostgreSQLEnrolledNodeStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def require_membership(
        self, authority_scope: NodeAuthorityScope, *, scope: TransactionScope
    ) -> None:
        self._active(scope)
        rows = self._connection.execute(
            """SELECT issuer, subject FROM managed_identity_bindings
            WHERE context_id = %s AND principal_id = %s ORDER BY issuer, subject LIMIT 1""",
            (authority_scope.context_id, authority_scope.principal_scope.principal_id),
        ).fetchall()
        if not rows:
            raise EnrolledNodeDenied("No current membership admits this node.")
        # This lookup validates canonical membership, binding and scope facts;
        # reading the mutable membership row alone would permit resurrection.
        membership = PostgreSQLManagedIdentityStore(
            self._connection, transactions=self._transactions
        ).get_binding(
            ExternalIdentityKey(authority_scope.context_id, rows[0]["issuer"], rows[0]["subject"])
        )
        if (
            membership is None
            or membership.state != "active"
            or membership.principal_scope != authority_scope.principal_scope
        ):
            raise EnrolledNodeDenied("No current membership admits this node.")
        history = PostgreSQLHistoryReader(self._connection, self._transactions).current(scope=scope)
        if (authority_scope.store_id, authority_scope.history_id) != (
            history.identity.store_id,
            history.history_id,
        ):
            raise EnrolledNodeDenied("Node authority belongs to another history.")
        try:
            require_membership_history(
                membership,
                PostgreSQLEventStore(self._connection, self._transactions).get_event(
                    membership.source_event_id
                ),
                history,
            )
        except ManagedIdentityDenied:
            raise EnrolledNodeDenied("Current-history membership is unavailable.") from None

    def get_node(self, node_id: str, *, scope: TransactionScope) -> NodeEnrollment | None:
        self._active(scope)
        row = self._connection.execute(
            "SELECT * FROM enrolled_nodes WHERE node_id = %s", (node_id,)
        ).fetchone()
        created, latest = self._history(NODE_ENROLLED, NODE_CHANGED, "node_id", node_id)
        if row is None and created is None and latest is None:
            return None
        if row is None or created is None or latest is None:
            raise EnrolledNodeError("Enrolled node projection needs repair.")
        node = NodeEnrollment(
            row["node_id"],
            row["ownership_relation_id"],
            self._scope(row),
            row["credential_id"],
            row["verifier_digest"],
            row["state"],
            row["revision"],
            row["enrollment_event_id"],
            row["source_event_id"],
        )
        self._current_fact(node.payload(), node.source_event_id, latest)
        immutable = (*node.authority_scope.payload(), "node_id", "ownership_relation_id", "purpose")
        if (
            created.id != node.enrollment_event_id
            or created.source != IDENTITY_EVENT_SOURCE
            or created.payload.get("state") != "active"
            or created.payload.get("revision") != 1
            or any(created.payload.get(key) != node.payload()[key] for key in immutable)
            or (node.revision == 1) != (created.id == latest.id)
        ):
            raise EnrolledNodeError("Enrolled node contradicts enrollment history.")
        self._graph(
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
        self._credential_fact(node.credential_id, node.verifier_digest, node.node_id, "new_work")
        return node

    def find_node_by_credential(
        self, credential_id: str, *, scope: TransactionScope
    ) -> NodeEnrollment | None:
        self._active(scope)
        _node_uuid(credential_id)
        rows = self._connection.execute(
            "SELECT node_id FROM enrolled_nodes WHERE credential_id = %s "
            "UNION SELECT node_id FROM enrolled_node_credentials WHERE credential_id = %s AND purpose = 'new_work' "
            "UNION SELECT payload_json::jsonb->>'node_id' FROM events "
            "WHERE event_type IN (%s, %s) AND (payload_json::jsonb->>'credential_id') = %s COLLATE \"C\" LIMIT 2",
            (credential_id, credential_id, NODE_ENROLLED, NODE_CHANGED, credential_id),
        ).fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise EnrolledNodeError("Credential history has conflicting node identities.")
        node = self.get_node(rows[0]["node_id"], scope=scope)
        registration = self._connection.execute(
            "SELECT verifier_digest FROM enrolled_node_credentials WHERE credential_id = %s",
            (credential_id,),
        ).fetchone()
        if node is None or registration is None:
            raise EnrolledNodeError("Credential history needs canonical projection repair.")
        self._credential_fact(
            credential_id, registration["verifier_digest"], node.node_id, "new_work"
        )
        return node

    def create_node(self, node: NodeEnrollment, *, scope: TransactionScope) -> None:
        self._active(scope)
        self._insert(
            "enrolled_nodes",
            {key: value for key, value in node.payload().items() if key != "purpose"}
            | {
                "enrollment_event_id": node.enrollment_event_id,
                "source_event_id": node.source_event_id,
            },
        )
        self._register(
            node.credential_id, node.verifier_digest, node.node_id, "new_work", node.source_event_id
        )

    def update_node(
        self, node: NodeEnrollment, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        current = self._connection.execute(
            "SELECT credential_id FROM enrolled_nodes WHERE node_id = %s", (node.node_id,)
        ).fetchone()
        changed = self._connection.execute(
            """UPDATE enrolled_nodes SET credential_id = %s, verifier_digest = %s,
            state = %s, revision = %s, source_event_id = %s WHERE node_id = %s AND revision = %s""",
            (
                node.credential_id,
                node.verifier_digest,
                node.state,
                node.revision,
                node.source_event_id,
                node.node_id,
                expected_revision,
            ),
        ).rowcount
        if changed != 1:
            raise EnrolledNodeError("Enrolled node revision changed.")
        if current["credential_id"] != node.credential_id:
            self._register(
                node.credential_id,
                node.verifier_digest,
                node.node_id,
                "new_work",
                node.source_event_id,
            )

    def get_attempt(
        self, authority_id: str, *, scope: TransactionScope
    ) -> PriorAttemptAuthority | None:
        self._active(scope)
        row = self._connection.execute(
            "SELECT * FROM prior_attempt_authorities WHERE authority_id = %s", (authority_id,)
        ).fetchone()
        created, latest = self._history(
            ATTEMPT_AUTHORITY_RETAINED, ATTEMPT_AUTHORITY_CHANGED, "authority_id", authority_id
        )
        if row is None and created is None and latest is None:
            return None
        if row is None or created is None or latest is None:
            raise EnrolledNodeError("Prior attempt projection needs repair.")
        binding = PriorAttemptBinding(
            self._scope(row),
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
        self._current_fact(authority.payload(), authority.source_event_id, latest)
        immutable = (
            *binding.payload(),
            "authority_id",
            "node_relation_id",
            "credential_id",
            "verifier_digest",
            "purpose",
        )
        if (
            created.id != authority.retained_event_id
            or created.source != IDENTITY_EVENT_SOURCE
            or created.payload.get("intake_state") != "active"
            or created.payload.get("custody_state") != "unresolved"
            or created.payload.get("revision") != 1
            or any(created.payload.get(key) != authority.payload()[key] for key in immutable)
            or (authority.revision == 1) != (created.id == latest.id)
        ):
            raise EnrolledNodeError("Prior attempt authority contradicts retained history.")
        # Enrollment revocation does not erase already-dispatched attempt custody.
        node = self.get_node(binding.node_id, scope=scope)
        if node is None or node.authority_scope != binding.authority_scope:
            raise EnrolledNodeError("Prior attempt has inconsistent origin identity.")
        self._graph(
            authority.authority_id,
            ATTEMPT_AUTHORITY_BRANE_TYPE,
            authority.node_relation_id,
            ATTEMPT_NODE_RELATION,
            (
                RelationParticipant("node", RelationTargetType.BRANE, binding.node_id, 1),
                RelationParticipant(
                    "authority", RelationTargetType.BRANE, authority.authority_id, 2
                ),
            ),
            created.sequence,
        )
        self._credential_fact(
            authority.credential_id,
            authority.verifier_digest,
            binding.node_id,
            "prior_attempt_evidence",
        )
        return authority

    def list_attempts_for_operation(self, operation_id, *, scope):
        self._active(scope)
        rows = self._connection.execute(
            "SELECT authority_id FROM prior_attempt_authorities WHERE operation_id = %s "
            "UNION SELECT payload_json::jsonb->>'authority_id' AS authority_id FROM events "
            "WHERE event_type IN (%s, %s) AND payload_json::jsonb->>'operation_id' COLLATE \"C\" = %s",
            (operation_id, ATTEMPT_AUTHORITY_RETAINED, ATTEMPT_AUTHORITY_CHANGED, operation_id),
        ).fetchall()
        values = tuple(self.get_attempt(row["authority_id"], scope=scope) for row in rows)
        if any(value is None or value.binding.operation_id != operation_id for value in values):
            raise EnrolledNodeError("Prior operation custody is unavailable.")
        return values

    def create_attempt(self, authority: PriorAttemptAuthority, *, scope: TransactionScope) -> None:
        self._active(scope)
        self._insert(
            "prior_attempt_authorities",
            {key: value for key, value in authority.payload().items() if key != "purpose"}
            | {
                "retained_event_id": authority.retained_event_id,
                "source_event_id": authority.source_event_id,
            },
        )
        self._register(
            authority.credential_id,
            authority.verifier_digest,
            authority.binding.node_id,
            "prior_attempt_evidence",
            authority.source_event_id,
        )

    def update_attempt(
        self, authority: PriorAttemptAuthority, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        changed = self._connection.execute(
            """UPDATE prior_attempt_authorities SET intake_state = %s, custody_state = %s,
            revision = %s, source_event_id = %s WHERE authority_id = %s AND revision = %s""",
            (
                authority.intake_state,
                authority.custody_state,
                authority.revision,
                authority.source_event_id,
                authority.authority_id,
                expected_revision,
            ),
        ).rowcount
        if changed != 1:
            raise EnrolledNodeError("Prior attempt authority revision changed.")

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _history(self, created_type, changed_type, identity_name, identity):
        # identity_name is a closed implementation constant, never caller SQL.
        rows = self._connection.execute(
            f"""SELECT * FROM events WHERE event_type = %s
            AND (payload_json::jsonb ->> '{identity_name}') = %s COLLATE "C"
            ORDER BY sequence LIMIT 2""",
            (created_type, identity),
        ).fetchall()
        if len(rows) > 1:
            raise EnrolledNodeError("Executor authority has conflicting canonical origins.")
        latest = self._connection.execute(
            f"""SELECT * FROM events WHERE event_type IN (%s, %s)
            AND (payload_json::jsonb ->> '{identity_name}') = %s COLLATE "C"
            ORDER BY sequence DESC LIMIT 1""",
            (created_type, changed_type, identity),
        ).fetchone()
        return (
            None if not rows else _event(rows[0]),
            None if latest is None else _event(latest),
        )

    def _graph(self, brane_id, brane_type, relation_id, relation_type, participants, before):
        events = PostgreSQLEventStore(self._connection, self._transactions)
        brane = PostgreSQLBraneStore(self._connection, self._transactions).get_brane(brane_id)
        brane_event = None if brane is None else events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=brane_type)
        relation = PostgreSQLRelationStore(self._connection, self._transactions).get_relation(
            relation_id
        )
        relation_event = None if relation is None else events.get_event(relation.source_event_id)
        require_relation_fact(
            relation, relation_event, relation_type=relation_type, participants=participants
        )
        if not brane_event.sequence < relation_event.sequence < before:
            raise EnrolledNodeError("Executor authority graph has invalid causality.")

    def _credential_fact(self, credential_id, digest, node_id, purpose):
        row = self._connection.execute(
            "SELECT * FROM enrolled_node_credentials WHERE credential_id = %s", (credential_id,)
        ).fetchone()
        event = (
            None
            if row is None
            else PostgreSQLEventStore(self._connection, self._transactions).get_event(
                row["source_event_id"]
            )
        )
        expected = {
            "credential_id": credential_id,
            "verifier_digest": digest,
            "node_id": node_id,
            "purpose": purpose,
        }
        allowed_types = (
            {NODE_ENROLLED, NODE_CHANGED} if purpose == "new_work" else {ATTEMPT_AUTHORITY_RETAINED}
        )
        if (
            row is None
            or event is None
            or event.event_type not in allowed_types
            or event.source != IDENTITY_EVENT_SOURCE
            or any(
                row[key] != value or event.payload.get(key) != value
                for key, value in expected.items()
            )
        ):
            raise EnrolledNodeError("Executor credential registration contradicts its event.")

    @staticmethod
    def _current_fact(payload, source_event_id, latest):
        if (
            latest.source != IDENTITY_EVENT_SOURCE
            or latest.id != source_event_id
            or latest.payload != payload
        ):
            raise EnrolledNodeError("Executor authority contradicts current canonical history.")

    @staticmethod
    def _scope(row):
        return NodeAuthorityScope(
            row["store_id"],
            row["history_id"],
            row["context_id"],
            PrincipalScope(row["principal_id"], row["private_space_id"]),
        )

    def _register(self, credential_id, digest, node_id, purpose, source_event_id):
        try:
            self._connection.execute(
                "INSERT INTO enrolled_node_credentials VALUES (%s, %s, %s, %s, %s)",
                (credential_id, digest, node_id, purpose, source_event_id),
            )
        except IntegrityError as exc:
            raise EnrolledNodeError(
                "Executor credentials must be independently generated."
            ) from exc

    def _insert(self, table, values):
        columns = ", ".join(values)
        placeholders = ", ".join("%s" for _ in values)
        self._connection.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values())
        )
