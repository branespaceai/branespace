"""Conservative PostgreSQL-local change evidence for read-only query recovery."""

from dataclasses import dataclass

from psycopg.pq import TransactionStatus

from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryOperationConflict


@dataclass(frozen=True, slots=True)
class _Revision:
    owner: object
    snapshot: str
    eligible: bool


def _observation(connection):
    return connection.execute(
        """
        SELECT pg_current_snapshot()::text AS snapshot,
               current_setting('track_counts') = 'on' AS tracking,
               (SELECT COALESCE(SUM(n_tup_ins+n_tup_upd+n_tup_del), 0)::bigint
                FROM pg_stat_xact_all_tables) AS writes,
               NOT has_schema_privilege(current_schema(), 'CREATE')
               AND NOT EXISTS (
                   SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                   WHERE n.nspname=current_schema() AND c.relkind='r'
                     AND has_table_privilege(c.oid, 'TRUNCATE')
               ) AS dml_only
        """
    ).fetchone()


def _eligible(row):
    return (
        row is not None
        and type(row["snapshot"]) is str
        and row["tracking"] is True
        and row["dml_only"] is True
        and type(row["writes"]) is int
        and row["writes"] == 0
    )


def capture(owner):
    if owner._connection.info.transaction_status != TransactionStatus.IDLE:
        raise RelevanceQueryOperationConflict("Query availability capture requires no transaction.")
    row = _observation(owner._connection)
    return _Revision(owner, row["snapshot"], _eligible(row))


def matches(owner, revision):
    owner._transactions.require_writable(owner._connection)
    if type(revision) is not _Revision or revision.owner is not owner or not revision.eligible:
        return False
    row = _observation(owner._connection)
    # MVCC snapshot equality rejects intervening commits, including change-back.
    # Acquiring Core's writer assigns an XID but does not itself advance the
    # completed-XID horizon. Local DML is invisible to that snapshot, so require
    # zero backend-local write counts as well. These may include older unflushed
    # work: conservatively withhold proof rather than compare/reset counters.
    # DDL/TRUNCATE authority is ineligible; ordinary Core roles have DML only.
    # Neither this token nor a later query may settle or replay an old outcome.
    return _eligible(row) and row["snapshot"] == revision.snapshot
