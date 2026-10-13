from __future__ import annotations

import sqlite3

from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.conversation_turns.work import (
    AGENT_WORK_LINK_CTES,
    read_early_sequential_turn_run,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.snapshots import (
    sqlite_read_snapshot,
    sqlite_transaction_utc_timestamp,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.memory.revectorization_primitives import MEMORY_REVECTORIZE_JOB_TYPE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
)
from branespace.kernel.ports.substrate.notifications import (
    BackgroundWorkSnapshot,
    BackgroundWorkSource,
)


class SQLiteBackgroundWorkReader:
    def __init__(self, connection: sqlite3.Connection, *, identities, conversations):
        self._connection = connection
        self._identities, self._conversations = identities, conversations

    def read_snapshot(self, *, limit, after, authority_scope):
        if not self._connection.in_transaction:
            raise ValueError("Work inspection requires the selected snapshot.")
        for participant in (self._identities, self._conversations):
            if participant._connection is not self._connection:
                raise ValueError("Work reader belongs to another session.")
        identity = self._identities.read()
        if identity is None:
            raise ValueError("Work inspection requires its local owner.")
        return _read_in_snapshot(
            self._connection,
            limit=limit,
            after=after,
            authority_scope=authority_scope,
            principal=PrincipalScope(identity.principal_id, identity.private_space_id),
            conversations=self._conversations,
        )


# Filter before pagination; a turn can outlive its Job while publication/Memory
# settles, and a terminal turn can retain unfinished or uncertain owner work.
_MEMBERS = (
    """WITH active_jobs AS (
    SELECT id, created_at FROM jobs WHERE state IN ('queued', 'running')
), """
    + AGENT_WORK_LINK_CTES
    + """, eligible_turns AS (
    SELECT turn_id FROM conversation_agent_turns
    WHERE state IN ('queued', 'running', 'cancellation_requested')
    UNION
    SELECT t.turn_id FROM turn_work_links t JOIN active_jobs j ON j.id = t.job_id
), members AS (
    SELECT 'turn:' || t.turn_id AS item_key, t.created_at,
           t.turn_id, l.job_id
    FROM eligible_turns e JOIN conversation_agent_turns t ON t.turn_id = e.turn_id
    LEFT JOIN turn_work_links l ON l.turn_id = t.turn_id
    UNION ALL
    SELECT 'job:' || j.id, j.created_at, NULL, j.id FROM active_jobs j
    WHERE NOT EXISTS (SELECT 1 FROM turn_work_links t WHERE t.job_id = j.id)
)
"""
)


def read_background_work_snapshot(
    connection: sqlite3.Connection,
    *,
    limit: int,
    after: tuple[str, str] | None,
    authority_scope: str,
) -> BackgroundWorkSnapshot:
    """Read one page and exact owner evidence under one read-only snapshot.

    No planning, worker invocation, progress inference, or private provider
    storage is involved. Payload-bearing records remain internal to composition.
    """
    from branespace.data_layer.sqlite.agents.conversation_turns.private_metadata import (
        SQLitePrivateConversationMetadataStore,
    )
    from branespace.data_layer.sqlite.substrate.identity.ownership import (
        SQLiteResourceOwnershipStore,
    )
    from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

    transactions = SQLiteUnitOfWork(connection)
    reader = SQLiteBackgroundWorkReader(
        connection,
        identities=SQLiteLocalIdentityStore(connection, transactions=transactions),
        conversations=SQLitePrivateConversationMetadataStore(
            connection, SQLiteResourceOwnershipStore(connection, transactions=transactions)
        ),
    )
    with sqlite_read_snapshot(connection):
        return reader.read_snapshot(limit=limit, after=after, authority_scope=authority_scope)


def _read_in_snapshot(connection, *, limit, after, authority_scope, principal, conversations):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid work page limit.")
    parameters = {
        "authority_scope": authority_scope,
        "principal_id": principal.principal_id,
        "private_space_id": principal.private_space_id,
    }
    observed_at = sqlite_transaction_utc_timestamp(connection)
    # A personal inventory cannot reveal another principal's active work,
    # including through counts on a page beyond that work's position.
    foreign = connection.execute(
        _MEMBERS
        + """SELECT 1 FROM members m
        JOIN conversation_agent_turns t ON t.turn_id = m.turn_id
        WHERE t.command_origin NOT IN ('local.cli', 'local.http', 'remote.channel')
          OR NOT EXISTS (
            SELECT 1 FROM resource_ownerships o WHERE o.resource_id = t.conversation_id
              AND o.principal_id = :principal_id AND o.private_space_id = :private_space_id
          ) LIMIT 1""",
        parameters,
    ).fetchone()
    if foreign is not None:
        raise ValueError("Personal work scope is unavailable.")
    duplicate = connection.execute(
        _MEMBERS
        + """SELECT t.job_id FROM turn_work_links t
           JOIN (SELECT DISTINCT job_id FROM members WHERE job_id IS NOT NULL) m
             ON m.job_id = t.job_id
           GROUP BY t.job_id HAVING count(*) > 1
           UNION ALL
           SELECT t.job_id FROM conversation_agent_turns t
           JOIN (SELECT DISTINCT job_id FROM members WHERE job_id IS NOT NULL) m
             ON m.job_id = t.job_id
           GROUP BY t.job_id HAVING count(*) > 1
           UNION ALL SELECT turn_id FROM members WHERE turn_id IS NOT NULL
           GROUP BY turn_id HAVING count(*) > 1 LIMIT 1""",
        parameters,
    ).fetchone()
    if duplicate is not None:
        raise ValueError("Ambiguous work owner linkage.")
    total = connection.execute(_MEMBERS + "SELECT count(*) FROM members", parameters).fetchone()[0]
    predicate = (
        "" if after is None else "WHERE (created_at, item_key) > (:after_created, :after_key)"
    )
    if after is not None:
        parameters.update(after_created=after[0], after_key=after[1])
    parameters["limit"] = limit + 1
    rows = connection.execute(
        _MEMBERS + f"SELECT * FROM members {predicate} ORDER BY created_at, item_key LIMIT :limit",
        parameters,
    ).fetchall()
    sources = tuple(
        _read_source(connection, row, authority_scope, principal, conversations)
        for row in rows[:limit]
    )
    return BackgroundWorkSnapshot(sources, total, len(rows) > limit, observed_at)


def _read_source(
    connection: sqlite3.Connection, row: sqlite3.Row, authority_scope: str, principal, conversations
) -> BackgroundWorkSource:
    runtime = SQLiteRuntimeStore(connection)
    turn = (
        None
        if row["turn_id"] is None
        else SQLiteAgentSessionTurnStore(connection).get(row["turn_id"])
    )
    job = None if row["job_id"] is None else runtime.get_job(row["job_id"])
    if (row["turn_id"] is not None and turn is None) or (row["job_id"] is not None and job is None):
        raise ValueError("Work owner evidence is missing.")
    run_id = None if turn is None else turn.run_id
    if turn is not None:
        if conversations.get_private_session(turn.conversation_id, principal) is None:
            raise ValueError("Work conversation authority is unavailable.")
        if turn.job_id is None and job is not None:
            run_id = read_early_sequential_turn_run(
                connection, turn=turn, job=job, authority_scope=authority_scope
            )
        elif turn.job_id != row["job_id"]:
            raise ValueError("Work owner linkage changed.")
        if turn.run_id is not None:
            run = runtime.get_run(turn.run_id)
            if job is None or run is None or run.job_id != job.id:
                raise ValueError("Work Run linkage is inconsistent.")
        if turn.move_id is not None:
            move = runtime.get_move(turn.move_id)
            if move is None or turn.run_id is None or move.run_id != turn.run_id:
                raise ValueError("Work Move linkage is inconsistent.")
    relevance = memory = None
    if job is not None and job.job_type == RELEVANCE_HOST_PROJECTION_JOB_TYPE:
        relevance = SQLiteRelevanceHostProjectionCoordinationStore(connection).get(job.id)
        if relevance is None or turn is not None:
            raise ValueError("Index work owner evidence is missing or inconsistent.")
    if job is not None and job.job_type == MEMORY_REVECTORIZE_JOB_TYPE:
        memory = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(job.id)
        if memory is None or turn is not None:
            raise ValueError("Memory work owner evidence is missing or inconsistent.")
    return BackgroundWorkSource(
        row["item_key"], row["created_at"], turn, job, relevance, memory, run_id
    )
