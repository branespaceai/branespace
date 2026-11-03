"""Conservative PostgreSQL-local change evidence for read-only query recovery."""

from dataclasses import dataclass

from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.transactions.observations import (
    dml_observation as _observation,
)
from branespace.data_layer.postgresql.transactions.observations import (
    pristine_dml as _eligible,
)
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryOperationConflict


@dataclass(frozen=True, slots=True)
class _Revision:
    owner: object
    snapshot: str
    eligible: bool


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
