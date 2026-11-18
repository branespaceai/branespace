"""Graph rows for one fixed publication; canonical events retain their order."""

from contextlib import closing
from importlib import import_module
from uuid import uuid4

from branespace.data_layer.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.kernel.domain.governance.identity import RESOURCE_OWNERSHIP_RELATION_TYPE
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    BraneValidationError,
    RelationParticipant,
    relation_participants_payload,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from . import graph
from .graph import _insert


class ContextGraph:
    """Projection builder shared by two closed Context persistence commands."""

    def __init__(self, phase, *, principal, actor_id, dialect):
        self.phase, self.principal, self.actor_id, self.dialect = phase, principal, actor_id, dialect
        self.relations, self.ownerships = [], []

    def _require_targets(self, targets):
        # The old registry checked each participant individually. Preserve
        # existence for supplied validators too, once per distinct parent set.
        connection = self.phase.session._connection
        bind = (lambda name: ":" + name) if self.dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
        for offset in range(0, len(targets), 100):
            selected = targets[offset:offset + 100]
            parameters = {f"id{i}": value for i, value in enumerate(selected)}
            table = "[__core__].[branes]" if self.dialect == "sqlserver" else "branes"
            sql = "SELECT id FROM " + table + " WHERE id IN (" + ",".join(map(bind, parameters)) + ")"
            if self.dialect in ("sqlite", "postgresql"):
                with closing(connection.execute(sql, parameters)) as cursor:
                    rows = cursor.fetchall()
            else:
                native = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
                rows = native.rows(connection, sql, parameters)
            if {row["id"] for row in rows} != set(selected):
                raise BraneValidationError("Context publication parent is unavailable.")

    def append(self, kind, source, payload):
        return self.phase.session.events.append_in_current_transaction(
            scope=self.phase.scope, event_type=kind, source=source,
            actor_id=self.actor_id, payload=payload,
        )

    def owned_brane(self, kind):
        identity = str(uuid4())
        event = self.append(BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE,
                            {"brane_id": identity, "brane_type": kind})
        _insert(self.phase, self.dialect, "branes", ("id", "brane_type", "source_event_id"),
                ((identity, kind, event.id),))
        principal = self.principal
        relation_id, ownership_event = self.link(RESOURCE_OWNERSHIP_RELATION_TYPE,
            ("resource", "brane", identity), ("owner", "brane", principal.principal_id),
            ("space", "brane", principal.private_space_id))
        self.ownerships.append((identity, principal.principal_id, principal.private_space_id,
                               relation_id, ownership_event.id))
        return identity

    def link(self, kind, *members):
        identity = str(uuid4())
        participants = tuple(RelationParticipant(role, target_type, target_id, index)
            for index, (role, target_type, target_id) in enumerate(members, 1))
        event = self.append(RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE, {
            "relation_id": identity, "relation_type": kind, "weight": 1.0, "schema_version": 1,
            "participants": relation_participants_payload(participants),
        })
        self.relations.append((identity, kind, event.id, participants))
        return identity, event

    def flush(self):
        for table, columns, values in (
            ("relations", ("id", "relation_type", "source_event_id", "weight", "schema_version"),
             tuple((key, kind, event_id, 1.0, 1) for key, kind, event_id, _ in self.relations)),
            ("relation_participants", ("relation_id", "position", "role", "target_type", "target_id"),
             tuple((key, p.position, p.role, p.target_type.value, p.target_id)
                   for key, _, _, members in self.relations for p in members)),
            ("resource_ownerships", ("resource_id", "principal_id", "private_space_id",
                                    "ownership_relation_id", "source_event_id"), tuple(self.ownerships)),
        ):
            for offset in range(0, len(values), 100):
                _insert(self.phase, self.dialect, table, columns, values[offset:offset + 100])
        if self.dialect == "sqlite":
            for offset in range(0, len(self.relations), 100):
                selected = self.relations[offset:offset + 100]
                with closing(self.phase.session._connection.execute(
                    "INSERT INTO relation_adjacency (anchor_target_type,anchor_target_id,relation_type,"
                    "source_event_sequence,relation_id,peer_role,peer_target_type,peer_target_id,"
                    "relation_created_at,source_event_id) "
                    "SELECT a.target_type,a.target_id,r.relation_type,e.sequence,r.id,b.role,"
                    "b.target_type,b.target_id,r.created_at,e.id FROM relations r "
                    "JOIN events e ON e.id=r.source_event_id "
                    "JOIN relation_participants a ON a.relation_id=r.id "
                    "JOIN relation_participants b ON b.relation_id=r.id AND b.position<>a.position "
                    "WHERE r.id IN (" + ",".join("?" for _ in selected) + ")",
                    tuple(row[0] for row in selected),
                )) as cursor:
                    if cursor.rowcount != sum(len(row[3]) * (len(row[3]) - 1) for row in selected):
                        raise TransactionScopeError("Context publication adjacency is incomplete.")


class PublicationGraph(ContextGraph):
    def __init__(self, phase, command, dialect):
        super().__init__(phase, principal=command.request.principal,
                         actor_id=command.request.actor_id, dialect=dialect)
        # Principal/space/operation were proved by the original acquisition;
        # this unchanged writer cannot lose those parents. Check only further
        # relation targets, including callers with custom source validators.
        targets, created = set(), set()
        existing = dict(command.existing_summaries)

        def target(unit):
            if unit.role != "summary":
                targets.update(source.source_id for source in unit.sources)
            elif unit.handle not in created:
                parent = existing.get(unit.handle)
                if parent is None:
                    raise BraneValidationError("Context summary parent is unavailable.")
                targets.add(parent)

        for derived in command.summaries:
            targets.update(source.source_id for source in derived.unit.sources)
            for item in derived.inputs:
                target(item)
            created.add(derived.unit.handle)
        for unit in command.units:
            target(unit)
        self._require_targets(tuple(sorted(targets)))


def preserved_context_domains(session, dialect, implementations, *, content=False):
    """Substituted command programs execute normally but cannot preserve facts."""
    if not all(command_implementations_current(bindings) for bindings in (
        implementations, _GRAPH_IMPLEMENTATIONS, graph._GRAPH_IMPLEMENTATIONS,
    )):
        return ()
    event_module = import_module(f"branespace.data_layer.{dialect}" +
                                (".substrate.events.store" if dialect == "sqlite" else ".substrate.events"))
    prefix = {"sqlite": "SQLite", "postgresql": "PostgreSQL", "mysql": "MySQL",
              "oracle": "Oracle", "sqlserver": "SQLServer"}[dialect]
    if (type(session.events) is not getattr(event_module, prefix + "EventStore")
            or not command_implementations_current(event_module._EVENT_COMMAND_IMPLEMENTATIONS,
                                                   participants=(session.events,))):
        return ()
    if content:
        module = import_module(f"branespace.data_layer.{dialect}" +
                               (".substrate.content.store" if dialect == "sqlite" else ".substrate.content"))
        if (type(session.structured_content) is not getattr(module, prefix + "StructuredContentStore")
                or not command_implementations_current(module._PROMPT_CONTENT_IMPLEMENTATIONS,
                                                       participants=(session.structured_content,))):
            return ()
    return ("catalog", "authorization")


_GRAPH_IMPLEMENTATIONS = capture_command_implementations(globals())
