"""Owner-aware, metadata-only inspection for a live ADR-123 HTTP Run."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from threading import Lock
from typing import NoReturn
from uuid import RFC_4122, UUID

from branespace.app.services.agent_runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
    SequentialInspectionSnapshot,
    SequentialInspectionStructuralInvalid,
    SequentialInspectionUnavailable,
)
from branespace.app.services.agent_runs.sequential.inspection.sqlite import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
    sequential_inspection_snapshot_from_sqlite_rows,
    validate_sequential_inspection_move_chunk,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agent_run_delegations.inspection import (
    SQLiteSequentialInspectionReader,
    SQLiteSequentialInspectionReadError,
    SQLiteSequentialInspectionRows,
    SQLiteSequentialInspectionStructuralError,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState

_LIVE_INSPECTION_PROBE_GUARD = object()
_LIVE_INSPECTION_CANDIDATE_GUARD = object()
_UNAVAILABLE = "sequential HTTP live inspection identity is unavailable."


class SequentialHttpLiveInspectionProbe:
    """Exact content-free snapshot of one current HTTP worker custody."""

    __slots__ = (
        "_guard",
        "authority_scope",
        "challenge_id",
        "delegation_id",
        "host_generation_id",
        "invocation_id",
        "job_id",
        "live_web_presenter_session_id",
        "pending_computer_approval_id",
        "pending_computer_approval_presenter_session_id",
        "pending_computer_approval_state",
        "pending_computer_approval_worker_generation_id",
        "prior_effect_or_commit_uncertainty_recorded",
        "run_id",
        "worker_generation_id",
    )

    def __init__(
        self,
        *,
        challenge_id: str,
        invocation_id: str,
        job_id: str,
        run_id: str,
        delegation_id: str,
        authority_scope: str,
        host_generation_id: str,
        worker_generation_id: str,
        prior_effect_or_commit_uncertainty_recorded: bool,
        live_web_presenter_session_id: str | None,
        pending_computer_approval_id: str | None,
        pending_computer_approval_state: str | None,
        pending_computer_approval_worker_generation_id: str | None,
        pending_computer_approval_presenter_session_id: str | None,
        _guard: object,
    ) -> None:
        if _guard is not _LIVE_INSPECTION_PROBE_GUARD:
            raise TypeError(_UNAVAILABLE)
        for field_name, value in (
            ("challenge_id", challenge_id),
            ("invocation_id", invocation_id),
            ("job_id", job_id),
            ("run_id", run_id),
            ("delegation_id", delegation_id),
            ("authority_scope", authority_scope),
            ("host_generation_id", host_generation_id),
            ("worker_generation_id", worker_generation_id),
            (
                "prior_effect_or_commit_uncertainty_recorded",
                prior_effect_or_commit_uncertainty_recorded,
            ),
            ("live_web_presenter_session_id", live_web_presenter_session_id),
            ("pending_computer_approval_id", pending_computer_approval_id),
            ("pending_computer_approval_state", pending_computer_approval_state),
            (
                "pending_computer_approval_worker_generation_id",
                pending_computer_approval_worker_generation_id,
            ),
            (
                "pending_computer_approval_presenter_session_id",
                pending_computer_approval_presenter_session_id,
            ),
            ("_guard", _guard),
        ):
            object.__setattr__(self, field_name, value)
        self._revalidate()

    def _revalidate(self) -> SequentialHttpLiveInspectionProbe:
        if self._guard is not _LIVE_INSPECTION_PROBE_GUARD:
            raise TypeError(_UNAVAILABLE)
        for field_name in (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "host_generation_id",
            "worker_generation_id",
        ):
            _canonical_uuid(field_name, getattr(self, field_name))
        _canonical_text("authority_scope", self.authority_scope)
        if type(self.prior_effect_or_commit_uncertainty_recorded) is not bool:
            raise TypeError(_UNAVAILABLE)
        if self.live_web_presenter_session_id is not None:
            _canonical_uuid(
                "live_web_presenter_session_id",
                self.live_web_presenter_session_id,
            )
        pending_values = (
            self.pending_computer_approval_id,
            self.pending_computer_approval_state,
            self.pending_computer_approval_worker_generation_id,
            self.pending_computer_approval_presenter_session_id,
        )
        pending = self.pending_computer_approval_id is not None
        if pending != all(value is not None for value in pending_values):
            raise TypeError(_UNAVAILABLE)
        if pending:
            _canonical_uuid("pending_computer_approval_id", pending_values[0])
            if pending_values[1] not in {"prepared", "approved"}:
                raise TypeError(_UNAVAILABLE)
            _canonical_uuid(
                "pending_computer_approval_worker_generation_id",
                pending_values[2],
            )
            _canonical_uuid(
                "pending_computer_approval_presenter_session_id",
                pending_values[3],
            )
        if (
            self.prior_effect_or_commit_uncertainty_recorded
            and pending
            or pending
            and self.live_web_presenter_session_id != pending_values[3]
            or not pending
            and not self.prior_effect_or_commit_uncertainty_recorded
            and self.live_web_presenter_session_id is not None
        ):
            raise TypeError(_UNAVAILABLE)
        return self

    def _identity(self) -> tuple[object, ...]:
        return (
            self.challenge_id,
            self.invocation_id,
            self.job_id,
            self.run_id,
            self.delegation_id,
            self.authority_scope,
            self.host_generation_id,
            self.worker_generation_id,
            self.prior_effect_or_commit_uncertainty_recorded,
            self.live_web_presenter_session_id,
            self.pending_computer_approval_id,
            self.pending_computer_approval_state,
            self.pending_computer_approval_worker_generation_id,
            self.pending_computer_approval_presenter_session_id,
        )

    def __eq__(self, other: object) -> bool:
        return (
            type(other) is SequentialHttpLiveInspectionProbe
            and self._identity() == other._identity()
        )

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<SequentialHttpLiveInspectionProbe content-free>"

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE)


def _mint_sequential_http_live_inspection_probe(
    *,
    challenge_id: str,
    invocation_id: str,
    job_id: str,
    run_id: str,
    delegation_id: str,
    authority_scope: str,
    host_generation_id: str,
    worker_generation_id: str,
    prior_effect_or_commit_uncertainty_recorded: bool,
    live_web_presenter_session_id: str | None = None,
    pending_computer_approval_id: str | None = None,
    pending_computer_approval_state: str | None = None,
    pending_computer_approval_worker_generation_id: str | None = None,
    pending_computer_approval_presenter_session_id: str | None = None,
) -> SequentialHttpLiveInspectionProbe:
    """Mint one internal snapshot from exact process-local live custody."""

    return SequentialHttpLiveInspectionProbe(
        challenge_id=challenge_id,
        invocation_id=invocation_id,
        job_id=job_id,
        run_id=run_id,
        delegation_id=delegation_id,
        authority_scope=authority_scope,
        host_generation_id=host_generation_id,
        worker_generation_id=worker_generation_id,
        prior_effect_or_commit_uncertainty_recorded=(prior_effect_or_commit_uncertainty_recorded),
        live_web_presenter_session_id=live_web_presenter_session_id,
        pending_computer_approval_id=pending_computer_approval_id,
        pending_computer_approval_state=pending_computer_approval_state,
        pending_computer_approval_worker_generation_id=(
            pending_computer_approval_worker_generation_id
        ),
        pending_computer_approval_presenter_session_id=(
            pending_computer_approval_presenter_session_id
        ),
        _guard=_LIVE_INSPECTION_PROBE_GUARD,
    )


class SQLiteSequentialHttpLiveInspector:
    """Read one candidate for post-read resolution by the exact live slot."""

    __slots__ = ("_reader",)

    def __init__(self, *, app_home: Path) -> None:
        home = resolve_home(app_home)
        self._reader = SQLiteSequentialInspectionReader(
            database_path(home),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        )

    def _read_live_candidate(
        self,
        *,
        probe: SequentialHttpLiveInspectionProbe,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> _SequentialHttpLiveInspectionCandidate:
        if (
            type(probe) is not SequentialHttpLiveInspectionProbe
            or probe._revalidate().job_id != job_id
        ):
            raise TypeError(_UNAVAILABLE)
        coherent = _CoherentInspectionRead(
            reader=self._reader,
            probe=probe,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
        canonical = SequentialAgentRunInspector(
            _CoherentSnapshotView(coherent=coherent, owner_aware=False)
        ).inspect(
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
        live = SequentialAgentRunInspector(
            _CoherentSnapshotView(coherent=coherent, owner_aware=True)
        ).inspect(
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
        return _SequentialHttpLiveInspectionCandidate(
            _guard=_LIVE_INSPECTION_CANDIDATE_GUARD,
            probe=probe,
            canonical=canonical,
            live=live,
        )


class _SequentialHttpLiveInspectionCandidate:
    """One-use live/canonical classification resolved after slot revalidation."""

    __slots__ = ("_canonical", "_live", "_lock", "_probe", "_used")

    def __init__(
        self,
        *,
        _guard: object,
        probe: SequentialHttpLiveInspectionProbe,
        canonical: SequentialAgentRunInspection,
        live: SequentialAgentRunInspection,
    ) -> None:
        if (
            _guard is not _LIVE_INSPECTION_CANDIDATE_GUARD
            or type(probe) is not SequentialHttpLiveInspectionProbe
            or type(canonical) is not SequentialAgentRunInspection
            or type(live) is not SequentialAgentRunInspection
        ):
            raise TypeError(_UNAVAILABLE)
        self._probe = probe._revalidate()
        self._canonical = canonical
        self._live = live
        self._lock = Lock()
        self._used = False

    def _resolve_after_revalidation(
        self,
        current_probe: SequentialHttpLiveInspectionProbe | None,
    ) -> SequentialAgentRunInspection:
        with self._lock:
            if self._used:
                raise TypeError(_UNAVAILABLE)
            self._used = True
        exact_current = None
        if type(current_probe) is SequentialHttpLiveInspectionProbe:
            try:
                exact_current = current_probe._revalidate()
            except Exception:
                exact_current = None
        try:
            captured = self._probe._revalidate()
        except Exception:
            captured = None
        return self._live if captured is not None and exact_current == captured else self._canonical

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE)


class _CoherentInspectionRead:
    __slots__ = (
        "_after_sequence",
        "_error",
        "_job_id",
        "_loaded",
        "_page_limit",
        "_probe",
        "_reader",
        "_rows",
        "_snapshot",
    )

    def __init__(
        self,
        *,
        reader: SQLiteSequentialInspectionReader,
        probe: SequentialHttpLiveInspectionProbe,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> None:
        self._reader = reader
        self._probe = probe
        self._job_id = job_id
        self._after_sequence = after_sequence
        self._page_limit = page_limit
        self._loaded = False
        self._rows: SQLiteSequentialInspectionRows | None = None
        self._snapshot: SequentialInspectionSnapshot | None = None
        self._error: Exception | None = None

    def snapshot(
        self,
        *,
        owner_aware: bool,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot | None:
        if (
            type(owner_aware) is not bool
            or job_id != self._job_id
            or after_sequence != self._after_sequence
            or page_limit != self._page_limit
        ):
            raise SequentialInspectionStructuralInvalid(
                "sequential inspection candidate bounds changed."
            )
        self._load()
        if self._error is not None:
            raise self._error
        snapshot = self._snapshot
        rows = self._rows
        if not owner_aware or snapshot is None or rows is None:
            return snapshot
        if not _probe_matches_coherent_rows(self._probe, rows=rows):
            return snapshot
        return _owner_aware_snapshot(snapshot=snapshot, rows=rows, probe=self._probe)

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            rows = self._reader.read(
                job_id=self._job_id,
                after_sequence=self._after_sequence,
                page_limit=self._page_limit,
                move_chunk_validator=validate_sequential_inspection_move_chunk,
            )
            self._rows = rows
            self._snapshot = (
                None if rows is None else sequential_inspection_snapshot_from_sqlite_rows(rows)
            )
        except SQLiteSequentialInspectionStructuralError as exc:
            self._error = SequentialInspectionStructuralInvalid(
                "sequential inspection rows are contradictory."
            )
            self._error.__cause__ = exc
        except SQLiteSequentialInspectionReadError as exc:
            self._error = SequentialInspectionUnavailable(
                "sequential inspection rows are unavailable."
            )
            self._error.__cause__ = exc
        except (SequentialInspectionStructuralInvalid, SequentialInspectionUnavailable) as exc:
            self._error = exc
        except Exception as exc:
            self._error = SequentialInspectionStructuralInvalid(
                "sequential inspection fact rows are invalid."
            )
            self._error.__cause__ = exc


class _CoherentSnapshotView:
    __slots__ = ("_coherent", "_owner_aware")

    def __init__(self, *, coherent: _CoherentInspectionRead, owner_aware: bool) -> None:
        self._coherent = coherent
        self._owner_aware = owner_aware

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot | None:
        return self._coherent.snapshot(
            owner_aware=self._owner_aware,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )


def _owner_aware_snapshot(
    *,
    snapshot: SequentialInspectionSnapshot,
    rows: SQLiteSequentialInspectionRows,
    probe: SequentialHttpLiveInspectionProbe,
) -> SequentialInspectionSnapshot:
    prior_uncertainty = probe.prior_effect_or_commit_uncertainty_recorded
    return replace(
        snapshot,
        worker_custody_state="active_current",
        pending_computer_approval_id=(
            None if prior_uncertainty else rows.pending_computer_approval_id
        ),
        pending_computer_approval_state=(
            None if prior_uncertainty else rows.pending_computer_approval_state
        ),
        computer_effect_outcome_unknown=(
            snapshot.computer_effect_outcome_unknown if prior_uncertainty else False
        ),
        role_effect_outcome_unknown=(
            snapshot.role_effect_outcome_unknown if prior_uncertainty else False
        ),
        commit_or_readback_unknown=(prior_uncertainty and snapshot.moves.active_move is None),
    )


def _probe_matches_coherent_rows(
    probe: SequentialHttpLiveInspectionProbe,
    *,
    rows: SQLiteSequentialInspectionRows,
) -> bool:
    try:
        probe._revalidate()
        metadata = validate_recorded_sequential_agent_run_job_metadata(rows.job.payload)
    except Exception:
        return False
    scope = rows.delegation.scope
    row_pending_values = (
        rows.pending_computer_approval_id,
        rows.pending_computer_approval_state,
        rows.pending_computer_approval_worker_generation_id,
        rows.pending_computer_approval_presenter_session_id,
    )
    row_pending = rows.pending_computer_approval_id is not None
    if row_pending != all(value is not None for value in row_pending_values):
        return False
    probe_pending_values = (
        probe.pending_computer_approval_id,
        probe.pending_computer_approval_state,
        probe.pending_computer_approval_worker_generation_id,
        probe.pending_computer_approval_presenter_session_id,
    )
    probe_pending = probe.pending_computer_approval_id is not None
    presenter_matches = (
        not row_pending
        if probe.prior_effect_or_commit_uncertainty_recorded
        and probe.live_web_presenter_session_id is None
        else (
            not row_pending
            or (
                rows.pending_computer_approval_worker_generation_id == probe.worker_generation_id
                and rows.pending_computer_approval_presenter_session_id
                == probe.live_web_presenter_session_id
            )
        )
        if probe.prior_effect_or_commit_uncertainty_recorded
        else row_pending == probe_pending
        and (not row_pending or row_pending_values == probe_pending_values)
    )
    return (
        rows.job.state is JobState.RUNNING
        and rows.run.state is RunState.RUNNING
        and rows.delegation.state is not SequentialRunDelegationState.CLOSED
        and rows.job.id == probe.job_id
        and rows.run.job_id == probe.job_id
        and rows.run.id == probe.run_id
        and rows.delegation.delegation_id == probe.delegation_id
        and scope.challenge_id == probe.challenge_id
        and scope.invocation_id == probe.invocation_id
        and scope.job_id == probe.job_id
        and scope.run_id == probe.run_id
        and scope.payload["command_origin"] == "local.http"
        and scope.payload["authority_scope"] == probe.authority_scope
        and metadata["initiator"]["command_origin"] == "local.http"
        and metadata["invocation_id"] == probe.invocation_id
        and metadata["delegation_id"] == probe.delegation_id
        and metadata["binding"]["host_generation_id"] == probe.host_generation_id
        and presenter_matches
    )


def _canonical_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} is unavailable.")
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError(f"{field_name} is unavailable.") from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(f"{field_name} is unavailable.")
    return value


def _canonical_text(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} is unavailable.")
    return value


__all__: tuple[str, ...] = ()
