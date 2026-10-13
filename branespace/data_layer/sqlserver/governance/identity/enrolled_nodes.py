"""Canonical-fact-checked node projections on the caller's SQLServer connection."""

from pyodbc import Connection, IntegrityError

from branespace.data_layer.sqlserver.database.event_queries import (
    identity_facts,
    identity_key,
    identity_match,
)
from branespace.data_layer.sqlserver.database.statements import execute, rows
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.governance.identity.managed_identity import (
    SQLServerManagedIdentityStore,
)
from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryReader
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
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


class SQLServerEnrolledNodeStore:
    def __init__(self, connection: Connection, *, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def require_membership(
        self, authority_scope: NodeAuthorityScope, *, scope: TransactionScope
    ) -> None:
        self._active(scope)
        record = native_row(
            self._connection,
            (
                "SELECT issuer,subject FROM managed_identity_bindings WHERE "
                "context_id=%(context_id)s AND principal_id=%(principal_id)s ORDER BY "
                "binding_key OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
            ),
            {
                "context_id": authority_scope.context_id,
                "principal_id": authority_scope.principal_scope.principal_id,
            },
        )
        if record is None:
            raise EnrolledNodeDenied("No current membership admits this node.")
        membership = SQLServerManagedIdentityStore(
            self._connection, transactions=self._transactions
        ).get_binding(
            ExternalIdentityKey(authority_scope.context_id, record["issuer"], record["subject"])
        )
        if (
            membership is None
            or membership.state != "active"
            or membership.principal_scope != authority_scope.principal_scope
        ):
            raise EnrolledNodeDenied("No current membership admits this node.")
        history = SQLServerHistoryReader(self._connection, self._transactions).current(scope=scope)
        if (authority_scope.store_id, authority_scope.history_id) != (
            history.identity.store_id,
            history.history_id,
        ):
            raise EnrolledNodeDenied("Node authority belongs to another history.")
        try:
            require_membership_history(
                membership,
                SQLServerEventStore(self._connection, self._transactions).get_event(
                    membership.source_event_id
                ),
                history,
            )
        except ManagedIdentityDenied:
            raise EnrolledNodeDenied("Current-history membership is unavailable.") from None

    def get_node(self, node_id: str, *, scope: TransactionScope) -> NodeEnrollment | None:
        self._active(scope)
        _node_uuid(node_id)
        row = native_row(
            self._connection,
            "SELECT * FROM enrolled_nodes WHERE node_id=%(node_id)s",
            {"node_id": node_id},
        )
        created, latest = self._history(NODE_ENROLLED, NODE_CHANGED, "node_id", node_id)
        if row is None and created is None and (latest is None):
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
            or (created.payload.get("revision") != 1)
            or any(created.payload.get(key) != node.payload()[key] for key in immutable)
            or ((node.revision == 1) != (created.id == latest.id))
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
        candidates = rows(
            self._connection,
            (
                f"SELECT node_id FROM enrolled_nodes WHERE credential_id=%(credential_id)s "
                f"UNION SELECT node_id FROM enrolled_node_credentials WHERE "
                f"credential_id=%(credential_id)s AND purpose='new_work' UNION SELECT TOP (2) "
                f"{identity_key('node_id')}"
                f" FROM events WHERE event_type IN (%(enrolled)s,%(changed)s) AND "
                f"{identity_match('credential_id')}"
                f" "
            ),
            {"credential_id": credential_id, "enrolled": NODE_ENROLLED, "changed": NODE_CHANGED},
        )
        if not candidates:
            return None
        if len(candidates) != 1:
            raise EnrolledNodeError("Credential history has conflicting node identities.")
        node = self.get_node(candidates[0]["node_id"], scope=scope)
        registration = native_row(
            self._connection,
            "SELECT verifier_digest FROM enrolled_node_credentials WHERE credential_id=%(credential_id)s",
            {"credential_id": credential_id},
        )
        if node is None or registration is None:
            raise EnrolledNodeError("Credential history needs canonical projection repair.")
        self._credential_fact(
            credential_id, registration["verifier_digest"], node.node_id, "new_work"
        )
        return node

    def create_node(self, node: NodeEnrollment, *, scope: TransactionScope) -> None:
        self._active(scope)
        with self._transactions.savepoint():
            self._insert(
                "enrolled_nodes",
                {key: value for key, value in node.payload().items() if key != "purpose"}
                | {
                    "enrollment_event_id": node.enrollment_event_id,
                    "source_event_id": node.source_event_id,
                },
            )
            self._register(
                node.credential_id,
                node.verifier_digest,
                node.node_id,
                "new_work",
                node.source_event_id,
            )

    def update_node(
        self, node: NodeEnrollment, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        with self._transactions.savepoint():
            current = native_row(
                self._connection,
                "SELECT credential_id FROM enrolled_nodes WHERE node_id=%(node_id)s",
                {"node_id": node.node_id},
            )
            changed = execute(
                self._connection,
                (
                    "UPDATE enrolled_nodes SET credential_id=%(credential_id)s,verifier_digest="
                    "%(verifier_digest)s,state=%(state)s,revision=%(revision)s,source_event_id="
                    "%(source_event_id)s WHERE node_id=%(node_id)s AND "
                    "revision=%(expected_revision)s"
                ),
                {
                    "credential_id": node.credential_id,
                    "verifier_digest": node.verifier_digest,
                    "state": node.state,
                    "revision": node.revision,
                    "source_event_id": node.source_event_id,
                    "node_id": node.node_id,
                    "expected_revision": expected_revision,
                },
            )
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
        _node_uuid(authority_id)
        row = native_row(
            self._connection,
            "SELECT * FROM prior_attempt_authorities WHERE authority_id=%(authority_id)s",
            {"authority_id": authority_id},
        )
        created, latest = self._history(
            ATTEMPT_AUTHORITY_RETAINED, ATTEMPT_AUTHORITY_CHANGED, "authority_id", authority_id
        )
        if row is None and created is None and (latest is None):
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
            or (created.payload.get("custody_state") != "unresolved")
            or (created.payload.get("revision") != 1)
            or any(created.payload.get(key) != authority.payload()[key] for key in immutable)
            or ((authority.revision == 1) != (created.id == latest.id))
        ):
            raise EnrolledNodeError("Prior attempt authority contradicts retained history.")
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

    def list_attempts_for_operation(
        self, operation_id: str, *, scope: TransactionScope
    ) -> tuple[PriorAttemptAuthority, ...]:
        self._active(scope)
        _node_uuid(operation_id)
        candidates = rows(
            self._connection,
            (
                f"SELECT authority_id FROM prior_attempt_authorities WHERE "
                f"operation_id=%(operation_id)s UNION SELECT "
                f"{identity_key('authority_id')}"
                f" FROM events WHERE event_type IN (%(retained)s,%(changed)s) AND "
                f"{identity_match('operation_id')}"
            ),
            {
                "operation_id": operation_id,
                "retained": ATTEMPT_AUTHORITY_RETAINED,
                "changed": ATTEMPT_AUTHORITY_CHANGED,
            },
        )
        values = tuple(self.get_attempt(item["authority_id"], scope=scope) for item in candidates)
        if any(value is None or value.binding.operation_id != operation_id for value in values):
            raise EnrolledNodeError("Prior operation custody is unavailable.")
        return values

    def create_attempt(self, authority: PriorAttemptAuthority, *, scope: TransactionScope) -> None:
        self._active(scope)
        with self._transactions.savepoint():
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
        changed = execute(
            self._connection,
            (
                "UPDATE prior_attempt_authorities SET intake_state=%(intake_state)s,custody_sta"
                "te=%(custody_state)s,revision=%(revision)s,source_event_id=%(source_event_id)s"
                " WHERE authority_id=%(authority_id)s AND revision=%(expected_revision)s"
            ),
            {
                "intake_state": authority.intake_state,
                "custody_state": authority.custody_state,
                "revision": authority.revision,
                "source_event_id": authority.source_event_id,
                "authority_id": authority.authority_id,
                "expected_revision": expected_revision,
            },
        )
        if changed != 1:
            raise EnrolledNodeError("Prior attempt authority revision changed.")

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _history(self, created_type, changed_type, identity_name, identity):
        created = identity_facts(
            self._connection, (created_type,), identity_name, identity, first=True
        )
        if len(created) > 1:
            raise EnrolledNodeError("Executor authority has conflicting canonical origins.")
        latest = identity_facts(
            self._connection,
            (created_type, changed_type),
            identity_name,
            identity,
            first=False,
            limit=1,
        )
        return (created[0] if created else None, latest[0] if latest else None)

    def _graph(self, brane_id, brane_type, relation_id, relation_type, participants, before):
        events = SQLServerEventStore(self._connection, self._transactions)
        brane = SQLServerBraneStore(self._connection, self._transactions).get_brane(brane_id)
        brane_event = None if brane is None else events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=brane_type)
        relation = SQLServerRelationStore(self._connection, self._transactions).get_relation(
            relation_id
        )
        relation_event = None if relation is None else events.get_event(relation.source_event_id)
        require_relation_fact(
            relation, relation_event, relation_type=relation_type, participants=participants
        )
        if not brane_event.sequence < relation_event.sequence < before:
            raise EnrolledNodeError("Executor authority graph has invalid causality.")

    def _credential_fact(self, credential_id, digest, node_id, purpose):
        row = native_row(
            self._connection,
            "SELECT * FROM enrolled_node_credentials WHERE credential_id=%(credential_id)s",
            {"credential_id": credential_id},
        )
        event = (
            None
            if row is None
            else SQLServerEventStore(self._connection, self._transactions).get_event(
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
            or (event.source != IDENTITY_EVENT_SOURCE)
            or any(
                (
                    row[key] != value or event.payload.get(key) != value
                    for key, value in expected.items()
                )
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
            execute(
                self._connection,
                (
                    "INSERT INTO enrolled_node_credentials (credential_id,verifier_digest,node_"
                    "id,purpose,source_event_id) VALUES (%(credential_id)s,%(verifier_digest)s,"
                    "%(node_id)s,%(purpose)s,%(source_event_id)s)"
                ),
                {
                    "credential_id": credential_id,
                    "verifier_digest": digest,
                    "node_id": node_id,
                    "purpose": purpose,
                    "source_event_id": source_event_id,
                },
            )
        except IntegrityError as exc:
            raise EnrolledNodeError(
                "Executor credentials must be independently generated."
            ) from exc

    def _insert(self, table, values):
        execute(
            self._connection,
            "INSERT INTO "
            + table
            + " ("
            + ", ".join(values)
            + ") VALUES ("
            + ", ".join(f"%({key})s" for key in values)
            + ")",
            values,
        )
