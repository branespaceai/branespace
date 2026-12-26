from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.memory.revectorization_primitives import MEMORY_REVECTORIZE_JOB_TYPE
from tests.support.memory.revectorization.authorization import _AuthorizationParts, _digest
from tests.support.memory.revectorization.authorization import _parts as _authorization_parts

if TYPE_CHECKING:
    from branespace.kernel.domain.extensions.runtime import Job, JobState


NOW = "2026-07-18T09:00:00Z"


@dataclass(frozen=True)
class _Parts(_AuthorizationParts):
    """Keep acquisition fixtures distinct from storage authorization fixtures."""


def _parts(*, source_vector_space_digest: str = _digest("4")) -> _Parts:
    parts = _authorization_parts(default_source_vector_space_digest=source_vector_space_digest)
    return _Parts(binding=parts.binding, scope=parts.scope, metadata=parts.metadata)


@contextmanager
def _job_transaction(home: Path):
    from branespace.data_layer.sqlite.database.manager import (
        connect_existing_database,
        database_path,
    )
    from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
    from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
    from branespace.kernel.services.extensions.runtime.service import RuntimeService

    with closing(connect_existing_database(database_path(home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        runtime = RuntimeService(
            runtime=SQLiteRuntimeStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            yield connection, runtime, scope


def _create_job_authorization(
    home: Path, *, parts: _Parts | None = None, persist_authorization: bool = True
) -> tuple[_Parts, Job, MemoryRevectorizeJobAuthorization]:
    from branespace.data_layer.sqlite.memory.revectorizations import (
        SQLiteMemoryRevectorizeJobAuthorizationStore,
    )

    parts = _parts() if parts is None else parts
    with _job_transaction(home) as (connection, runtime, scope):
        job = runtime.create_job_in_current_transaction(
            scope=scope,
            job_type=MEMORY_REVECTORIZE_JOB_TYPE,
            payload=parts.metadata.payload,
            actor_id=None,
        )
        authorization = parts.authorization(job_id=job.id)
        if persist_authorization:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).create(
                authorization=authorization, now=NOW
            )
    return parts, job, authorization


def _make_terminal_state(
    home: Path,
    *,
    job: Job,
    authorization: MemoryRevectorizeJobAuthorization,
    terminal_state: JobState,
) -> None:
    from branespace.data_layer.sqlite.memory.revectorizations import (
        SQLiteMemoryRevectorizeJobAuthorizationStore,
    )
    from branespace.kernel.domain.extensions.runtime import JobState

    with _job_transaction(home) as (connection, runtime, scope):
        SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
            job_id=job.id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            expected_acquisition_generation=0,
            state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
            now=NOW,
        )
        if terminal_state is not JobState.CANCELLED:
            runtime.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id=None
            )
        runtime.transition_job_in_current_transaction(
            scope=scope, job_id=job.id, state=terminal_state, actor_id=None
        )


def _install_sealed_settings(connection) -> None:
    from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
        SQLitePluginSettingsStore,
    )

    SQLitePluginSettingsStore(connection).upsert(
        plugin_id="ai.branespace.memory.fixture",
        plugin_version="1.0.0",
        manifest_digest=_digest("1"),
        revision="settings-revision-7",
        settings={},
    )
