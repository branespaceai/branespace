from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import RLock
from typing import Any, Self

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryAuthorityRead,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.participant_facts import (
    FULL_READ_REQUIRED,
    inspect_database_facet,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    revalidate_prepared_memory_observe_participant,
    revalidate_prepared_memory_recall_participant,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseOperation,
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.app.services.memory.provider_databases.generation_fences import (
    _acquire_memory_active_generation_scope_writer_fence,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_provider_database,
    _PreparedMemoryProviderDatabase,
    _revalidate_prepared_memory_provider_database,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseMode,
    revalidate_memory_provider_database_binding,
)

_MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON = "Memory operation database facet unavailable."


class _MemoryOperationDatabaseFacetUnavailable(RuntimeError):
    """Fixed internal failure for the Memory-to-database facet bridge."""


class _MemoryRecallDatabaseEvidenceState(StrEnum):
    """Closed recall interpretation of one frozen private-database operation."""

    READY = "ready"
    OUTCOME_UNKNOWN = "outcome_unknown"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallDatabaseEvidence:
    """Content-free recall evidence with a count only for proven reads."""

    state: _MemoryRecallDatabaseEvidenceState
    session_count: int | None = None

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _MemoryRecallDatabaseEvidenceState
            or (
                self.state is _MemoryRecallDatabaseEvidenceState.READY
                and (type(self.session_count) is not int or self.session_count < 0)
            )
            or (
                self.state is not _MemoryRecallDatabaseEvidenceState.READY
                and self.session_count is not None
            )
        ):
            raise ValueError(_MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory recall database evidence>"


class _MemoryObserveDatabaseEvidenceState(StrEnum):
    """Closed observe interpretation of one frozen private-database operation."""

    READY = "ready"
    OUTCOME_UNKNOWN = "outcome_unknown"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveDatabaseEvidence:
    """Content-free observe evidence with a count only for proven commits."""

    state: _MemoryObserveDatabaseEvidenceState
    committed_session_count: int | None = None

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _MemoryObserveDatabaseEvidenceState
            or (
                self.state is _MemoryObserveDatabaseEvidenceState.READY
                and (
                    type(self.committed_session_count) is not int
                    or self.committed_session_count < 1
                )
            )
            or (
                self.state is not _MemoryObserveDatabaseEvidenceState.READY
                and self.committed_session_count is not None
            )
        ):
            raise ValueError(_MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory observe database evidence>"


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedMemoryOperationDatabaseFacet:
    """Ephemeral, host-only bridge from one current Memory binding to Task 7."""

    _participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant = field(
        repr=False,
        compare=False,
    )
    _provider_database: _PreparedMemoryProviderDatabase = field(
        repr=False,
        compare=False,
    )
    _app_home: Path = field(repr=False, compare=False)
    _plugin_source_roots: tuple[Path, ...] = field(repr=False, compare=False)
    _mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)
    _input_owner: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        _validate_prepared_database_facet(
            self,
        )

    def __repr__(self) -> str:
        return "<prepared Memory operation database facet>"


class _MemoryOperationDatabaseContext:
    """The only database surface exposed by this private bridge operation."""

    __slots__ = ("__invoke",)

    def __init__(self, invoke: Callable[[Callable[[Any], Any]], Any]) -> None:
        self.__invoke = invoke

    def with_transaction(self, work: Callable[[Any], Any]) -> Any:
        return self.__invoke(work)

    def _revoke(self) -> None:
        self.__invoke = _revoked_database_work

    def __repr__(self) -> str:
        return "<Memory operation database context>"


class _MemoryOperationDatabaseFacetOperation:
    """Host-owned lifetime joining current Memory evidence to one Task 7 operation."""

    __slots__ = (
        "_closed",
        "_corpus_binding",
        "_entered",
        "_lock",
        "_participant",
        "_prepared",
        "_provider_context",
        "_snapshot",
        "_task_7_operation",
    )

    def __init__(self, prepared: _PreparedMemoryOperationDatabaseFacet, *, corpus_binding) -> None:
        self._closed = False
        self._corpus_binding = corpus_binding
        self._entered = False
        self._lock = RLock()
        self._participant: (
            PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant | None
        ) = None
        self._prepared = prepared
        self._provider_context: _MemoryOperationDatabaseContext | None = None
        self._snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
        self._task_7_operation: MemoryProviderDatabaseOperation | None = None

    @property
    def participant(
        self,
    ) -> PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant:
        with self._lock:
            participant = self._participant
            if not self._entered or self._closed or participant is None:
                raise _database_facet_unavailable() from None
            return participant

    @property
    def provider_context(self) -> _MemoryOperationDatabaseContext:
        with self._lock:
            context = self._provider_context
            if not self._entered or self._closed or context is None:
                raise _database_facet_unavailable() from None
            return context

    @property
    def snapshot(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        with self._lock:
            return _validate_operation_snapshot(
                self._snapshot,
                required=self._closed and self._task_7_operation is not None,
            )

    def __enter__(self) -> Self:
        with self._lock:
            if self._entered or self._closed:
                raise _database_facet_unavailable() from None
            self._entered = True

        task_7_operation: MemoryProviderDatabaseOperation | None = None
        try:
            current = _revalidate_database_facet_participant(self._prepared)
            self._corpus_binding.require_participant(current)
            task_7_operation = _open_memory_provider_database(
                self._prepared._provider_database, corpus_binding=self._corpus_binding
            )
            task_7_operation.__enter__()
            task_7_context = task_7_operation.provider_context
            context: _MemoryOperationDatabaseContext

            def invoke(work: Callable[[Any], Any]) -> Any:
                return self._invoke_transaction(
                    context=context,
                    task_7_context=task_7_context,
                    work=work,
                )

            context = _MemoryOperationDatabaseContext(invoke)
            with self._lock:
                if self._closed:
                    raise ValueError
                self._participant = current
                self._provider_context = context
                self._task_7_operation = task_7_operation
        except Exception:
            _interrupt_task_7_no_raise(task_7_operation)
            with self._lock:
                self._closed = True
            raise _database_facet_unavailable() from None
        except BaseException:
            _interrupt_task_7_no_raise(task_7_operation)
            with self._lock:
                self._closed = True
            raise
        return self

    def freeze_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        return self._close(interrupt=False)

    def interrupt_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        return self._close(interrupt=True)

    def _close(
        self,
        *,
        interrupt: bool,
    ) -> MemoryProviderDatabaseOperationSnapshot | None:
        with self._lock:
            if self._closed:
                return _validate_operation_snapshot(
                    self._snapshot,
                    required=self._task_7_operation is not None,
                )
            self._closed = True
            context = self._provider_context
            task_7_operation = self._task_7_operation
        if context is not None:
            context._revoke()
        snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
        try:
            if task_7_operation is not None:
                snapshot = (
                    task_7_operation.interrupt_and_revoke()
                    if interrupt
                    else task_7_operation.freeze_and_revoke()
                )
                _validate_operation_snapshot(snapshot, required=True)
        except Exception:
            _revoke_task_7_after_close_failure_no_raise(
                task_7_operation,
                interrupted=interrupt,
            )
            raise _database_facet_unavailable() from None
        except BaseException:
            _revoke_task_7_after_close_failure_no_raise(
                task_7_operation,
                interrupted=interrupt,
            )
            raise
        with self._lock:
            self._snapshot = snapshot
            return _validate_operation_snapshot(
                self._snapshot,
                required=task_7_operation is not None,
            )

    def _invoke_transaction(
        self,
        *,
        context: _MemoryOperationDatabaseContext,
        task_7_context: Any,
        work: Callable[[Any], Any],
    ) -> Any:
        generation_fence = None
        with self._lock:
            if not self._entered or self._closed or context is not self._provider_context:
                raise _database_facet_unavailable() from None
            sealed = self._prepared._participant
        try:
            if type(sealed) is PreparedMemoryObserveParticipant:
                generation_fence = _acquire_memory_active_generation_scope_writer_fence(
                    app_home=self._prepared._app_home,
                    provider_plugin_id=sealed.provider.provider_plugin_id,
                    memory_scope_id=sealed.selection.memory_scope.memory_scope_id,
                )
            current = _revalidate_database_facet_participant(self._prepared)
            with self._lock:
                if self._closed:
                    raise _database_facet_unavailable() from None
                self._participant = current
            return task_7_context.with_transaction(work)
        except Exception:
            self._interrupt_no_raise()
            raise _database_facet_unavailable() from None
        except BaseException:
            self._interrupt_no_raise()
            raise
        finally:
            if generation_fence is not None:
                with suppress(BaseException):
                    generation_fence.release()

    def _interrupt_no_raise(self) -> None:
        try:
            self.interrupt_and_revoke()
        except BaseException:
            return

    def __exit__(self, *_exc_info: object) -> None:
        self.freeze_and_revoke()

    def __repr__(self) -> str:
        return "<Memory operation database facet operation>"


def _prepare_memory_observe_database_facet(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    input_owner=None,
) -> _PreparedMemoryOperationDatabaseFacet:
    """Prepare one write-mode facet from a current sealed observe participant."""

    return _prepare_memory_operation_database_facet(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
        participant_type=PreparedMemoryObserveParticipant,
        input_owner=input_owner,
    )


def _prepare_memory_recall_database_facet(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    input_owner=None,
) -> _PreparedMemoryOperationDatabaseFacet:
    """Prepare one read-mode facet from a current sealed recall participant."""

    return _prepare_memory_operation_database_facet(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
        participant_type=PreparedMemoryRecallParticipant,
        input_owner=input_owner,
    )


def _open_memory_operation_database_facet(
    prepared: _PreparedMemoryOperationDatabaseFacet,
    *,
    corpus_binding,
) -> _MemoryOperationDatabaseFacetOperation:
    """Create an unentered, revalidating operation immediately before provider use."""

    try:
        if type(prepared) is not _PreparedMemoryOperationDatabaseFacet:
            raise ValueError
        _validate_prepared_database_facet(prepared)
        return _MemoryOperationDatabaseFacetOperation(prepared, corpus_binding=corpus_binding)
    except Exception:
        raise _database_facet_unavailable() from None


def _prepare_memory_operation_database_facet(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    participant_type: type[PreparedMemoryObserveParticipant]
    | type[PreparedMemoryRecallParticipant],
    input_owner=None,
) -> _PreparedMemoryOperationDatabaseFacet:
    prepared: _PreparedMemoryOperationDatabaseFacet | None = None
    try:
        app_home = resolve_home(home)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        source_roots = _snapshot_source_roots(plugin_source_roots)
        if not mounted_runtime._matches_host_identity(
            app_home=app_home,
            source_roots=source_roots,
        ):
            raise ValueError
        provider_database = None

        def read_provider_database(session):
            nonlocal provider_database
            provider_database = _prepare_memory_provider_database(
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                provider_id=participant.binding.provider_id,
                capability_name=participant.binding.capability_name,
                operation_binding_digest=participant.binding.digest,
                storage_session=session,
            )

        if input_owner is not None:
            from branespace.app.services.memory.operation_coordination.plans.participant_read import (
                _MemoryParticipantRead,
            )

            if (
                type(input_owner) is not _MemoryParticipantRead
                or type(participant) is not participant_type
            ):
                raise ValueError
            input_owner.require_match(
                participant,
                home=app_home,
                roots=source_roots,
                runtime=mounted_runtime.loading_result,
            )
            provider_database = inspect_database_facet(input_owner, mounted_runtime=mounted_runtime)
            if provider_database is FULL_READ_REQUIRED:
                with input_owner.acquire() as (session, state):
                    if state is not None:
                        raise ValueError
                    read_provider_database(session)
            current = participant
        elif participant_type is PreparedMemoryObserveParticipant:
            if type(participant) is not PreparedMemoryObserveParticipant:
                raise ValueError
            current = revalidate_prepared_memory_observe_participant(
                home=app_home,
                plugin_source_roots=source_roots,
                runtime_snapshot=mounted_runtime.loading_result,
                prepared=participant,
                _read_current_facts=read_provider_database,
            )
        elif participant_type is PreparedMemoryRecallParticipant:
            if type(participant) is not PreparedMemoryRecallParticipant:
                raise ValueError
            current = revalidate_prepared_memory_recall_participant(
                home=app_home,
                plugin_source_roots=source_roots,
                runtime_snapshot=mounted_runtime.loading_result,
                prepared=participant,
                _read_current_facts=read_provider_database,
            )
        else:
            raise ValueError

        if provider_database is None:
            raise ValueError
        prepared = _PreparedMemoryOperationDatabaseFacet(
            _participant=current,
            _provider_database=provider_database,
            _app_home=app_home,
            _plugin_source_roots=source_roots,
            _mounted_runtime=mounted_runtime,
            _input_owner=input_owner,
        )
    except Exception:
        pass
    if prepared is None:
        raise _database_facet_unavailable() from None
    return prepared


def _validate_prepared_database_facet(
    prepared: _PreparedMemoryOperationDatabaseFacet,
) -> None:
    if (
        type(prepared) is not _PreparedMemoryOperationDatabaseFacet
        or not isinstance(prepared._app_home, Path)
        or resolve_home(prepared._app_home) != prepared._app_home
        or type(prepared._plugin_source_roots) is not tuple
        or _snapshot_source_roots(prepared._plugin_source_roots) != prepared._plugin_source_roots
        or type(prepared._mounted_runtime) is not MountedPluginRuntime
        or not prepared._mounted_runtime._matches_host_identity(
            app_home=prepared._app_home,
            source_roots=prepared._plugin_source_roots,
        )
        or type(prepared._provider_database) is not _PreparedMemoryProviderDatabase
        or prepared._provider_database._app_home != prepared._app_home
        or prepared._provider_database._plugin_source_roots != prepared._plugin_source_roots
        or prepared._provider_database._mounted_runtime is not prepared._mounted_runtime
    ):
        raise ValueError
    _validate_database_facet_link(
        participant=prepared._participant,
        provider_database=prepared._provider_database,
    )
    if prepared._input_owner is not None:
        from branespace.app.services.memory.operation_coordination.plans.participant_read import (
            _MemoryParticipantRead,
        )

        if type(prepared._input_owner) is not _MemoryParticipantRead:
            raise ValueError
        prepared._input_owner.require_match(
            prepared._participant,
            home=prepared._app_home,
            roots=prepared._plugin_source_roots,
            runtime=prepared._mounted_runtime.loading_result,
        )


def _revalidate_database_facet_participant(
    prepared: _PreparedMemoryOperationDatabaseFacet,
) -> PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant:
    _validate_prepared_database_facet(prepared)
    if prepared._input_owner is not None:
        current = inspect_database_facet(
            prepared._input_owner,
            mounted_runtime=prepared._mounted_runtime,
            prepared=prepared._provider_database,
        )
        if current is FULL_READ_REQUIRED:
            with prepared._input_owner.acquire() as (session, state):
                if state is not None:
                    raise _database_facet_unavailable()
                _revalidate_prepared_memory_provider_database(
                    prepared._provider_database, storage_session=session
                )
        return prepared._participant
    authority = _MemoryAuthorityRead(
        app_home=prepared._app_home,
        runtime_snapshot=prepared._mounted_runtime.loading_result,
        participant=prepared._participant,
    )

    def before_read(session):
        _revalidate_prepared_memory_provider_database(
            prepared._provider_database, storage_session=session
        )

    if type(prepared._participant) is PreparedMemoryObserveParticipant:
        current = revalidate_prepared_memory_observe_participant(
            home=prepared._app_home,
            plugin_source_roots=prepared._plugin_source_roots,
            runtime_snapshot=prepared._mounted_runtime.loading_result,
            prepared=prepared._participant,
            _before_current_facts=before_read,
            _read_current_facts=authority.acquire,
        )
    elif type(prepared._participant) is PreparedMemoryRecallParticipant:
        current = revalidate_prepared_memory_recall_participant(
            home=prepared._app_home,
            plugin_source_roots=prepared._plugin_source_roots,
            runtime_snapshot=prepared._mounted_runtime.loading_result,
            prepared=prepared._participant,
            _before_current_facts=before_read,
            _read_current_facts=authority.acquire,
        )
    else:
        raise ValueError
    _validate_database_facet_link(
        participant=current,
        provider_database=prepared._provider_database,
    )
    if authority.inspect(current) is not _MemoryOperationAuthorityInspectionState.READY:
        raise _database_facet_unavailable()
    return current


def _validate_database_facet_link(
    *,
    participant: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    provider_database: _PreparedMemoryProviderDatabase,
) -> None:
    if type(participant) is PreparedMemoryObserveParticipant:
        capability_name = MEMORY_OBSERVE_CAPABILITY_NAME
        mode = MemoryProviderDatabaseMode.WRITE
    elif type(participant) is PreparedMemoryRecallParticipant:
        capability_name = MEMORY_RECALL_CAPABILITY_NAME
        mode = MemoryProviderDatabaseMode.READ
    else:
        raise ValueError
    if type(provider_database) is not _PreparedMemoryProviderDatabase:
        raise ValueError

    database_binding = provider_database.binding
    if type(database_binding) is not MemoryProviderDatabaseBinding:
        raise ValueError
    revalidate_memory_provider_database_binding(database_binding)

    memory_binding = participant.binding
    provider = memory_binding.payload["provider"]
    contract = memory_binding.payload["contract"]
    if (
        memory_binding.capability_name != capability_name
        or memory_binding.provider_id != participant.provider.provider_id
        or memory_binding.provider_plugin_id != participant.provider.provider_plugin_id
        or memory_binding.payload["provider_database_facet_id"] != MEMORY_PROVIDER_DATABASE_FACET_ID
        or provider["activated_manifest_digest"] != participant.provider_activation.manifest_digest
        or provider["runtime_artifact_revision"]
        != participant.provider_activation.runtime_artifact_revision
        or contract["steward_plugin_id"] != participant.provider_contract.steward_plugin_id
        or contract["contract_id"] != participant.provider_contract.contract_id
        or contract["contract_digest"] != participant.provider_contract.contract_digest
        or database_binding.facet_id != MEMORY_PROVIDER_DATABASE_FACET_ID
        or database_binding.provider_id != memory_binding.provider_id
        or database_binding.provider_plugin_id != memory_binding.provider_plugin_id
        or database_binding.capability_name != capability_name
        or database_binding.contract_steward_plugin_id != contract["steward_plugin_id"]
        or database_binding.contract_id != contract["contract_id"]
        or database_binding.contract_digest != contract["contract_digest"]
        or database_binding.activated_manifest_digest
        != participant.provider_activation.manifest_digest
        or database_binding.runtime_artifact_revision
        != participant.provider_activation.runtime_artifact_revision
        or database_binding.operation_binding_digest != memory_binding.digest
        or database_binding.mode is not mode
    ):
        raise ValueError


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError
    roots = tuple(Path(root).expanduser() for root in source_roots)
    if any(not root.is_dir() for root in roots):
        raise ValueError
    return roots


def _interrupt_task_7_no_raise(
    operation: MemoryProviderDatabaseOperation | None,
) -> None:
    if operation is None:
        return
    try:
        operation.interrupt_and_revoke()
    except BaseException:
        return


def _revoke_task_7_after_close_failure_no_raise(
    operation: MemoryProviderDatabaseOperation | None,
    *,
    interrupted: bool,
) -> None:
    if operation is None:
        return
    try:
        if interrupted:
            operation.freeze_and_revoke()
        else:
            operation.interrupt_and_revoke()
    except BaseException:
        return


def _validate_operation_snapshot(
    snapshot: MemoryProviderDatabaseOperationSnapshot | None,
    *,
    required: bool = False,
) -> MemoryProviderDatabaseOperationSnapshot | None:
    if (snapshot is None and required) or (
        snapshot is not None and type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
    ):
        raise _database_facet_unavailable() from None
    return snapshot


def _classify_memory_recall_database_snapshot(
    snapshot: object,
) -> _MemoryRecallDatabaseEvidence:
    """Collapse the Task 7 snapshot into recall-only, metadata-only evidence."""

    try:
        if type(snapshot) is not MemoryProviderDatabaseOperationSnapshot:
            raise ValueError
        MemoryProviderDatabaseOperationSnapshot.__post_init__(snapshot)
        for session in snapshot.sessions:
            MemoryProviderDatabaseSessionSnapshot.__post_init__(session)
    except Exception:
        return _MemoryRecallDatabaseEvidence(
            state=_MemoryRecallDatabaseEvidenceState.UNAVAILABLE,
        )

    if any(
        session.outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
        or not session.cleanup_confirmed
        for session in snapshot.sessions
    ):
        return _MemoryRecallDatabaseEvidence(
            state=_MemoryRecallDatabaseEvidenceState.OUTCOME_UNKNOWN,
        )
    if all(
        session.mode is MemoryProviderDatabaseSessionMode.READ
        and session.outcome is MemoryProviderDatabaseSessionOutcome.KNOWN_READ
        for session in snapshot.sessions
    ):
        return _MemoryRecallDatabaseEvidence(
            state=_MemoryRecallDatabaseEvidenceState.READY,
            session_count=len(snapshot.sessions),
        )
    return _MemoryRecallDatabaseEvidence(
        state=_MemoryRecallDatabaseEvidenceState.UNAVAILABLE,
    )


def _classify_memory_observe_database_snapshot(
    snapshot: object,
) -> _MemoryObserveDatabaseEvidence:
    """Collapse the Task 7 snapshot into observe-only, metadata-only evidence."""

    try:
        if type(snapshot) is not MemoryProviderDatabaseOperationSnapshot:
            raise ValueError
        MemoryProviderDatabaseOperationSnapshot.__post_init__(snapshot)
        for session in snapshot.sessions:
            MemoryProviderDatabaseSessionSnapshot.__post_init__(session)
    except Exception:
        return _MemoryObserveDatabaseEvidence(
            state=_MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
        )

    outcomes = tuple(session.outcome for session in snapshot.sessions)
    if any(
        outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN for outcome in outcomes
    ) or any(not session.cleanup_confirmed for session in snapshot.sessions):
        return _MemoryObserveDatabaseEvidence(
            state=_MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
        )
    committed_count = sum(
        outcome is MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED for outcome in outcomes
    )
    if any(
        session.mode is not MemoryProviderDatabaseSessionMode.WRITE for session in snapshot.sessions
    ):
        return _MemoryObserveDatabaseEvidence(
            state=(
                _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN
                if committed_count > 0
                else _MemoryObserveDatabaseEvidenceState.UNAVAILABLE
            ),
        )
    if committed_count == len(outcomes) and committed_count > 0:
        return _MemoryObserveDatabaseEvidence(
            state=_MemoryObserveDatabaseEvidenceState.READY,
            committed_session_count=committed_count,
        )
    if committed_count > 0:
        return _MemoryObserveDatabaseEvidence(
            state=_MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
        )
    return _MemoryObserveDatabaseEvidence(
        state=_MemoryObserveDatabaseEvidenceState.UNAVAILABLE,
    )


def _revoked_database_work(_work: Callable[[Any], Any]) -> Any:
    raise _database_facet_unavailable() from None


def _database_facet_unavailable() -> _MemoryOperationDatabaseFacetUnavailable:
    return _MemoryOperationDatabaseFacetUnavailable(
        _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON
    )


__all__: tuple[str, ...] = ()
