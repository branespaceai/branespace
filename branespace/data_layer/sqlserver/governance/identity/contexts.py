"""Canonical origin-local managed contexts on one SQLServer session."""

import json
from dataclasses import replace

from pyodbc import Connection

from branespace.data_layer.sqlserver.database.event_queries import (
    identity_facts,
    identity_key,
    identity_match,
)
from branespace.data_layer.sqlserver.database.statements import execute, iter_rows, row, rows
from branespace.data_layer.sqlserver.governance.identity.local_identity import (
    SQLServerLocalIdentityStore,
)
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE, PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_CONTEXT_BRANE_TYPE,
    MANAGED_CONTEXT_EVENTS,
    MANAGED_CONTEXT_JOINED,
    MANAGED_CONTEXT_LEFT,
    MANAGED_CONTEXT_OWNER_RELATION,
    MANAGED_CONTEXT_REJOINED,
    LocalManagedContext,
    ManagedContextConfiguration,
    ManagedContextError,
    _node_uuid,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class SQLServerManagedContextStore:
    def __init__(self, connection: Connection, *, transactions: SQLServerUnitOfWork) -> None:
        self._connection, self._transactions = (connection, transactions)

    def get(self, context_id: str, *, local_principal_id: str) -> LocalManagedContext | None:
        self._local_owner(local_principal_id)
        _node_uuid(context_id)
        record = row(
            self._connection,
            "SELECT * FROM local_managed_contexts WHERE context_id=%(context_id)s",
            {"context_id": context_id},
        )
        first = identity_facts(
            self._connection, (MANAGED_CONTEXT_JOINED,), "context_id", context_id, first=True
        )
        recent = identity_facts(
            self._connection, MANAGED_CONTEXT_EVENTS, "context_id", context_id, first=False
        )
        brane = SQLServerBraneStore(self._connection, self._transactions).get_brane(context_id)
        if record is None and (not first) and (not recent) and (brane is None):
            return None
        if record is None or len(first) != 1 or (not recent) or (brane is None):
            raise ManagedContextError("Managed context projection needs repair.")
        context = self._record(record)
        if context.local_principal_id != local_principal_id:
            raise ManagedContextError("Managed context does not belong to this local principal.")
        if context.configuration.digest != record["configuration_digest"]:
            raise ManagedContextError("Managed context configuration digest differs.")
        self._history(context, first[0], recent)
        self._graph(context, brane, first[0].sequence)
        return context

    def list(self, local_principal_id: str) -> tuple[LocalManagedContext, ...]:
        self._local_owner(local_principal_id)
        kinds = {f"kind{i}": kind for i, kind in enumerate(MANAGED_CONTEXT_EVENTS)}
        candidates = rows(
            self._connection,
            (
                f"SELECT context_id FROM local_managed_contexts UNION SELECT "
                f"{identity_key('context_id')}"
                f" FROM events WHERE event_type IN ("
                f"{','.join('%(' + key + ')s' for key in kinds)}"
                f") UNION SELECT id FROM branes WHERE brane_type=%(brane_type)s ORDER BY 1"
            ),
            kinds | {"brane_type": MANAGED_CONTEXT_BRANE_TYPE},
        )
        return tuple(
            self.get(item["context_id"], local_principal_id=local_principal_id)
            for item in candidates
        )

    def find_exact(
        self,
        local_principal_id: str,
        configuration: ManagedContextConfiguration,
        remote_scope: PrincipalScope,
    ) -> LocalManagedContext | None:
        if not isinstance(configuration, ManagedContextConfiguration) or not isinstance(
            remote_scope, PrincipalScope
        ):
            raise ManagedContextError("Managed context selection is invalid.")
        self._local_owner(local_principal_id)
        parameters = {
            "owner": local_principal_id,
            "principal": remote_scope.principal_id,
            "space": remote_scope.private_space_id,
            "digest": configuration.digest,
        }
        candidates = {
            item["context_id"]
            for item in rows(
                self._connection,
                (
                    "SELECT context_id FROM local_managed_contexts WHERE "
                    "local_principal_id=%(owner)s AND remote_principal_id=%(principal)s AND "
                    "remote_private_space_id=%(space)s AND configuration_digest=%(digest)s"
                ),
                parameters,
            )
        }
        from contextlib import closing

        with closing(
            iter_rows(
                self._connection,
                (
                    f"SELECT * FROM events WHERE event_type=%(kind)s AND "
                    f"{identity_match('local_principal_id', 'owner')}"
                    f" AND "
                    f"{identity_match('remote_principal_id', 'principal')}"
                    f" AND "
                    f"{identity_match('remote_private_space_id', 'space')}"
                ),
                {
                    "owner": local_principal_id,
                    "principal": remote_scope.principal_id,
                    "space": remote_scope.private_space_id,
                    "kind": MANAGED_CONTEXT_JOINED,
                },
            )
        ) as facts:
            for record in facts:
                event = _event(record)
                if (
                    ManagedContextConfiguration.from_payload(event.payload.get("configuration"))
                    == configuration
                ):
                    candidates.add(event.payload.get("context_id"))
        matches = tuple(self.get(key, local_principal_id=local_principal_id) for key in candidates)
        if len(matches) > 1 or any(
            context is None
            or context.configuration != configuration
            or context.remote_scope != remote_scope
            for context in matches
        ):
            raise ManagedContextError("Managed context has conflicting local identities.")
        return matches[0] if matches else None

    def create(self, context: LocalManagedContext, *, scope: TransactionScope) -> None:
        self._active(scope)
        self._local_owner(context.local_principal_id)
        values = self._values(context)
        execute(
            self._connection,
            "INSERT INTO local_managed_contexts ("
            + ", ".join(values)
            + ") VALUES ("
            + ", ".join(f"%({key})s" for key in values)
            + ")",
            values,
        )
        if self.get(context.context_id, local_principal_id=context.local_principal_id) != context:
            raise ManagedContextError("Managed context write differs from canonical facts.")

    def update(
        self, context: LocalManagedContext, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._active(scope)
        self._local_owner(context.local_principal_id)
        record = row(
            self._connection,
            "SELECT * FROM local_managed_contexts WHERE context_id=%(context_id)s",
            {"context_id": context.context_id},
        )
        if record is None or type(expected_revision) is not int:
            raise ManagedContextError("Managed context revision changed.")
        previous = self._record(record)
        if (
            previous.revision != expected_revision
            or context.revision != expected_revision + 1
            or previous.state == context.state
            or (
                replace(
                    previous,
                    state=context.state,
                    revision=context.revision,
                    source_event_id=context.source_event_id,
                )
                != context
            )
        ):
            raise ManagedContextError("Managed context transition changes immutable facts.")
        changed = execute(
            self._connection,
            (
                "UPDATE local_managed_contexts SET state=%(state)s,revision=%(revision)s,source"
                "_event_id=%(source_event_id)s WHERE context_id=%(context_id)s AND "
                "revision=%(expected_revision)s"
            ),
            {
                "state": context.state,
                "revision": context.revision,
                "source_event_id": context.source_event_id,
                "context_id": context.context_id,
                "expected_revision": expected_revision,
            },
        )
        if changed != 1:
            raise ManagedContextError("Managed context revision changed.")
        self.get(context.context_id, local_principal_id=context.local_principal_id)

    def _active(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _local_owner(self, local_principal_id):
        try:
            self._transactions.require_readable(self._connection)
        except TransactionScopeError:
            raise ManagedContextError(
                "Managed context reads require this session's caller snapshot."
            ) from None
        identity = SQLServerLocalIdentityStore(
            self._connection, transactions=self._transactions
        ).read()
        if identity is None or identity.principal_id != local_principal_id:
            raise ManagedContextError("Managed context requires this home's canonical principal.")

    @staticmethod
    def _record(record):
        configuration = ManagedContextConfiguration.from_payload(
            json.loads(
                record["configuration_json"], object_pairs_hook=json_object_without_duplicate_keys
            )
        )
        return LocalManagedContext(
            record["context_id"],
            record["ownership_relation_id"],
            record["local_principal_id"],
            configuration,
            PrincipalScope(record["remote_principal_id"], record["remote_private_space_id"]),
            record["state"],
            record["revision"],
            record["joined_event_id"],
            record["source_event_id"],
        )

    @staticmethod
    def _values(context):
        return {
            "context_id": context.context_id,
            "ownership_relation_id": context.ownership_relation_id,
            "local_principal_id": context.local_principal_id,
            "configuration_digest": context.configuration.digest,
            "configuration_json": json.dumps(
                context.configuration.payload(),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
            "remote_principal_id": context.remote_scope.principal_id,
            "remote_private_space_id": context.remote_scope.private_space_id,
            "state": context.state,
            "revision": context.revision,
            "joined_event_id": context.joined_event_id,
            "source_event_id": context.source_event_id,
        }

    @staticmethod
    def _history(context, first, recent):
        if (
            first.id != context.joined_event_id
            or first.event_type != MANAGED_CONTEXT_JOINED
            or first.source != IDENTITY_EVENT_SOURCE
            or (first.payload != context.payload() | {"state": "active", "revision": 1})
        ):
            raise ManagedContextError("Managed context contradicts its initial join.")
        if len(recent) != min(context.revision, 2):
            raise ManagedContextError("Managed context lifecycle history is incomplete.")
        for offset, event in enumerate(recent):
            revision = context.revision - offset
            state = "left" if revision % 2 == 0 else "active"
            event_type = (
                MANAGED_CONTEXT_JOINED
                if revision == 1
                else MANAGED_CONTEXT_LEFT
                if state == "left"
                else MANAGED_CONTEXT_REJOINED
            )
            if (
                event.source != IDENTITY_EVENT_SOURCE
                or event.event_type != event_type
                or event.payload != context.payload() | {"state": state, "revision": revision}
                or (revision == 1 and event.id != first.id)
                or (revision > 1 and event.sequence <= first.sequence)
            ):
                raise ManagedContextError("Managed context lifecycle history is inconsistent.")
        if recent[0].id != context.source_event_id or recent[0].payload != context.payload():
            raise ManagedContextError("Managed context projection is stale or inconsistent.")

    def _graph(self, context, brane, before):
        events = SQLServerEventStore(self._connection, self._transactions)
        brane_event = events.get_event(brane.source_event_id)
        require_brane_fact(brane, brane_event, brane_type=MANAGED_CONTEXT_BRANE_TYPE)
        owners = SQLServerRelationStore(
            self._connection, self._transactions
        ).list_relations_for_target_by_types(
            target_type=RelationTargetType.BRANE,
            target_id=context.context_id,
            relation_types=(MANAGED_CONTEXT_OWNER_RELATION,),
            limit=2,
        )
        if len(owners) != 1 or owners[0].id != context.ownership_relation_id:
            raise ManagedContextError("Managed context ownership is ambiguous.")
        relation = owners[0]
        relation_event = events.get_event(relation.source_event_id)
        require_relation_fact(
            relation,
            relation_event,
            relation_type=MANAGED_CONTEXT_OWNER_RELATION,
            participants=(
                RelationParticipant(
                    "owner", RelationTargetType.BRANE, context.local_principal_id, 1
                ),
                RelationParticipant("context", RelationTargetType.BRANE, context.context_id, 2),
            ),
        )
        if not brane_event.sequence < relation_event.sequence < before:
            raise ManagedContextError("Managed context graph causality is invalid.")
