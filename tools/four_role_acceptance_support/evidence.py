"""Post-run metadata, privacy-boundary, generation, and integrity evidence."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from tools.four_role_acceptance_support.base import (
    TARGET_EMBEDDING_MODEL_DIGEST,
    TARGET_EMBEDDING_MODEL_ID,
    AcceptanceConfig,
    FourRoleAcceptanceError,
    GenerationEvidence,
    RunIdentity,
    instance_database_path,
    open_sqlite_read_only,
    require_prefixed_sha256,
)


def inspect_promoted_generation(
    config: AcceptanceConfig,
    *,
    revectorization_job_id: str,
    target_settings_revision: str,
    expected_source_dimensions: int,
    expected_target_dimensions: int,
) -> GenerationEvidence:
    try:
        with open_sqlite_read_only(instance_database_path(config.home)) as connection:
            scope = _memory_scope_key(connection, config)
            generation_rows = tuple(
                connection.execute(
                    """
                SELECT g.generation_pin,
                       CASE WHEN a.generation_pin = g.generation_pin THEN 'active'
                            WHEN EXISTS (
                                SELECT 1 FROM memory_corpus_rebuilds r
                                WHERE r.scope_key = g.scope_key AND r.state = 'promoted'
                                  AND r.source_generation_pin = g.generation_pin
                            ) THEN 'superseded' ELSE 'unselected' END,
                       v.model_id, v.revision_id, v.space_digest, v.dimensions,
                       g.desired_settings_revision, g.origin_job_id
                FROM memory_corpus_generations g
                JOIN memory_corpus_active a ON a.scope_key = g.scope_key
                JOIN relevance_vector_spaces v ON v.space_digest = g.space_digest
                WHERE g.scope_key = ?
                """,
                    (scope,),
                )
            )
            action = connection.execute(
                """
                SELECT r.job_id, j.id, r.source_generation_pin, r.target_generation_pin,
                       g.desired_settings_revision, r.state
                FROM memory_corpus_rebuilds r JOIN jobs j ON j.id = r.job_id
                JOIN memory_corpus_generations g
                  ON g.scope_key = r.scope_key AND g.generation_pin = r.target_generation_pin
                WHERE r.scope_key = ? AND r.job_id = ?
                """,
                (scope, revectorization_job_id),
            ).fetchone()
            proposition_count = connection.execute(
                "SELECT COUNT(*) FROM memory_corpus_revisions WHERE scope_key = ?",
                (scope,),
            ).fetchone()
            target_vector_count = connection.execute(
                """
                SELECT COUNT(*) FROM memory_corpus_vectors v
                JOIN memory_corpus_active a USING(scope_key, generation_pin)
                WHERE v.scope_key = ?
                """,
                (scope,),
            ).fetchone()
    except sqlite3.Error as exc:
        raise FourRoleAcceptanceError("Promoted Memory generation inspection failed.") from exc

    if len(generation_rows) != 2 or action is None:
        raise FourRoleAcceptanceError("Memory generation promotion cardinality is invalid.")
    by_state = {row[1]: row for row in generation_rows}
    if set(by_state) != {"active", "superseded"}:
        raise FourRoleAcceptanceError("Memory generation states are invalid after promotion.")
    source = by_state["superseded"]
    target = by_state["active"]
    if (
        source[2] != config.source_embedding_model_id
        or source[3] != f"sha256:{config.source_embedding_model_digest}"
        or source[5] != expected_source_dimensions
        or target[2] != TARGET_EMBEDDING_MODEL_ID
        or target[3] != f"sha256:{TARGET_EMBEDDING_MODEL_DIGEST}"
        or target[5] != expected_target_dimensions
        or target[6] != target_settings_revision
        or target[7] != revectorization_job_id
        or source[4] == target[4]
    ):
        raise FourRoleAcceptanceError("Memory vector-space promotion evidence is invalid.")
    if tuple(action) != (
        revectorization_job_id,
        revectorization_job_id,
        source[0],
        target[0],
        target_settings_revision,
        "promoted",
    ):
        raise FourRoleAcceptanceError("Memory revectorization cutover evidence is invalid.")
    if (
        proposition_count is None
        or target_vector_count is None
        or type(proposition_count[0]) is not int
        or proposition_count[0] < 1
        or target_vector_count[0] != proposition_count[0]
    ):
        raise FourRoleAcceptanceError("Promoted Memory vector coverage is incomplete.")
    return GenerationEvidence(
        source_generation_pin=source[0],
        source_vector_space_digest=require_prefixed_sha256(
            source[4],
            label="source vector-space digest",
        ),
        source_dimensions=source[5],
        target_generation_pin=target[0],
        target_vector_space_digest=require_prefixed_sha256(
            target[4],
            label="target vector-space digest",
        ),
        target_dimensions=target[5],
        revectorization_job_id=revectorization_job_id,
    )


def _memory_scope_key(connection: sqlite3.Connection, config: AcceptanceConfig) -> str | None:
    row = connection.execute(
        "SELECT scope_key FROM memory_corpus_scopes WHERE plugin_id = ? AND memory_scope_id = ?",
        (config.memory_plugin_id, config.memory_scope_id),
    ).fetchone()
    return row[0] if row is not None else None


def assert_fact_retained(config: AcceptanceConfig, *, marker: str) -> None:
    try:
        with open_sqlite_read_only(instance_database_path(config.home)) as connection:
            retained = connection.execute(
                "SELECT 1 FROM memory_corpus_revisions WHERE scope_key = ? "
                "AND instr(proposition_text, ?) > 0 LIMIT 1",
                (_memory_scope_key(connection, config), marker),
            ).fetchone()
    except sqlite3.Error as exc:
        raise FourRoleAcceptanceError("Private Memory retention inspection failed.") from exc
    if retained is None:
        raise FourRoleAcceptanceError("Empty-scope Observe did not retain the unique fact.")


def assert_memory_scope_empty(config: AcceptanceConfig) -> None:
    database = instance_database_path(config.home)
    if database.is_symlink() or not database.is_file():
        raise FourRoleAcceptanceError("Initial Memory scope custody is invalid.")
    try:
        with open_sqlite_read_only(database) as connection:
            scope = _memory_scope_key(connection, config)
            if scope is None:
                return
            for table in (
                "memory_corpus_observations",
                "memory_corpus_generations",
                "memory_corpus_revisions",
                "memory_corpus_vectors",
                "memory_corpus_rebuilds",
            ):
                if connection.execute(
                    f"SELECT 1 FROM {table} WHERE scope_key = ? LIMIT 1", (scope,)
                ).fetchone():
                    raise FourRoleAcceptanceError(
                        "The locked Memory scope was not empty before seeding."
                    )
    except sqlite3.Error as exc:
        raise FourRoleAcceptanceError("Initial Memory scope inspection failed.") from exc


def assert_core_lifecycle_rows(
    config: AcceptanceConfig,
    *,
    identities: Sequence[RunIdentity],
    revectorization_job_id: str,
) -> None:
    core_database = config.home / "data/branespace.sqlite3"
    try:
        with open_sqlite_read_only(core_database) as connection:
            for identity in identities:
                job = connection.execute(
                    "SELECT state FROM jobs WHERE id = ?",
                    (identity.job_id,),
                ).fetchone()
                run = connection.execute(
                    "SELECT state FROM runs WHERE id = ? AND job_id = ?",
                    (identity.run_id, identity.job_id),
                ).fetchone()
                moves = tuple(
                    connection.execute(
                        """
                        SELECT sequence, move_type, state
                        FROM moves WHERE run_id = ? ORDER BY sequence
                        """,
                        (identity.run_id,),
                    )
                )
                computer_operations = tuple(
                    connection.execute(
                        """
                        SELECT move_sequence, state, provider_outcome
                        FROM agent_run_sequential_computer_operations
                        WHERE job_id = ? AND run_id = ?
                        ORDER BY move_sequence
                        """,
                        (identity.job_id, identity.run_id),
                    )
                )
                expected_computer_operations = tuple(
                    (sequence, "terminal_recorded", "completed")
                    for sequence, move_type in enumerate(identity.move_types, start=1)
                    if move_type == "agent.run.computer_execution.v1"
                )
                if (
                    job is None
                    or job[0] != "completed"
                    or run is None
                    or run[0] != "completed"
                    or len(moves) != identity.move_count
                    or tuple(row[0] for row in moves) != tuple(range(1, identity.move_count + 1))
                    or tuple(row[1] for row in moves) != identity.move_types
                    or any(row[2] != "completed" for row in moves)
                    or computer_operations != expected_computer_operations
                ):
                    raise FourRoleAcceptanceError(
                        "Durable sequential lifecycle rows are incoherent."
                    )
            revector_job = connection.execute(
                "SELECT job_type, state FROM jobs WHERE id = ?",
                (revectorization_job_id,),
            ).fetchone()
            if revector_job is None or tuple(revector_job) != (
                "memory.revectorize.v1",
                "completed",
            ):
                raise FourRoleAcceptanceError("Durable revectorization Job is incoherent.")
    except sqlite3.Error as exc:
        raise FourRoleAcceptanceError("Durable lifecycle inspection failed.") from exc


def assert_private_content_boundary(
    config: AcceptanceConfig,
    *,
    private_values: Sequence[str],
    http_idempotency_key: str,
    retained_values: Sequence[str] = (),
) -> None:
    forbidden = _private_value_encodings(private_values)
    if not forbidden:
        raise FourRoleAcceptanceError("Private content scan has no inputs.")
    database = instance_database_path(config.home)
    if database.is_symlink() or not database.is_file() or database.parent.is_symlink():
        raise FourRoleAcceptanceError("Selected-store Memory database custody is invalid.")
    error = "Private Memory content escaped into Core durable state."
    try:
        with open_sqlite_read_only(database) as connection:
            scope = _memory_scope_key(connection, config)
            _assert_scoped_values(
                connection,
                forbidden=forbidden,
                table="memory_corpus_revisions",
                column="proposition_text",
                allowed=_private_value_encodings(retained_values),
                memory_scope=scope,
                error=error,
            )
    except sqlite3.Error as exc:
        raise FourRoleAcceptanceError("Selected-store Memory inspection failed.") from exc
    for path in sorted(config.home.rglob("*")):
        if path.is_symlink():
            raise FourRoleAcceptanceError("Durable home contains an unexpected symlink.")
        if not path.is_file() or path == database:
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise FourRoleAcceptanceError("Durable content scan could not read a file.") from exc
        if any(value in data for value in forbidden):
            raise FourRoleAcceptanceError("Private Memory content escaped into Core durable state.")
    _assert_http_idempotency_key_custody(config, idempotency_key=http_idempotency_key)


def _private_value_encodings(values: Sequence[str]) -> tuple[bytes, ...]:
    forbidden: set[bytes] = set()
    for value in values:
        if type(value) is not str or not value:
            continue
        raw = value.encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest().encode("ascii")
        forbidden.update(
            {
                raw,
                digest,
                b"sha256:" + digest,
                base64.b64encode(raw),
                base64.urlsafe_b64encode(raw),
                base64.urlsafe_b64encode(raw).rstrip(b"="),
            }
        )
    return tuple(sorted(forbidden))


def _assert_http_idempotency_key_custody(
    config: AcceptanceConfig,
    *,
    idempotency_key: str,
) -> None:
    if type(idempotency_key) is not str or not idempotency_key:
        raise FourRoleAcceptanceError("HTTP idempotency custody input is invalid.")
    encoded = idempotency_key.encode("utf-8")
    core_database = instance_database_path(config.home)
    for path in sorted(config.home.rglob("*")):
        if not path.is_file():
            continue
        if path == core_database:
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise FourRoleAcceptanceError(
                "Idempotency custody scan could not read a file."
            ) from exc
        if encoded in data:
            raise FourRoleAcceptanceError("HTTP idempotency key escaped its bounded registry.")

    try:
        with open_sqlite_read_only(core_database) as connection:
            rows = tuple(
                connection.execute(
                    """
                    SELECT command_name, command_origin, profile_namespace, state
                    FROM command_idempotency
                    WHERE idempotency_key = ?
                    """,
                    (idempotency_key,),
                )
            )
            if rows != (
                (
                    "kernel.agent_runs.invoke",
                    "local.http",
                    "agent.run.sequential.trusted_host.v1",
                    "completed",
                ),
            ):
                raise FourRoleAcceptanceError("HTTP idempotency key registry custody is invalid.")
            _assert_scoped_values(
                connection,
                forbidden=(encoded,),
                table="command_idempotency",
                column="idempotency_key",
                allowed=(encoded,),
                memory_scope=None,
                error="HTTP idempotency key escaped its bounded registry.",
            )
    except sqlite3.Error as exc:
        raise FourRoleAcceptanceError("HTTP idempotency custody inspection failed.") from exc


def _assert_scoped_values(
    connection: sqlite3.Connection,
    *,
    forbidden: tuple[bytes, ...],
    table: str,
    column: str,
    allowed: tuple[bytes, ...],
    memory_scope: str | None,
    error: str,
) -> None:
    names = [
        "sqlite_schema",
        *(
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' ORDER BY name"
            )
        ),
    ]
    for name in names:
        quoted = _quoted_sqlite_identifier(name)
        cursor = connection.execute(f"SELECT * FROM {quoted}")
        columns = tuple(item[0] for item in cursor.description)
        for row in cursor:
            in_scope = name == table and (
                table != "memory_corpus_revisions"
                or (memory_scope is not None and row[columns.index("scope_key")] == memory_scope)
            )
            for field, item in zip(columns, row, strict=True):
                raw = item.encode("utf-8") if type(item) is str else item
                if type(raw) is not bytes:
                    continue
                for value in forbidden:
                    if value in raw and not (in_scope and field == column and value in allowed):
                        raise FourRoleAcceptanceError(error)


def _quoted_sqlite_identifier(value: object) -> str:
    if type(value) is not str or not value or "\x00" in value:
        raise FourRoleAcceptanceError("SQLite metadata identifier is invalid.")
    return '"' + value.replace('"', '""') + '"'


def assert_all_sqlite_integrity(home: Path) -> int:
    databases = tuple(sorted(home.rglob("*.sqlite3")))
    if not databases:
        raise FourRoleAcceptanceError("No SQLite databases were found for integrity checks.")
    for database in databases:
        try:
            with open_sqlite_read_only(database) as connection:
                integrity = tuple(row[0] for row in connection.execute("PRAGMA integrity_check"))
                foreign_keys = tuple(connection.execute("PRAGMA foreign_key_check"))
        except sqlite3.Error as exc:
            raise FourRoleAcceptanceError("SQLite integrity inspection failed.") from exc
        if integrity != ("ok",) or foreign_keys:
            raise FourRoleAcceptanceError("SQLite integrity or foreign-key checks failed.")
    return len(databases)


__all__ = (
    "assert_all_sqlite_integrity",
    "assert_core_lifecycle_rows",
    "assert_fact_retained",
    "assert_memory_scope_empty",
    "assert_private_content_boundary",
    "inspect_promoted_generation",
)
