"""Routing attempt and Profile facts for the same native Context read."""

from importlib import import_module

from branespace.data_layer.common.agent_custody.inputs import routing_reads
from branespace.data_layer.common.agent_custody.routing_profiles import (
    access,
    current,
    facts,
    queries,
)
from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)
from branespace.kernel.ports.models.currentness import RoutingContextFacts
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class RoutingContextReads:
    def __init__(self, dialect):
        profile_path = {"sqlite": "routing_presets.store", "postgresql": "profiles.presets"}.get(
            dialect, "profiles.routing"
        )
        attempts = import_module(f"branespace.data_layer.{dialect}.agents.routing.attempts")
        profile = import_module(f"branespace.data_layer.{dialect}.agents.{profile_path}")
        prefix = {
            "sqlite": "SQLite",
            "postgresql": "PostgreSQL",
            "mysql": "MySQL",
            "sqlserver": "SQLServer",
            "oracle": "Oracle",
        }[dialect]
        self.dialect = dialect
        self.attempts = attempts._ROUTING_READS
        self.attempt_module = attempts
        self.readers = graph_reader_implementations(
            getattr(attempts, prefix + "RoutingAttemptStore"),
            getattr(profile, prefix + "RoutingProfileStore"),
            current.RoutingCurrentProjection,
        )
        self.program = ImplementationBindings(
            binding
            for obj in (
                attempts,
                profile,
                routing_reads,
                routing_reads.RoutingReadAdapter,
                current,
                queries,
                facts,
                access,
                access.RoutingAccess,
            )
            for binding in capture_command_implementations(vars(obj))
        )
        self.event = access._types(dialect)[2]

    def current(self, session):
        attempts, profiles = session.routing_attempts, session.routing_profiles
        projection = getattr(profiles, "_current", None)
        if (
            projection is None
            or self.attempt_module._ROUTING_READS is not self.attempts
            or not self.attempts.eligible(attempts)
            or not native_readers_match(
                (attempts, profiles, projection), self.readers, session._connection
            )
            or profiles._transactions is not session.transactions
            or attempts._transactions is not session.transactions
            or projection._dialect != self.dialect
            or projection._event is not self.event
            or not command_implementations_current(
                self.program, participants=(self.attempts, projection)
            )
        ):
            return False
        method = projection._read
        if self.dialect in ("sqlite", "postgresql"):
            owner = getattr(method, "__self__", None)
            return (
                type(owner) is access.RoutingAccess
                and owner.connection is session._connection
                and owner.dialect == self.dialect
                and method.__func__ is access.RoutingAccess.read
            )
        return method == profiles._read

    def parts(self, selected):
        attempt, fields, relation = self.attempts.context_part(selected.attempt_id)
        profile, columns, maximum = queries.query(
            dialect=self.dialect, profile_id=selected.profile.profile_id, joined=True
        )
        return (attempt, profile), (fields, relation, columns, maximum)

    def decode(self, session, request, plan, rows):
        fields, relation, columns, maximum = plan
        attempt = tuple(row for row in rows if row["record_role"] == "ctx_route_attempt")
        profiles = tuple(row for row in rows if row["record_role"].startswith("rp_"))
        selected = request.owner
        if (
            len(attempt) != 1
            or attempt[0]["record_key"] != selected.attempt_id
            or len(profiles) > maximum
            or request.history.transition_event_id is not None
        ):
            raise TransactionScopeError(
                "Routing Context selectors differ from their canonical evidence."
            )
        record = self.attempts._decode(
            session.routing_attempts,
            {name: attempt[0]["ra_" + name] for name in fields},
            selected.attempt_id,
            relation,
            queue=False,
            admitted_history=request.history,
        )
        normalized = (
            dict(
                record_role=row["record_role"][3:],
                record_key=row["record_key"],
                record_position=row["record_position"],
                **{name: row["rp_" + name] for name in columns},
            )
            for row in profiles
        )
        found, _, _ = facts.records(queries.split(normalized, event=self.event))
        return RoutingContextFacts(record, found[selected.profile.profile_id])
