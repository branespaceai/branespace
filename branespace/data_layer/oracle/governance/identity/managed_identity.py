"""Exact external bindings and event-validated current membership projections."""

import hashlib
import json

from oracledb import Connection

from branespace.data_layer.oracle.database.statements import execute, rows
from branespace.data_layer.oracle.governance.identity.ownership import (
    OracleResourceOwnershipStore,
)
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.governance.identity import (
    IDENTITY_EVENT_SOURCE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_PROVISIONED,
    MEMBERSHIP_ACTIVATED,
    MEMBERSHIP_REVOKED,
    ExternalIdentityKey,
    ManagedIdentityError,
    ManagedMembership,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import require_relation_fact


class OracleManagedIdentityStore:
    def __init__(self, connection: Connection, *, transactions: OracleUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def get_binding(self, key: ExternalIdentityKey) -> ManagedMembership | None:
        with self._transactions.coherent_read():
            records = rows(
                self._connection,
                "SELECT m.*, b.source_event_id AS binding_source_event_id, "
                "b.context_id AS bound_context, b.issuer AS bound_issuer, b.subject AS bound_subject "
                "FROM managed_identity_bindings b JOIN managed_memberships m "
                "ON m.context_id=b.context_id AND m.principal_id=b.principal_id "
                "WHERE b.binding_key=:binding_key FETCH FIRST 2 ROWS ONLY",
                {"binding_key": _binding_key(key)},
            )
            if any(
                (record["bound_context"], record["bound_issuer"], record["bound_subject"])
                != (key.context_id, key.issuer, key.subject)
                for record in records
            ):
                raise ManagedIdentityError("Managed identity index is inconsistent.")
            bindings = rows(
                self._connection,
                "SELECT * FROM events WHERE event_type=:kind AND JSON_EXISTS(payload_json, "
                '\'$?(@.context_id.type() == "string" && @.issuer.type() == "string" && '
                '@.subject.type() == "string" && @.context_id == $context && @.issuer == $issuer && '
                '@.subject == $subject)\' PASSING :context_id AS "context", :issuer AS "issuer", '
                ':subject AS "subject") ORDER BY sequence FETCH FIRST 2 ROWS ONLY',
                {
                    "kind": MANAGED_PROVISIONED,
                    "context_id": key.context_id,
                    "issuer": key.issuer,
                    "subject": key.subject,
                },
            )
            if not records and not bindings:
                return None
            if len(records) != 1 or len(bindings) != 1:
                raise ManagedIdentityError("Managed identity binding needs repair.")
            record, binding = records[0], _event(bindings[0])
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
            latest_records = rows(
                self._connection,
                "SELECT * FROM events WHERE event_type IN (:provisioned, :activated, :revoked) "
                'AND JSON_EXISTS(payload_json, \'$?(@.context_id.type() == "string" && '
                '@.principal_id.type() == "string" && @.context_id == $context && @.principal_id == $principal)\' '
                'PASSING :context_id AS "context", :principal_id AS "principal") '
                "ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY",
                {
                    "provisioned": MANAGED_PROVISIONED,
                    "activated": MEMBERSHIP_ACTIVATED,
                    "revoked": MEMBERSHIP_REVOKED,
                    "context_id": key.context_id,
                    "principal_id": membership.principal_scope.principal_id,
                },
            )
            latest_row = latest_records[0] if latest_records else None
            latest = None if latest_row is None else _event(latest_row)
            expected_type = (
                MANAGED_PROVISIONED
                if membership.revision == 1
                else MEMBERSHIP_ACTIVATED
                if membership.state == "active"
                else MEMBERSHIP_REVOKED
            )
            expected_payload = (
                membership.provision_payload()
                if membership.revision == 1
                else membership.state_payload()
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
            ownership = OracleResourceOwnershipStore(
                self._connection, transactions=self._transactions
            )
            ownership.require_private_scope(membership.principal_scope)
            relation = OracleRelationStore(self._connection, self._transactions).get_relation(
                membership.ownership_relation_id
            )
            relation_source = (
                None
                if relation is None
                else OracleEventStore(self._connection, self._transactions).get_event(
                    relation.source_event_id
                )
            )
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
            return membership

    def create_membership(self, membership: ManagedMembership, *, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._transactions.savepoint():
            execute(
                self._connection,
                "INSERT INTO managed_memberships "
                "(context_id, principal_id, private_space_id, ownership_relation_id, "
                "binding_event_id, state, revision, source_event_id) "
                "VALUES (:context_id, :principal_id, :private_space_id, :ownership_relation_id, "
                ":binding_event_id, :state, :revision, :source_event_id)",
                {
                    "context_id": membership.key.context_id,
                    "principal_id": membership.principal_scope.principal_id,
                    "private_space_id": membership.principal_scope.private_space_id,
                    "ownership_relation_id": membership.ownership_relation_id,
                    "binding_event_id": membership.binding_event_id,
                    "state": membership.state,
                    "revision": membership.revision,
                    "source_event_id": membership.source_event_id,
                },
            )
            execute(
                self._connection,
                "INSERT INTO managed_identity_bindings "
                "(binding_key, context_id, issuer, subject, principal_id, source_event_id) "
                "VALUES (:binding_key, :context_id, :issuer, :subject, :principal_id, :source_event_id)",
                {
                    "binding_key": _binding_key(membership.key),
                    "context_id": membership.key.context_id,
                    "issuer": membership.key.issuer,
                    "subject": membership.key.subject,
                    "principal_id": membership.principal_scope.principal_id,
                    "source_event_id": membership.binding_event_id,
                },
            )

    def set_membership(
        self, membership: ManagedMembership, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        changed = execute(
            self._connection,
            "UPDATE managed_memberships SET state=:state, revision=:revision, source_event_id=:source_event_id "
            "WHERE context_id=:context_id AND principal_id=:principal_id AND revision=:expected_revision",
            {
                "state": membership.state,
                "revision": membership.revision,
                "source_event_id": membership.source_event_id,
                "context_id": membership.key.context_id,
                "principal_id": membership.principal_scope.principal_id,
                "expected_revision": expected_revision,
            },
        )
        if changed != 1:
            raise ManagedIdentityError("Managed membership revision changed.")


def _binding_key(key):
    if type(key) is not ExternalIdentityKey:
        raise ManagedIdentityError("External identity key is invalid.")
    framed = json.dumps(
        [key.context_id, key.issuer, key.subject], ensure_ascii=True, separators=(",", ":")
    )
    return hashlib.sha256(framed.encode("ascii")).digest()
