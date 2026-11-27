"""Graph rows for one fixed publication; canonical events retain their order."""

from contextlib import closing
from importlib import import_module
from uuid import uuid4

from branespace.data_layer.common.agent_custody.graph_sets.rowsets import selector_table
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
    current_message_content,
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

from . import event_sets, graph
from .event_sets import append_context_events
from .graph import _insert, write_links


class ContextGraph:
    """Projection builder shared by two closed Context persistence commands."""

    def __init__(self, phase, *, principal, actor_id, dialect):
        self.phase, self.principal, self.actor_id, self.dialect = (
            phase,
            principal,
            actor_id,
            dialect,
        )
        self.relations, self.ownerships = [], []

    def _require_targets(self, targets):
        # The old registry checked each participant individually. Preserve
        # existence for supplied validators too, once per distinct parent set.
        connection = self.phase.session._connection
        table = "[__core__].[branes]" if self.dialect == "sqlserver" else "branes"
        for offset in range(0, len(targets), 1000):
            selected = targets[offset : offset + 1000]
            source, parameters = selector_table(
                "context_targets",
                tuple((key,) for key in selected),
                ("target_id",),
                dialect=self.dialect,
            )
            sql = (
                f"WITH {source} SELECT b.id FROM rel_set_context_targets t "
                f"JOIN {table} b ON b.id=t.target_id"
            )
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
            scope=self.phase.scope,
            event_type=kind,
            source=source,
            actor_id=self.actor_id,
            payload=payload,
        )

    def write_generation(self, identity, kind, *, operation_id, link_kind, omitted, terminal):
        from branespace.data_layer.common.agent_custody.graph_sets.command import write_graph
        from branespace.data_layer.common.agent_custody.graph_sets.write import (
            RelationProjectionWriter,
        )
        from branespace.kernel.domain.substrate.branes import RelationDraft

        actor = self.actor_id
        facts = [
            dict(
                event_type=BRANE_CREATED_EVENT_TYPE,
                source=BRANE_EVENT_SOURCE,
                actor_id=actor,
                payload={"brane_id": identity, "brane_type": kind},
            )
        ]
        edges = []

        def link(relation_type, targets):
            key = str(uuid4())
            members = tuple(
                RelationParticipant(role, "brane", target, index)
                for index, (role, target) in enumerate(targets, 1)
            )
            draft = RelationDraft(relation_type, members)
            edges.append((key, draft, len(facts)))
            facts.append(
                dict(
                    event_type=RELATION_CREATED_EVENT_TYPE,
                    source=RELATION_EVENT_SOURCE,
                    actor_id=actor,
                    payload={
                        "relation_id": key,
                        "relation_type": relation_type,
                        "weight": 1.0,
                        "schema_version": 1,
                        "participants": relation_participants_payload(members),
                    },
                )
            )
            return key

        principal = self.principal
        owner = link(
            RESOURCE_OWNERSHIP_RELATION_TYPE,
            (
                ("resource", identity),
                ("owner", principal.principal_id),
                ("space", principal.private_space_id),
            ),
        )
        facts.extend(dict(event_type=k, source=s, actor_id=actor, payload=v) for k, s, v in omitted)
        link(link_kind, (("operation", operation_id), ("generation", identity)))
        facts.extend(
            dict(event_type=k, source=s, actor_id=actor, payload=v) for k, s, v in terminal
        )
        writer = RelationProjectionWriter(
            self.phase.session._connection, self.phase.session.transactions, self.dialect
        )
        result = write_graph(
            writer,
            self.phase.session.events,
            tuple(facts),
            allowed=event_sets._ALLOWED,
            confirm_writer=True,
            nodes=((identity, kind, 0),),
            links=tuple(edges),
            owners=((identity, principal.principal_id, principal.private_space_id, owner, 1),),
        )
        return NotImplemented if result is NotImplemented else result[0][-1]

    def owned_brane(self, kind, *, identity=None):
        identity = str(uuid4()) if identity is None else identity
        event = self.append(
            BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE, {"brane_id": identity, "brane_type": kind}
        )
        _insert(
            self.phase,
            self.dialect,
            "branes",
            ("id", "brane_type", "source_event_id"),
            ((identity, kind, event.id),),
        )
        principal = self.principal
        relation_id, ownership_event = self.link(
            RESOURCE_OWNERSHIP_RELATION_TYPE,
            ("resource", "brane", identity),
            ("owner", "brane", principal.principal_id),
            ("space", "brane", principal.private_space_id),
        )
        self.ownerships.append(
            (
                identity,
                principal.principal_id,
                principal.private_space_id,
                relation_id,
                ownership_event.id,
            )
        )
        return identity

    def link(self, kind, *members):
        return self.links(((kind, members),))[0]

    def links(self, links):
        drafts = []
        events = []
        for kind, members in links:
            identity = str(uuid4())
            participants = tuple(
                RelationParticipant(role, target_type, target_id, index)
                for index, (role, target_type, target_id) in enumerate(members, 1)
            )
            drafts.append((identity, kind, participants))
            events.append(
                (
                    RELATION_CREATED_EVENT_TYPE,
                    RELATION_EVENT_SOURCE,
                    {
                        "relation_id": identity,
                        "relation_type": kind,
                        "weight": 1.0,
                        "schema_version": 1,
                        "participants": relation_participants_payload(participants),
                    },
                )
            )
        receipts = append_context_events(self.phase, self.dialect, self.actor_id, events)
        result = []
        for (identity, kind, participants), event in zip(drafts, receipts, strict=True):
            self.relations.append((identity, kind, event.id, participants))
            result.append((identity, event))
        return result

    def flush(self):
        write_links(self.phase, self.dialect, self.relations)
        columns = (
            "resource_id",
            "principal_id",
            "private_space_id",
            "ownership_relation_id",
            "source_event_id",
        )
        for offset in range(0, len(self.ownerships), 100):
            _insert(
                self.phase,
                self.dialect,
                "resource_ownerships",
                columns,
                self.ownerships[offset : offset + 100],
            )


class PublicationGraph(ContextGraph):
    def __init__(self, phase, command, dialect):
        super().__init__(
            phase,
            principal=command.request.principal,
            actor_id=command.request.actor_id,
            dialect=dialect,
        )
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
        # Source material was read and verified under this same excluded writer.
        # Earlier summaries and any sources supplied by a custom validator still
        # go through the ordinary primary-key check.
        targets.difference_update(getattr(phase, "_publication_source_ids", ()))
        self._require_targets(tuple(sorted(targets)))


def classify_context_commit(phase, dialect, before, domains):
    """Only a whole, known Context command can omit the agent-work wake.

    The work selectors cover queued inputs, turns, schedules, configuration and
    relevance. Context graphs and progress update none of those selectors.
    Cleanup matches the original writer and its final native mutation witness.
    """
    if not domains or before is None:
        return
    manager, scope = phase.session.transactions, phase.scope
    if dialect == "sqlite":
        initial = getattr(scope, "_initial_changes", None), getattr(scope, "_initial_schema", None)
        if getattr(manager, "_phase_guard", None) is None or initial != before:
            return
    elif dialect == "oracle":
        if before != (scope.native_transaction_id, manager._admission_step):
            return
    else:
        return
    # Take the witness before returning to any participant callback. A later
    # mutation makes cleanup broadcast the ordinary work signal.
    manager._context_work_receipt = scope, dialect, phase.witness()


def preserved_context_domains(session, dialect, implementations, *, content=False):
    """Substituted command programs execute normally but cannot preserve facts."""
    from branespace.data_layer.common.agent_custody.graph_sets.command import original_graph_command

    if not original_graph_command():
        return ()
    if not all(
        command_implementations_current(bindings)
        for bindings in (
            implementations,
            _GRAPH_IMPLEMENTATIONS,
            graph._GRAPH_IMPLEMENTATIONS,
            *event_sets._EVENT_IMPLEMENTATIONS,
        )
    ):
        return ()
    event_module = import_module(
        f"branespace.data_layer.{dialect}"
        + (".substrate.events.store" if dialect == "sqlite" else ".substrate.events")
    )
    prefix = {
        "sqlite": "SQLite",
        "postgresql": "PostgreSQL",
        "mysql": "MySQL",
        "oracle": "Oracle",
        "sqlserver": "SQLServer",
    }[dialect]
    if type(session.events) is not getattr(
        event_module, prefix + "EventStore"
    ) or not command_implementations_current(
        event_module._EVENT_COMMAND_IMPLEMENTATIONS, participants=(session.events,)
    ):
        return ()
    if content and not current_message_content(
        session, session.structured_content, dialect=dialect
    ):
        return ()
    return ("catalog", "authorization")


_GRAPH_IMPLEMENTATIONS = capture_command_implementations(globals())
