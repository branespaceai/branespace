"""One-snapshot SQLite roots for ADR-123 HTTP metadata classification."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.agent_run_challenges.records import (
    CHALLENGE_COLUMNS_SQL,
    _challenge_from_row_or_none,
    require_uuid,
)
from branespace.data_layer.sqlite.agent_run_delegations.inspection import (
    SQLiteSequentialInspectionReader,
    SQLiteSequentialInspectionReadError,
    SQLiteSequentialInspectionRows,
    SQLiteSequentialInspectionStructuralError,
    SQLiteSequentialInspectionVocabulary,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)

SQLITE_SEQUENTIAL_HTTP_METADATA_PAGE_LIMIT = 1


@dataclass(frozen=True, slots=True)
class SQLiteSequentialHttpStartMetadataRows:
    """Challenge root, bounded lifecycle lookup, and optional exact lifecycle."""

    challenge: SequentialRunSupervisedChallenge | None
    correlated_job_ids: tuple[str, ...]
    inspection: SQLiteSequentialInspectionRows | None


class SQLiteSequentialHttpMetadataReader:
    """Open one fresh read-only transaction for each public metadata read."""

    __slots__ = ("_database_path", "_inspection")

    def __init__(
        self,
        database_path: Path,
        *,
        vocabulary: SQLiteSequentialInspectionVocabulary,
    ) -> None:
        if not isinstance(database_path, Path):
            raise TypeError("database_path must be a path.")
        if type(vocabulary) is not SQLiteSequentialInspectionVocabulary:
            raise TypeError("vocabulary must be exact SQLite inspection vocabulary.")
        self._database_path = database_path.expanduser().resolve()
        self._inspection = SQLiteSequentialInspectionReader(
            self._database_path,
            vocabulary=vocabulary,
        )

    def read_challenge(
        self,
        *,
        challenge_id: str,
    ) -> SequentialRunSupervisedChallenge | None:
        """Read only one durable challenge in its own coherent snapshot."""

        exact_challenge_id = require_uuid("challenge_id", challenge_id)
        return self._read(lambda connection: _challenge(connection, exact_challenge_id))

    def read_start(
        self,
        *,
        challenge_id: str,
        move_chunk_validator: Callable[..., None],
    ) -> SQLiteSequentialHttpStartMetadataRows:
        """Read one challenge and its only possible lifecycle in one snapshot."""

        exact_challenge_id = require_uuid("challenge_id", challenge_id)

        def read(connection: sqlite3.Connection) -> SQLiteSequentialHttpStartMetadataRows:
            challenge = _challenge(connection, exact_challenge_id)
            if challenge is None:
                return SQLiteSequentialHttpStartMetadataRows(
                    challenge=None,
                    correlated_job_ids=(),
                    inspection=None,
                )
            correlated = _sequential_jobs_for_invocation(
                connection,
                invocation_id=challenge.payload["invocation_id"],
            )
            inspection = None
            if challenge.state is SequentialRunSupervisedChallengeState.CONSUMED:
                inspection = self._inspection.read_in_transaction(
                    connection,
                    job_id=challenge.payload["job_id"],
                    after_sequence=0,
                    page_limit=SQLITE_SEQUENTIAL_HTTP_METADATA_PAGE_LIMIT,
                    move_chunk_validator=move_chunk_validator,
                )
            return SQLiteSequentialHttpStartMetadataRows(
                challenge=challenge,
                correlated_job_ids=correlated,
                inspection=inspection,
            )

        return self._read(read)

    def read_cancellation(
        self,
        *,
        job_id: str,
        move_chunk_validator: Callable[..., None],
    ) -> SQLiteSequentialInspectionRows | None:
        """Read one exact lifecycle root in a fresh coherent snapshot."""

        exact_job_id = require_uuid("job_id", job_id)
        return self._read(
            lambda connection: self._inspection.read_in_transaction(
                connection,
                job_id=exact_job_id,
                after_sequence=0,
                page_limit=SQLITE_SEQUENTIAL_HTTP_METADATA_PAGE_LIMIT,
                move_chunk_validator=move_chunk_validator,
            )
        )

    def _read[T](self, operation: Callable[[sqlite3.Connection], T]) -> T:
        connection: sqlite3.Connection | None = None
        try:
            connection = connect_readonly_database(self._database_path)
            connection.execute("BEGIN")
            result = operation(connection)
            connection.execute("ROLLBACK")
            return result
        except SQLiteSequentialInspectionStructuralError:
            _rollback_no_raise(connection)
            raise
        except SQLiteSequentialInspectionReadError:
            _rollback_no_raise(connection)
            raise
        except (TypeError, ValueError, RuntimeError) as exc:
            _rollback_no_raise(connection)
            if _caused_by_read_failure(exc):
                raise SQLiteSequentialInspectionReadError(
                    "sequential HTTP metadata snapshot could not be read."
                ) from exc
            raise SQLiteSequentialInspectionStructuralError(
                "sequential HTTP metadata rows are malformed."
            ) from exc
        except (OSError, sqlite3.Error, OverflowError) as exc:
            _rollback_no_raise(connection)
            raise SQLiteSequentialInspectionReadError(
                "sequential HTTP metadata snapshot could not be read."
            ) from exc
        finally:
            if connection is not None:
                connection.close()


def _challenge(
    connection: sqlite3.Connection,
    challenge_id: str,
) -> SequentialRunSupervisedChallenge | None:
    row = connection.execute(
        f"""
        SELECT {CHALLENGE_COLUMNS_SQL}
        FROM agent_run_sequential_supervised_challenges
        WHERE challenge_id = ?
        """,
        (challenge_id,),
    ).fetchone()
    if row is None:
        return None
    challenge = _challenge_from_row_or_none(row)
    del row
    if challenge is None:
        raise SQLiteSequentialInspectionStructuralError(
            "sequential HTTP metadata rows are malformed."
        ) from None
    return challenge


def _sequential_jobs_for_invocation(
    connection: sqlite3.Connection,
    *,
    invocation_id: str,
) -> tuple[str, ...]:
    rows = connection.execute(
        """
        SELECT id
        FROM jobs
        WHERE job_type = ?
          AND CASE WHEN json_valid(payload_json)
              THEN json_extract(payload_json, '$.invocation_id') END = ?
        ORDER BY created_at, id
        LIMIT 2
        """,
        (SEQUENTIAL_AGENT_RUN_JOB_TYPE, invocation_id),
    ).fetchall()
    return tuple(row["id"] for row in rows)


def _rollback_no_raise(connection: sqlite3.Connection | None) -> None:
    if connection is None or not connection.in_transaction:
        return
    with suppress(sqlite3.Error):
        connection.execute("ROLLBACK")


def _caused_by_read_failure(exc: BaseException) -> bool:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, (OSError, sqlite3.Error, OverflowError)):
            return True
        cause = cause.__cause__
    return False


__all__ = (
    "SQLITE_SEQUENTIAL_HTTP_METADATA_PAGE_LIMIT",
    "SQLiteSequentialHttpMetadataReader",
    "SQLiteSequentialHttpStartMetadataRows",
)
