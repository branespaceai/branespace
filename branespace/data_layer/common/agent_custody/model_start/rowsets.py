"""One fixed model-claim acquisition below the original same-writer owner.

Only immutable implementation coordinates are retained here. Supplied parents
belong to the caller's enrolled claim; current prefix and policy facts are read
afresh in one statement, without another parent projection or a new memo.
"""

from importlib import import_module
from inspect import getattr_static
from sys import modules

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets import events as event_rows
from branespace.data_layer.common.agent_custody.graph_sets import rowsets, run_policy
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.runtime import runtime_rows
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.fact_readers.settings import setting_sources
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    MoveState,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
    agent_run_policy_from_value,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE
from branespace.kernel.ports.agents.sequential_run_delegations import SequentialRunMovePrefixSummary
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_COORDINATE = {"scope_type": "capability_policy", "scope_id": "agent.run", "key": "execution.v1"}
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_MOVE = (
    "id",
    "run_id",
    "sequence",
    "move_type",
    "state",
    "payload_json",
    "created_at",
    "updated_at",
)
_PREFIX = ("delegation_id", "run_id", "move_count", "last_move_id", "last_move_state")
_PREFIXES = {
    "sqlite": "SQLite",
    "postgresql": "PostgreSQL",
    "mysql": "MySQL",
    "oracle": "Oracle",
    "sqlserver": "SQLServer",
}


def _bounded(sql, limit, dialect):
    return sql + (
        f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"
        if dialect == "sqlserver"
        else f" FETCH FIRST {limit} ROWS ONLY"
        if dialect == "oracle"
        else f" LIMIT {limit}"
    )


def _query(dialect):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    ctes = [
        "claim_prefix AS (SELECT "
        + ",".join(_PREFIX)
        + " FROM "
        + table("agent_run_sequential_move_prefixes")
        + " WHERE run_id="
        + bind("claim_run")
        + ")"
    ]
    # Rank the complete selected Run, not a sequence range. A gap or an extra
    # Move at a distant sequence must remain visible as an overflow witness.
    ctes += [
        "claim_move_keys AS (SELECT id,ROW_NUMBER() OVER (ORDER BY sequence) AS ordinal FROM "
        + table("moves")
        + " WHERE run_id="
        + bind("claim_run")
        + ")",
        "claim_moves AS (SELECT m.* FROM claim_move_keys k JOIN "
        + table("moves")
        + " m ON m.id=k.id WHERE k.ordinal<=COALESCE((SELECT move_count FROM claim_prefix),0)+1)",
    ]
    for kind in ("job", "run"):
        correlation = event_rows._correlation(
            kind + "_id", bind("claim_" + kind), dialect, "00000000-0000-4000-8000-000000000001"
        )
        selected = (
            "SELECT sequence FROM "
            + table("events")
            + " WHERE event_type="
            + bind("claim_" + kind + "_type")
            + " AND "
            + correlation
            + " ORDER BY sequence"
        )
        ctes.append("claim_" + kind + "_roots AS (" + _bounded(selected, 2, dialect) + ")")
    ctes.append(
        "claim_root_keys AS (SELECT 'job' AS root_role,sequence FROM claim_job_roots "
        "UNION ALL SELECT 'run',sequence FROM claim_run_roots)"
    )
    ctes.append(
        "claim_roots AS (SELECT k.root_role,e.* FROM claim_root_keys k JOIN "
        + table("events")
        + " e ON e.sequence=k.sequence)"
    )
    setting_ctes, setting_fields = setting_sources(native)
    ctes.extend(setting_ctes)
    packed = [
        rowsets.packed_rows(
            tuple((name, "m." + name) for name in _MOVE), "claim_moves m", "1=1", dialect=dialect
        )
        + " AS move_rows",
        rowsets.packed_rows(
            tuple((name, "r." + name) for name in ("root_role", *_EVENT)),
            "claim_roots r",
            "1=1",
            dialect=dialect,
        )
        + " AS root_rows",
    ]
    scalar = [
        alias + "." + name + " AS " + role + "_" + name
        for role, alias, fields in (
            ("prefix", "p", _PREFIX),
            ("setting", "s", setting_fields),
            ("current", "e", _EVENT),
        )
        for name in fields
    ]
    anchor = "(SELECT 1 AS anchor" + (" FROM dual" if dialect == "oracle" else "") + ") a"
    return (
        "WITH "
        + ",".join(ctes)
        + " SELECT "
        + ",".join((*packed, *scalar))
        + " FROM "
        + anchor
        + " LEFT JOIN claim_prefix p ON 1=1 LEFT JOIN claim_setting s ON 1=1 "
        "LEFT JOIN claim_policy_event e ON 1=1"
    ), setting_fields


def _current_policy(record, *, adapter):
    setting_row = (
        None
        if record["setting_scope_type"] is None
        else {name: record["setting_" + name] for name in adapter.setting_fields}
    )
    fact = (
        None
        if record["current_id"] is None
        else {name: record["current_" + name] for name in _EVENT}
    )
    if setting_row is None and fact is None:
        return AgentRunPolicySnapshot(None, AgentRunPolicy())
    if setting_row is None or fact is None:
        raise ValueError("canonical_setting_projection_unavailable")
    if adapter.dialect not in ("sqlite", "postgresql"):
        adapter.settings._require_coordinate(setting_row, tuple(_COORDINATE.values()))
    setting, event = adapter.decode_setting(setting_row), adapter.decode_event(fact)
    if (
        event.source != SETTING_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or not 1 <= event.sequence <= 2**53 - 1
        or adapter.encode(to_json_compatible(event.payload))
        != adapter.encode(_COORDINATE | {"value": to_json_compatible(setting.value)})
    ):
        raise ValueError("canonical_setting_projection_unavailable")
    return AgentRunPolicySnapshot(event.sequence, agent_run_policy_from_value(setting.value))


class ModelStartRows:
    """Original native readers and helpers; this configuration holds no facts."""

    def __init__(self, dialect):
        self.dialect = dialect
        root = f"branespace.data_layer.{dialect}"
        settings_name = root + (
            ".substrate.settings.store" if dialect == "sqlite" else ".substrate.settings"
        )
        policy_name = (
            root + ".governance.agent_run_policy.store"
            if dialect == "sqlite"
            else settings_name
            if dialect == "postgresql"
            else root + ".governance.authority.policies"
        )
        policy, self.settings = import_module(policy_name), import_module(settings_name)
        runtime = import_module(
            root + (".extensions.runtime.store" if dialect == "sqlite" else ".extensions.runtime")
        )
        events = import_module(
            root + (".substrate.events.store" if dialect == "sqlite" else ".substrate.events")
        )
        self.policy_type = getattr(policy, _PREFIXES[dialect] + "AgentRunPolicyStore")
        self.decode_move = runtime.move_from_row if dialect == "sqlite" else runtime._move
        self.decode_event = events.event_from_row if dialect == "sqlite" else events._event
        self.decode_setting = (
            self.settings.setting_from_row if dialect == "sqlite" else self.settings._setting
        )
        if dialect == "sqlite":
            self.settings_type, self.child_attribute = (
                self.settings.SQLiteSettingsStore,
                "_settings",
            )
            self.encode = import_module(root + ".serialization.json_codec").encode_canonical_json
        elif dialect == "postgresql":
            self.settings_type, self.child_attribute = None, None
            self.encode = run_policy._encoded
        else:
            self.settings_type, self.child_attribute = self.settings._SettingRows, "_rows"
            self.encode = self.settings.encode
        self.query, self.setting_fields = _query(dialect)
        namespaces = {
            modules[__name__],
            policy,
            self.settings,
            runtime,
            events,
            run_policy,
            rowsets,
            event_rows,
            modules[_read.__module__],
        }
        if dialect == "sqlite":
            namespaces.add(import_module(root + ".serialization.json_codec"))
            namespaces.add(import_module(root + ".substrate.settings.canonical_setting"))
        else:
            namespaces.add(runtime_rows)
        if dialect not in ("sqlite", "postgresql"):
            namespaces.add(import_module(root + ".database.statements"))
            namespaces.add(import_module(root + ".database.event_queries"))
        self.program = tuple(
            binding
            for module in namespaces
            for binding in capture_command_implementations(vars(module))
        )

    def eligible(self, session):
        policy = session.agent_run_policy
        if (
            type(policy) is not self.policy_type
            or type(policy._coordinate) is not dict
            or policy._coordinate != _COORDINATE
            or policy._connection is not session._connection
            or policy._transactions is not session.transactions
        ):
            return False
        if self.dialect == "sqlite" and policy._db is not session._connection:
            return False
        owners = [policy, self]
        if self.child_attribute is not None:
            child = getattr(policy, self.child_attribute)
            if (
                type(child) is not self.settings_type
                or child._connection is not session._connection
            ):
                return False
            if getattr(child, "_transactions", session.transactions) is not session.transactions:
                return False
            owners.append(child)
        if any(
            type(owner).__getattribute__ is not object.__getattribute__
            or getattr_static(type(owner), "__getattr__", None) is not None
            for owner in owners
        ):
            return False
        return command_implementations_current(self.program, participants=tuple(owners))

    def read(self, session, parents):
        job, run, delegation = parents
        if (
            job is None
            or run is None
            or delegation is None
            or run.job_id != job.id
            or delegation.scope.job_id != job.id
            or delegation.scope.run_id != run.id
        ):
            raise TransactionScopeError("Model claim parents are unavailable.")
        # Keep the original native policy's snapshot/current-owner requirement.
        policy = session.agent_run_policy
        if self.dialect == "sqlite":
            if (
                policy._transactions._connection is not policy._connection
                or not policy._connection.in_transaction
            ):
                raise ValueError("canonical_setting_snapshot_required")
        else:
            policy._snapshot_required()
        parameters = {
            "claim_job": job.id,
            "claim_run": run.id,
            "claim_job_type": JOB_CREATED_EVENT_TYPE,
            "claim_run_type": RUN_CREATED_EVENT_TYPE,
            "claim_setting_type": SETTING_EVENT_TYPE,
        }
        parameters.update({"claim_" + name: value for name, value in _COORDINATE.items()})
        if self.dialect not in ("sqlite", "postgresql"):
            parameters["claim_coordinate"] = self.settings._key(tuple(_COORDINATE.values()))
        rows = _read(session._connection, self.query, parameters, dialect=self.dialect, bound=1)
        if len(rows) != 1:
            raise TransactionScopeError("Model claim rowset is unavailable.")
        row = rows[0]
        if row["prefix_run_id"] is None:
            raise TransactionScopeError("Model claim has no canonical prefix.")
        prefix = {name: row["prefix_" + name] for name in _PREFIX}
        state = prefix["last_move_state"]
        prefix["last_move_state"] = None if state is None else MoveState(state)
        head = SequentialRunMovePrefixSummary(**prefix)
        moves = tuple(
            self.decode_move(value)
            for value in sorted(
                rowsets.unpack(row["move_rows"]), key=lambda value: value["sequence"]
            )
        )
        if (
            head.run_id != run.id
            or head.delegation_id != delegation.delegation_id
            or head.move_count != len(moves)
            or head.last_move_id != (None if not moves else moves[-1].id)
            or head.last_move_state != (None if not moves else moves[-1].state)
        ):
            raise TransactionScopeError("Model claim prefix contradicts its canonical summary.")
        captured = run_policy.captured_policy_from_roots(
            job,
            run,
            tuple(
                (value["root_role"], {name: value[name] for name in _EVENT})
                for value in rowsets.unpack(row["root_rows"])
            ),
            require_capture=True,
            decode_event=self.decode_event,
        )
        return moves, captured, _current_policy(row, adapter=self)
