"""Adapter-owned mutation revision; no recovery proof from a canonical head alone."""

from dataclasses import dataclass

from branespace.data_layer.oracle.database.change_tracking import change_tracking_eligible
from branespace.data_layer.oracle.database.statements import row
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryOperationConflict
from branespace.kernel.ports.substrate.transactions import TransactionError


@dataclass(frozen=True, slots=True)
class _Revision:
    owner: object
    value: int
    namespace: str
    commit_scn: int | None
    eligible: bool
    write_generation: int


def _observation(owner):
    record = row(
        owner._connection,
        "SELECT revision, ORA_ROWSCN AS commit_scn, SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS "
        "namespace FROM oracle_storage_changes WHERE singleton=1",
    )
    if record is None or type(record["revision"]) is not int or record["revision"] < 0:
        raise RelevanceQueryOperationConflict("Query availability revision is unavailable.")
    return record


def capture(owner):
    try:
        owner._transactions._require_idle()
    except TransactionError:
        raise RelevanceQueryOperationConflict(
            "Query availability capture requires no transaction."
        ) from None
    with owner._transactions.read_snapshot():
        record = _observation(owner)
        eligible = change_tracking_eligible(owner._connection)
    return _Revision(
        owner,
        record["revision"],
        record["namespace"],
        record["commit_scn"],
        eligible,
        owner._transactions._write_generation,
    )


def matches(owner, revision):
    owner._transactions.require_writable(owner._connection)
    if type(revision) is not _Revision or revision.owner is not owner or (not revision.eligible):
        return False
    record = _observation(owner)
    return (
        record["revision"] == revision.value
        and record["namespace"] == revision.namespace
        and (record["commit_scn"] is not None)
        and (record["commit_scn"] == revision.commit_scn)
        and owner._transactions._unmodified_writer_after(revision.write_generation)
        and change_tracking_eligible(owner._connection)
    )
