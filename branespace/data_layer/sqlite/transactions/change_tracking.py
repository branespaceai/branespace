"""Protected committed-change evidence, separate from local rollback witnesses.

Every selected application table advances this transactional counter. Runtime
connections can read it; only admitted native triggers may update it. The native
total_changes/authorizer witness still detects local writes subsequently rolled
back. Neither value alone is permission or selected-history admission.
"""

import re
from functools import lru_cache

from branespace.kernel.ports.substrate.transactions import TransactionScopeError

CLOCK_TABLE = "core_storage_changes"
MAX_REVISION = 2**63 - 1
_OPERATIONS = {"INSERT": "i", "UPDATE": "u", "DELETE": "d"}
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*")
_RECORD_TRIGGER = re.compile(r"sc_dr_[a-z2-7]{52}(?:_id)?_[iud]")


def trigger_name(table, operation):
    if _IDENTIFIER.fullmatch(table) is None or operation not in _OPERATIONS:
        raise ValueError("Committed-change trigger identity is invalid.")
    return "sc_" + table + "_" + _OPERATIONS[operation]


def trigger_sql(table, operation):
    name = trigger_name(table, operation)
    return (
        f'CREATE TRIGGER "{name}" BEFORE {operation} ON "{table}" BEGIN '
        f"UPDATE {CLOCK_TABLE} SET revision=revision+1 WHERE singleton=1 "
        f"AND typeof(revision)='integer' AND revision BETWEEN 0 AND {MAX_REVISION - 1}; "
        "SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END"
    )


@lru_cache(maxsize=1)
def _fixed_trigger_sources():
    # Pure bundled SQL, not a mutable database catalog or process-wide authority.
    from branespace.data_layer.sqlite.database.manager import load_migrations

    matches = [m for m in load_migrations() if m.name == "storage_change_clock"]
    if len(matches) != 1:
        raise TransactionScopeError("Committed-change schema is unavailable.")
    additions = [
        m
        for m in load_migrations()
        if m.name
        in {
            "turn_work_heads",
            "worker_wake_heads",
            "context_summary_candidates",
            "corpus_revision_heads",
            "agent_relation_targets",
            "event_correlations",
            "input_inventory_changes",
        }
    ]
    if len(additions) != 7:
        raise TransactionScopeError("Committed-change schema is unavailable.")
    return frozenset(
        re.findall(
            r'CREATE TRIGGER "(sc_[a-z0-9_]+)"', matches[0].sql + "".join(m.sql for m in additions)
        )
    )


def authorized_trigger(source):
    """Permit bundled triggers and the exact admitted record compiler namespace.

    Runtime DDL is forbidden. Dynamic record preparation checks every generated
    trigger definition against its layout manifest before granting record use.
    This check alone does not admit an arbitrary database schema.
    """
    return type(source) is str and (
        source in _fixed_trigger_sources() or _RECORD_TRIGGER.fullmatch(source) is not None
    )


@lru_cache(maxsize=1)
def _fixed_trigger_definitions():
    from branespace.data_layer.sqlite.database.manager import (
        load_migrations,
        split_sql_statements,
        strip_leading_sql_comments,
    )

    wanted, expected = _fixed_trigger_sources(), {}
    for migration in load_migrations():
        for statement in split_sql_statements(migration):
            sql = strip_leading_sql_comments(statement).strip().removesuffix(";")
            match = re.match(r'CREATE TRIGGER "(sc_[a-z0-9_]+)"', sql)
            if match is not None and match[1] in wanted:
                expected[match[1]] = sql
    if expected.keys() != wanted:
        raise TransactionScopeError("Bundled committed-change definitions are incomplete.")
    return tuple(sorted(expected.items()))


def change_tracking_eligible(connection):
    """Audit physical structure at connection open, never on a prompt getter."""
    from branespace.data_layer.sqlite.transactions.native import _SQLiteRuntimeLease
    from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

    if type(connection) is _SQLiteRuntimeLease:
        owner = getattr(connection._lease._owner, "_physical_profile_owner", None)
        if type(owner) is SQLiteConnectionOwner and owner._pins[1] is not None:
            connection._require_live()
            native = connection._lease.connection
            profile = owner._physical_revisions.get(id(native))
            return (
                profile is not None
                and profile[0] is native
                and profile[1] == owner.changes.structure_generation
                and profile[2] is not None
            )
    cursor = connection.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND name LIKE 'sc_%'"
    )
    try:
        actual = {row["name"]: row["sql"].strip().removesuffix(";") for row in cursor}
    finally:
        cursor.close()
    return all(actual.get(name) == sql for name, sql in _fixed_trigger_definitions())


def revision_query_parts():
    """A scalar proof joined into the caller's one fixed coherent acquisition."""
    return (
        ["committed_change_input AS (SELECT 1 AS singleton)"],
        [
            "SELECT 'committed_change' AS record_role,'1' AS record_key,NULL AS record_position "
            "FROM committed_change_input"
        ],
        ["c.revision AS committed_change_revision"],
        [f"LEFT JOIN {CLOCK_TABLE} c ON k.record_role='committed_change' AND c.singleton=1"],
        {},
    )


def decode_revision(records):
    rows = tuple(records)
    if len(rows) != 1:
        raise TransactionScopeError("Committed-change evidence is missing or ambiguous.")
    row = rows[0]
    revision = row["committed_change_revision"]
    if (
        row["record_role"] != "committed_change"
        or row["record_key"] != "1"
        or row["record_position"] is not None
        or type(revision) is not int
        or not 0 <= revision <= MAX_REVISION
    ):
        raise TransactionScopeError("Committed-change evidence is invalid.")
    return revision


def readonly_revision(connection, transactions):
    """Compatibility acquisition for an already admitted owned read snapshot."""
    if transactions._connection is not connection or transactions._scope is not None:
        return None
    witness = transactions._observation_witness()
    if witness is None:
        return None
    row = connection.execute(f"SELECT revision FROM {CLOCK_TABLE} WHERE singleton=1").fetchone()
    if row is None or transactions._observation_witness() is not witness:
        return None
    revision = row["revision"]
    return revision if type(revision) is int and 0 <= revision <= MAX_REVISION else None
