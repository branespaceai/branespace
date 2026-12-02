"""Exact selected-v2 local.http foreground hooks and live-control publication."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalOwnerIdentity,
    SequentialComputerOperationApprovalUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
    SequentialWebComputerOperationApprovalPresenter,
    build_sequential_web_computer_operation_approval_presenter,
)
from branespace.app.services.agents.runs.sequential.construction.production.thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _SequentialPreparedExecution,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataClassifier,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _ProductionSequentialHttpLiveRunControl,
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)

_HOOKS_GUARD = object()
_UNAVAILABLE = "selected v2 local.http live-control hooks are unavailable."


class _LocalHttpResponseConstructionLiveControlHooks:
    """One exact HTTP coordinator-hook pair with retryable terminal close."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_classifier",
        "_identity",
        "_live_publication",
        "_lock",
        "_presenter",
        "_presenter_attempted",
        "_settlement",
        "_state",
        "_thread_guard",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        authority_scope: str,
        identity: SequentialHttpConsumedRunIdentity,
        classifier: SequentialHttpDurableMetadataClassifier,
        settlement: _TerminalSettlement,
        live_publication: SequentialHttpLiveControlPublication,
    ) -> None:
        if (
            _guard is not _HOOKS_GUARD
            or not isinstance(app_home, Path)
            or type(authority_scope) is not str
            or not authority_scope
            or type(identity) is not SequentialHttpConsumedRunIdentity
            or not all(
                callable(getattr(classifier, name, None))
                for name in ("classify_start", "classify_cancellation")
            )
            or type(settlement) is not _TerminalSettlement
            or type(live_publication) is not SequentialHttpLiveControlPublication
        ):
            del _guard, app_home, authority_scope, identity
            del classifier, settlement, live_publication
            raise TypeError(_UNAVAILABLE) from None
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )
        self._app_home = app_home
        self._authority_scope = authority_scope
        self._identity = identity
        self._classifier = classifier
        self._settlement = settlement
        self._live_publication = live_publication
        self._presenter = None
        self._presenter_attempted = False
        self._state = "open"

    def approval_presenter_factory(
        self,
        prepared: _SequentialPreparedExecution,
        approval_identity: SequentialComputerOperationApprovalOwnerIdentity,
    ) -> SequentialWebComputerOperationApprovalPresenter | None:
        self._thread_guard.require_current()
        presenter = None
        with self._lock:
            self._thread_guard.require_current()
            if self._state != "open" or self._presenter_attempted:
                raise RuntimeError(_UNAVAILABLE) from None
            self._presenter_attempted = True
        try:
            presenter = build_sequential_web_computer_operation_approval_presenter(
                challenge_id=self._identity.challenge_id,
                identity=approval_identity,
                computer=prepared.computer,
                computer_plan=prepared.computer_plan,
            )
        except SequentialComputerOperationApprovalUnavailable:
            presenter = None
        with self._lock:
            self._thread_guard.require_current()
            if self._state != "open" or self._presenter is not None:
                if presenter is not None:
                    with suppress(BaseException):
                        presenter.close()
                raise RuntimeError(_UNAVAILABLE) from None
            self._presenter = presenter
        return presenter

    def live_control_ready(self, control: object, selected_presenter: object) -> None:
        self._thread_guard.require_current()
        with self._lock:
            self._thread_guard.require_current()
            presenter = self._presenter
            if (
                self._state != "open"
                or type(control) is not _SequentialAgentRunLiveCancellationControl
                or selected_presenter is not presenter
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            composite = _ProductionSequentialHttpLiveRunControl(
                app_home=self._app_home,
                verified_authority_scope=self._authority_scope,
                identity=self._identity,
                control=control,
                presenter=presenter,
                metadata_classifier=self._classifier,
                settlement=self._settlement,
            )
            self._live_publication.publish(composite)
            self._live_publication = None
            self._state = "published"

    def close(self) -> None:
        self._thread_guard.require_current()
        with self._lock:
            self._thread_guard.require_current()
            if self._state == "closed":
                return
            presenter = self._presenter
        if presenter is not None:
            presenter.close()
        with self._lock:
            self._thread_guard.require_current()
            if self._presenter is presenter:
                self._presenter = None
            self._presenter_attempted = True
            self._live_publication = None
            self._classifier = None
            self._identity = None
            self._settlement = None
            self._app_home = None
            self._authority_scope = None
            self._state = "closed"

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.http live-control hooks material=redacted>"


def _open_local_http_response_construction_live_control_hooks(
    *,
    app_home: Path,
    authority_scope: str,
    identity: SequentialHttpConsumedRunIdentity,
    classifier: SequentialHttpDurableMetadataClassifier,
    settlement: _TerminalSettlement,
    live_publication: SequentialHttpLiveControlPublication,
) -> _LocalHttpResponseConstructionLiveControlHooks:
    return _LocalHttpResponseConstructionLiveControlHooks(
        _guard=_HOOKS_GUARD,
        app_home=app_home,
        authority_scope=authority_scope,
        identity=identity,
        classifier=classifier,
        settlement=settlement,
        live_publication=live_publication,
    )


__all__: tuple[str, ...] = ()
