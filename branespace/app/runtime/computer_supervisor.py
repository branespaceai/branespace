"""Dedicated clean-exec supervisor for one exact computer provider artifact.

This is private host composition.  Its wire identities, worker generations,
process handles, and proxies are deliberately neither Kernel contracts nor
durable facts.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, NoReturn, final
from uuid import uuid4

from branespace.app.runtime import computer_supervisor_process as _process
from branespace.app.runtime.computer_supervisor_close_evidence import (
    _ComputerProviderSupervisorManagerCloseEvidence,
    _mint_computer_provider_supervisor_manager_close_evidence,
)
from branespace.app.runtime.computer_supervisor_process import (
    _CURRENT_PROCESS_ID,
    COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS,
    _bounded_reap_exact_custody_group,
    _bounded_reap_exact_process,
    _bounded_spawn_and_adopt_exact_process,
    _ExactChildCustody,
    _force_reap_exact_custody_group,
    _force_reap_exact_process,
    _manager_close_timeout_seconds,
    _unique_exact_custodies,
)
from branespace.app.runtime.computer_supervisor_protocol import (
    _ComputerSupervisorLaunchSpecification,
    _handshake_identity_for_specification,
    _launch_ownership_identity,
    _receive_ready,
    _require_absolute_app_home,
    _require_canonical_uuid,
    _seal_launch_specification,
    _send_launch,
)
from branespace.app.runtime.computer_supervisor_proxy import (
    ComputerProviderSupervisorLease,
    ComputerProviderSupervisorOutcomeUnknownError,  # noqa: F401
    ComputerProviderSupervisorProxy,
    ComputerProviderSupervisorUnavailableError,
    _bounded_reap_exact_proxy_group,
    _ComputerSupervisorInFlightLaunchControl,
    _force_reap_exact_proxy_group,
    _new_launching_supervisor_proxy,
    _unique_exact_proxies,
)
from branespace.app.runtime.computer_supervisor_recipe import (
    ComputerSupervisorLaunchRecipe,
)
from branespace.app.runtime.computer_supervisor_wire import (
    _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    _ComputerSupervisorHandshakeIdentity,
    _receive_computer_supervisor_handshake,
    _require_expected_computer_supervisor_handshake,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceMountedSeal,
)

__all__: tuple[str, ...] = ()


_WORKER_MODULE = "branespace.app.runtime.computer_supervisor_worker"


@final
class ComputerProviderSupervisorManager:
    """Own exact clean-exec workers and recognize only their proxy objects."""

    __slots__ = (
        "_app_home",
        "_close_complete",
        "_close_cycle_complete",
        "_close_evidence",
        "_close_in_progress",
        "_close_owner_thread",
        "_close_seal",
        "_closed",
        "_creator_pid",
        "_inflight_launches",
        "_leases",
        "_lock",
        "_proxies",
    )

    def __init__(self, *, app_home: Path) -> None:
        object.__setattr__(self, "_app_home", _require_absolute_app_home(app_home))
        object.__setattr__(self, "_close_complete", threading.Event())
        close_cycle_complete = threading.Event()
        close_cycle_complete.set()
        object.__setattr__(self, "_close_cycle_complete", close_cycle_complete)
        object.__setattr__(self, "_close_evidence", None)
        object.__setattr__(self, "_close_in_progress", False)
        object.__setattr__(self, "_close_owner_thread", None)
        object.__setattr__(self, "_close_seal", object())
        object.__setattr__(self, "_closed", False)
        object.__setattr__(self, "_creator_pid", _CURRENT_PROCESS_ID())
        object.__setattr__(self, "_inflight_launches", {})
        object.__setattr__(self, "_leases", {})
        object.__setattr__(self, "_lock", threading.RLock())
        object.__setattr__(self, "_proxies", {})

    def launch(
        self,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: ComputerResourceMountedSeal,
        binding: ComputerExecutionBinding,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> ComputerProviderSupervisorProxy:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise ComputerProviderSupervisorUnavailableError from None
        try:
            specification = _seal_launch_specification(
                app_home=self._app_home,
                recipe=recipe,
                mounted_resource=mounted_resource,
                binding=binding,
                declaration=declaration,
                launch_nonce=str(uuid4()),
            )
        except BaseException:
            raise ComputerProviderSupervisorUnavailableError from None
        launch_identity = _launch_ownership_identity(specification)
        with self._lock:
            prior_controls = tuple(self._inflight_launches.values())
        self._reconcile_launch_controls(prior_controls)
        with self._lock:
            if self._closed:
                raise ComputerProviderSupervisorUnavailableError from None
            if any(
                control.blocks_launch_identity(launch_identity)
                for control in self._inflight_launches.values()
            ):
                raise ComputerProviderSupervisorUnavailableError from None
            launch_control = _ComputerSupervisorInFlightLaunchControl(
                launch_identity=launch_identity,
            )
            self._inflight_launches[id(launch_control)] = launch_control
        result: ComputerProviderSupervisorProxy | None = None
        failed = False
        try:
            proxy = _launch_worker(
                specification,
                launch_control=launch_control,
                on_closed=self._forget_proxy,
                on_frozen=self._register_lease,
            )
            publish = False
            with self._lock:
                if not self._closed and not launch_control.cancellation_requested():
                    self._proxies[id(proxy)] = proxy
                    publish = True
            if not publish:
                proxy.close()
                raise ComputerProviderSupervisorUnavailableError from None
            result = proxy
        except BaseException:
            failed = True
            failed_proxy: ComputerProviderSupervisorProxy | None = None
            with suppress(BaseException):
                failed_proxy = launch_control.cancel_and_snapshot_proxy()
            if failed_proxy is not None:
                with suppress(BaseException):
                    failed_proxy.close()
        finally:
            if not failed and result is not None:
                try:
                    launch_control.mark_published()
                    self._complete_launch_control(launch_control)
                except BaseException:
                    with suppress(BaseException):
                        launch_control.cancel_and_snapshot_proxy()
            else:
                try:
                    self._complete_launch_control(launch_control)
                except BaseException:
                    failed = True
        if failed or result is None:
            if result is not None:
                result.close()
            raise ComputerProviderSupervisorUnavailableError from None
        return result

    def restart_readiness(
        self,
        proxy: ComputerProviderSupervisorProxy,
    ) -> ComputerProviderSupervisorProxy:
        """Restart only an unused owned worker under its identical sealed identity."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise ComputerProviderSupervisorUnavailableError from None
        launch_control: _ComputerSupervisorInFlightLaunchControl | None = None
        result: ComputerProviderSupervisorProxy | None = None
        failed = False
        try:
            with self._lock:
                prior_controls = tuple(self._inflight_launches.values())
            self._reconcile_launch_controls(prior_controls)
            with self._lock:
                if self._closed or self._proxies.get(id(proxy)) is not proxy:
                    raise ComputerProviderSupervisorUnavailableError from None
                launch_identity = _launch_ownership_identity(proxy._specification)
                if any(
                    control.blocks_launch_identity(launch_identity)
                    for control in self._inflight_launches.values()
                ):
                    raise ComputerProviderSupervisorUnavailableError from None
                launch_control = _ComputerSupervisorInFlightLaunchControl(
                    launch_identity=launch_identity,
                )
                launch_control.attach_predecessor_proxy(proxy)
                self._inflight_launches[id(launch_control)] = launch_control
            specification = proxy._claim_readiness_restart()
            if not proxy._close_process() or launch_control.cancellation_requested():
                raise ComputerProviderSupervisorUnavailableError from None
            with self._lock:
                if self._proxies.get(id(proxy)) is proxy:
                    raise ComputerProviderSupervisorUnavailableError from None
            replacement_specification = _seal_launch_specification(
                app_home=specification.app_home,
                recipe=specification.recipe,
                mounted_resource=specification.mounted_resource,
                binding=specification.binding,
                declaration=specification.declaration,
                launch_nonce=str(uuid4()),
            )
            if launch_control.cancellation_requested():
                raise ComputerProviderSupervisorUnavailableError from None
            replacement = _launch_worker(
                replacement_specification,
                launch_control=launch_control,
                on_closed=self._forget_proxy,
                on_frozen=self._register_lease,
            )
            publish = False
            with self._lock:
                if not self._closed and not launch_control.cancellation_requested():
                    self._proxies[id(replacement)] = replacement
                    publish = True
            if not publish:
                replacement.close()
                raise ComputerProviderSupervisorUnavailableError from None
            result = replacement
        except BaseException:
            failed = True
            if launch_control is not None:
                failed_proxy = None
                with suppress(BaseException):
                    failed_proxy = launch_control.cancel_and_snapshot_proxy()
                if failed_proxy is not None:
                    with suppress(BaseException):
                        failed_proxy.close()
        finally:
            if launch_control is not None:
                if not failed and result is not None:
                    try:
                        launch_control.mark_published()
                        self._complete_launch_control(launch_control)
                    except BaseException:
                        with suppress(BaseException):
                            launch_control.cancel_and_snapshot_proxy()
                else:
                    try:
                        self._complete_launch_control(launch_control)
                    except BaseException:
                        failed = True
        if failed or result is None:
            if result is not None:
                result.close()
            raise ComputerProviderSupervisorUnavailableError from None
        return result

    def recognizes_exact_ready_proxy(
        self,
        proxy: object,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: ComputerResourceMountedSeal,
        binding: ComputerExecutionBinding,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        """Return true only for one owned live proxy with the exact rematerialized seal."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return False
        if type(proxy) is not ComputerProviderSupervisorProxy:
            return False
        try:
            specification = _seal_launch_specification(
                app_home=self._app_home,
                recipe=recipe,
                mounted_resource=mounted_resource,
                binding=binding,
                declaration=declaration,
                launch_nonce=proxy._launch_nonce_for_recognition(),
            )
        except Exception:
            return False
        with self._lock:
            return (
                not self._closed
                and self._proxies.get(id(proxy)) is proxy
                and proxy._matches_ready_specification(specification)
            )

    def recognizes_exact_frozen_lease(
        self,
        lease: object,
        *,
        operation_id: str,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: ComputerResourceMountedSeal,
        binding: ComputerExecutionBinding,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        """Recognize one exact operation lease only by registered object identity."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return False
        if type(lease) is not ComputerProviderSupervisorLease:
            return False
        try:
            operation_id = _require_canonical_uuid(operation_id)
            specification = _seal_launch_specification(
                app_home=self._app_home,
                recipe=recipe,
                mounted_resource=mounted_resource,
                binding=binding,
                declaration=declaration,
                launch_nonce=lease._launch_nonce_for_recognition(),
            )
        except Exception:
            return False
        with self._lock:
            return (
                not self._closed
                and self._leases.get(id(lease)) is lease
                and lease._matches_frozen_specification(
                    specification,
                    operation_id=operation_id,
                )
            )

    def close(self) -> None:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return
        self.fence_invocation_admission()
        aggregate_deadline = time.monotonic() + _manager_close_timeout_seconds()
        while True:
            owns_close_cycle = False
            close_cycle_complete: threading.Event | None = None
            controls: tuple[_ComputerSupervisorInFlightLaunchControl, ...] = ()
            proxies: tuple[ComputerProviderSupervisorProxy, ...] = ()
            cycle_complete = False
            try:
                with self._lock:
                    close_owner = self._close_owner_thread
                    if self._close_in_progress and (
                        close_owner is threading.current_thread()
                        or (type(close_owner) is threading.Thread and not close_owner.is_alive())
                    ):
                        object.__setattr__(self, "_close_in_progress", False)
                        object.__setattr__(self, "_close_owner_thread", None)
                        self._close_cycle_complete.set()
                    elif not self._close_in_progress:
                        object.__setattr__(self, "_close_owner_thread", None)
                        self._close_cycle_complete.set()
                    if self._close_complete.is_set():
                        return
                    if self._close_in_progress:
                        close_cycle_complete = self._close_cycle_complete
                    else:
                        close_cycle_complete = threading.Event()
                        object.__setattr__(self, "_close_cycle_complete", close_cycle_complete)
                        owns_close_cycle = True
                        object.__setattr__(
                            self,
                            "_close_owner_thread",
                            threading.current_thread(),
                        )
                        object.__setattr__(self, "_close_in_progress", True)
                        controls = tuple(self._inflight_launches.values())
                        proxies = tuple(self._proxies.values())
                if not owns_close_cycle:
                    remaining = aggregate_deadline - time.monotonic()
                    if remaining <= 0 or not close_cycle_complete.wait(remaining):
                        return
                    continue
                cycle_complete = self._run_close_cycle(
                    controls=controls,
                    proxies=proxies,
                    aggregate_deadline=aggregate_deadline,
                )
            except BaseException:
                cycle_complete = False
            finally:
                if owns_close_cycle:
                    with self._lock:
                        if (
                            cycle_complete
                            and not self._inflight_launches
                            and not self._proxies
                            and not self._leases
                        ):
                            self._close_complete.set()
                        object.__setattr__(self, "_close_in_progress", False)
                        object.__setattr__(self, "_close_owner_thread", None)
                        if close_cycle_complete is not None:
                            close_cycle_complete.set()
            return

    def _close_with_evidence(
        self,
    ) -> _ComputerProviderSupervisorManagerCloseEvidence | None:
        """Retry close and prove only exact, complete owner-side settlement."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return None
        evidence = self._claim_close_evidence()
        if evidence is not None:
            return evidence
        self.close()
        return self._claim_close_evidence()

    def _claim_close_evidence(
        self,
    ) -> _ComputerProviderSupervisorManagerCloseEvidence | None:
        """Mint or replay proof only after a prior close cycle fully completed."""

        if not self._is_creator_process():
            return None
        with self._lock:
            evidence = self._close_evidence
            if evidence is not None:
                self._require_close_evidence_locked(evidence)
                return evidence
            if not self._close_is_complete_locked():
                return None
            evidence = _mint_computer_provider_supervisor_manager_close_evidence(
                manager_seal=self._close_seal,
            )
            object.__setattr__(self, "_close_evidence", evidence)
            return evidence

    def _require_close_evidence(self, evidence: object) -> None:
        if not self._is_creator_process():
            raise ComputerProviderSupervisorUnavailableError from None
        with self._lock:
            self._require_close_evidence_locked(evidence)

    def _require_close_evidence_locked(self, evidence: object) -> None:
        if (
            type(evidence) is not _ComputerProviderSupervisorManagerCloseEvidence
            or evidence is not self._close_evidence
            or evidence._manager_seal is not self._close_seal
            or not self._close_is_complete_locked()
        ):
            raise ComputerProviderSupervisorUnavailableError from None

    def _close_is_complete_locked(self) -> bool:
        return (
            self._closed
            and self._close_complete.is_set()
            and self._close_cycle_complete.is_set()
            and not self._close_in_progress
            and self._close_owner_thread is None
            and not self._inflight_launches
            and not self._proxies
            and not self._leases
        )

    def fence_invocation_admission(self) -> None:
        """Synchronously prevent every published worker generation from invocation."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return
        with self._lock:
            object.__setattr__(self, "_closed", True)
            leases = tuple(self._leases.values())
            proxies = tuple(self._proxies.values())
            for lease in leases:
                lease._fence_invocation_admission()
            for proxy in proxies:
                proxy._fence_invocation_admission()

    def _is_creator_process(self) -> bool:
        return self._creator_pid == _CURRENT_PROCESS_ID()

    def _invalidate_after_fork_without_locks(self) -> None:
        object.__setattr__(self, "_closed", True)
        proxies = tuple(self._proxies.values())
        controls = tuple(self._inflight_launches.values())
        self._proxies.clear()
        self._inflight_launches.clear()
        self._leases.clear()
        close_complete = threading.Event()
        close_complete.set()
        close_cycle_complete = threading.Event()
        close_cycle_complete.set()
        object.__setattr__(self, "_close_complete", close_complete)
        object.__setattr__(self, "_close_cycle_complete", close_cycle_complete)
        object.__setattr__(self, "_close_in_progress", False)
        object.__setattr__(self, "_close_owner_thread", None)
        for control in controls:
            control._invalidate_after_fork_without_locks()
        for proxy in proxies:
            proxy._invalidate_after_fork_without_locks()

    def _run_close_cycle(
        self,
        *,
        controls: tuple[_ComputerSupervisorInFlightLaunchControl, ...],
        proxies: tuple[ComputerProviderSupervisorProxy, ...],
        aggregate_deadline: float,
    ) -> bool:
        attached: list[ComputerProviderSupervisorProxy] = []
        for control in controls:
            proxy: ComputerProviderSupervisorProxy | None = None
            with suppress(BaseException):
                proxy = control.cancel_and_snapshot_proxy()
            if proxy is not None:
                attached.append(proxy)
        with _process._FORK_REGISTRY_LOCK:
            pass
        raw_custodies: list[_ExactChildCustody] = []
        for control in controls:
            try:
                control.resolve_exact_custody_after_launch()
                proxy = control.snapshot_proxy()
                custody = control.snapshot_custody()
            except BaseException:
                continue
            if proxy is not None:
                attached.append(proxy)
            elif custody is not None:
                control.request_parent_endpoint_close()
                raw_custodies.append(custody)
        candidates = _unique_exact_proxies((*proxies, *attached))
        self._close_exact_proxy_group(
            candidates,
            aggregate_deadline=aggregate_deadline,
        )
        raw_candidates = _unique_exact_custodies(tuple(raw_custodies))
        self._close_exact_custody_group(
            raw_candidates,
            aggregate_deadline=aggregate_deadline,
        )

        self._reconcile_launch_controls(controls)

        trailing: list[ComputerProviderSupervisorProxy] = []
        with self._lock:
            trailing.extend(self._proxies.values())
            unfinished_controls = tuple(self._inflight_launches.values())
        trailing_raw: list[_ExactChildCustody] = []
        for control in unfinished_controls:
            try:
                control.cancel_and_snapshot_proxy()
                control.resolve_exact_custody_after_launch()
                proxy = control.snapshot_proxy()
                custody = control.snapshot_custody()
            except BaseException:
                continue
            if proxy is not None:
                trailing.append(proxy)
            elif custody is not None:
                control.request_parent_endpoint_close()
                trailing_raw.append(custody)
        candidates = _unique_exact_proxies(tuple(trailing))
        self._close_exact_proxy_group(
            candidates,
            aggregate_deadline=aggregate_deadline,
        )
        raw_candidates = _unique_exact_custodies(tuple(trailing_raw))
        self._close_exact_custody_group(
            raw_candidates,
            aggregate_deadline=aggregate_deadline,
        )
        self._reconcile_launch_controls(unfinished_controls)
        self._prune_terminal_notified_proxies()

        controls_complete = all(control.is_complete() for control in unfinished_controls)
        proxies_complete = all(proxy._cleanup_complete.is_set() for proxy in candidates)
        custodies_complete = all(custody.snapshot().is_terminal for custody in raw_candidates)
        with self._lock:
            return (
                controls_complete
                and proxies_complete
                and custodies_complete
                and not self._inflight_launches
                and not self._proxies
            )

    def _close_exact_proxy_group(
        self,
        proxies: tuple[ComputerProviderSupervisorProxy, ...],
        *,
        aggregate_deadline: float,
    ) -> None:
        if not proxies:
            return
        for proxy in proxies:
            with suppress(BaseException):
                proxy._request_close()
        try:
            _bounded_reap_exact_proxy_group(
                proxies,
                aggregate_deadline=aggregate_deadline,
            )
        except BaseException:
            with suppress(BaseException):
                _force_reap_exact_proxy_group(
                    proxies,
                    aggregate_deadline=aggregate_deadline,
                )
        for proxy in proxies:
            try:
                if not proxy._finish_close():
                    proxy._finish_close()
            except BaseException:
                with suppress(BaseException):
                    proxy._finish_close()

    def _close_exact_custody_group(
        self,
        custodies: tuple[_ExactChildCustody, ...],
        *,
        aggregate_deadline: float,
    ) -> None:
        if not custodies:
            return
        try:
            _bounded_reap_exact_custody_group(
                custodies,
                aggregate_deadline=aggregate_deadline,
            )
        except BaseException:
            with suppress(BaseException):
                _force_reap_exact_custody_group(
                    custodies,
                    aggregate_deadline=aggregate_deadline,
                )

    def _complete_launch_control(
        self,
        control: _ComputerSupervisorInFlightLaunchControl,
    ) -> None:
        proxy = control.snapshot_proxy()
        custody = control.snapshot_custody()
        if custody is not None:
            control.resolve_exact_custody_after_launch()
        if proxy is not None:
            with self._lock:
                retained_proxy_work = (
                    not proxy._cleanup_complete.is_set()
                    or proxy._close_notification_state != "complete"
                )
                if retained_proxy_work:
                    self._proxies[id(proxy)] = proxy
            if retained_proxy_work and not control.is_published():
                return
            with _process._FORK_REGISTRY_LOCK:
                if not proxy._cleanup_complete.is_set():
                    _process._FORK_SENSITIVE_PROXIES[id(proxy)] = proxy
                if _process._FORK_SENSITIVE_PROXIES.get(id(control)) is control:
                    _process._FORK_SENSITIVE_PROXIES.pop(id(control), None)
        else:
            predecessor = control.snapshot_predecessor_proxy()
            if predecessor is not None:
                with predecessor._lock:
                    predecessor_left_ready = predecessor._state != "ready"
                with self._lock:
                    predecessor_work = predecessor_left_ready and (
                        not predecessor._cleanup_complete.is_set()
                        or predecessor._close_notification_state != "complete"
                    )
                    if predecessor_work:
                        self._proxies[id(predecessor)] = predecessor
                if predecessor_work:
                    return
            if custody is not None and not custody.snapshot().is_terminal:
                return
            control.request_parent_endpoint_close()
            if not control.parent_endpoints_are_closed():
                return
            with _process._FORK_REGISTRY_LOCK:
                if _process._FORK_SENSITIVE_PROXIES.get(id(control)) is control:
                    _process._FORK_SENSITIVE_PROXIES.pop(id(control), None)
        control.mark_complete()
        with self._lock:
            if self._inflight_launches.get(id(control)) is control:
                self._inflight_launches.pop(id(control), None)

    def _reconcile_launch_controls(
        self,
        controls: tuple[_ComputerSupervisorInFlightLaunchControl, ...],
    ) -> None:
        for control in controls:
            if not control.cancellation_requested():
                continue
            try:
                self._complete_launch_control(control)
            except BaseException:
                continue

    def _prune_terminal_notified_proxies(self) -> None:
        with self._lock:
            for proxy_id, proxy in tuple(self._proxies.items()):
                if (
                    proxy._cleanup_complete.is_set()
                    and proxy._close_notification_state == "complete"
                ):
                    self._proxies.pop(proxy_id, None)

    def _forget_proxy(self, proxy: ComputerProviderSupervisorProxy) -> None:
        with self._lock:
            if self._proxies.get(id(proxy)) is proxy:
                self._proxies.pop(id(proxy), None)
            for lease_id, lease in tuple(self._leases.items()):
                if lease._owns_proxy(proxy):
                    self._leases.pop(lease_id, None)

    def _register_lease(
        self,
        proxy: ComputerProviderSupervisorProxy,
        lease: ComputerProviderSupervisorLease,
    ) -> None:
        with self._lock:
            if self._closed or self._proxies.get(id(proxy)) is not proxy:
                raise ComputerProviderSupervisorUnavailableError from None
            self._leases[id(lease)] = lease

    def __enter__(self) -> ComputerProviderSupervisorManager:
        return self

    def __exit__(self, exception_type: object, exception: object, traceback: object) -> bool:
        del exception_type, exception, traceback
        self.close()
        return False

    def __repr__(self) -> str:
        return "<Computer provider supervisor manager redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer provider supervisor managers are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer provider supervisor managers are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer provider supervisor managers are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer provider supervisor managers are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer provider supervisor managers are process-local.")


def _launch_worker(
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    launch_control: _ComputerSupervisorInFlightLaunchControl,
    on_closed: Any,
    on_frozen: Any,
) -> ComputerProviderSupervisorProxy:
    if type(launch_control) is not _ComputerSupervisorInFlightLaunchControl:
        raise ComputerProviderSupervisorUnavailableError from None
    with _process._FORK_REGISTRY_LOCK:
        return _launch_worker_with_fork_gate_held(
            specification,
            launch_control=launch_control,
            on_closed=on_closed,
            on_frozen=on_frozen,
        )


def _launch_worker_with_fork_gate_held(
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    launch_control: _ComputerSupervisorInFlightLaunchControl,
    on_closed: Any,
    on_frozen: Any,
) -> ComputerProviderSupervisorProxy:
    """Launch and register while the caller holds the process-fork gate."""
    if os.name != "posix":
        raise ComputerProviderSupervisorUnavailableError from None
    parent_control: socket.socket | None = None
    child_control: socket.socket | None = None
    parent_liveness: socket.socket | None = None
    child_liveness: socket.socket | None = None
    process: subprocess.Popen[bytes] | None = None
    custody: _ExactChildCustody | None = None
    identity: _ComputerSupervisorHandshakeIdentity | None = None
    proxy: ComputerProviderSupervisorProxy | None = None
    launch_failed = False
    try:
        if type(launch_control) is not _ComputerSupervisorInFlightLaunchControl:
            raise ValueError("computer supervisor launch was cancelled.")
        _process._FORK_SENSITIVE_PROXIES[id(launch_control)] = launch_control
        custody = _ExactChildCustody()
        if not launch_control.attach_exact_custody(custody):
            raise ValueError("computer supervisor launch was cancelled.")
        parent_control, child_control = socket.socketpair()
        parent_liveness, child_liveness = socket.socketpair()
        os.set_inheritable(parent_control.fileno(), False)
        os.set_inheritable(child_control.fileno(), False)
        os.set_inheritable(parent_liveness.fileno(), False)
        os.set_inheritable(child_liveness.fileno(), False)
        if not launch_control.attach_parent_endpoints(parent_control, parent_liveness):
            raise ValueError("computer supervisor launch was cancelled.")
        process = _spawn_and_adopt_exact_process(
            launch_control=launch_control,
            custody=custody,
            executable_arguments=(
                sys.executable,
                "-I",
                "-B",
                "-m",
                _WORKER_MODULE,
            ),
            control_descriptor=child_control.fileno(),
            liveness_descriptor=child_liveness.fileno(),
            expected_parent_pid=_CURRENT_PROCESS_ID(),
        )
        process = None
        child_control.close()
        child_control = None
        child_liveness.close()
        child_liveness = None
        proxy = _new_launching_supervisor_proxy(
            specification=specification,
            launch_control=launch_control,
            on_closed=on_closed,
            on_frozen=on_frozen,
        )
        handshake_deadline = time.monotonic_ns() + _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS
        _send_launch(
            proxy._control,
            specification,
            deadline_monotonic_ns=handshake_deadline,
            cancellation_requested=launch_control.cancellation_requested,
        )
        actual_identity = _receive_computer_supervisor_handshake(
            proxy._control,
            deadline_monotonic_ns=handshake_deadline,
            cancellation_requested=launch_control.cancellation_requested,
        )
        expected_identity = _handshake_identity_for_specification(
            specification,
            worker_generation_id=actual_identity.worker_generation_id,
        )
        _require_expected_computer_supervisor_handshake(
            actual_identity,
            expected_identity,
        )
        declaration = _receive_ready(
            proxy._control,
            expected_identity=actual_identity,
            deadline_monotonic_ns=handshake_deadline,
            cancellation_requested=launch_control.cancellation_requested,
        )
        if (
            declaration != specification.declaration
            or not custody.observe_nohang().is_observed_alive
            or launch_control.cancellation_requested()
        ):
            raise ValueError("computer supervisor declaration drifted.")
        identity = actual_identity
        with proxy._lock:
            if proxy._state != "launching" or launch_control.cancellation_requested():
                raise ValueError("computer supervisor launch was cancelled.")
            object.__setattr__(proxy, "_identity", identity)
            object.__setattr__(proxy, "_state", "ready")
    except BaseException:
        launch_failed = True
    if proxy is None:
        with suppress(BaseException):
            proxy = launch_control.snapshot_proxy()
    if custody is None:
        with suppress(BaseException):
            custody = launch_control.snapshot_custody()
    if process is not None:
        with suppress(BaseException):
            launch_control.retain_spawned_process(process)
    if custody is not None:
        with suppress(BaseException):
            launch_control.resolve_exact_custody_after_launch()
    if launch_failed or proxy is None or custody is None or identity is None:
        if child_control is not None:
            with suppress(BaseException):
                child_control.close()
        if child_liveness is not None:
            with suppress(BaseException):
                child_liveness.close()
        with suppress(BaseException):
            launch_control.request_parent_endpoint_close()
        if parent_control is not None:
            with suppress(BaseException):
                parent_control.close()
        if parent_liveness is not None:
            with suppress(BaseException):
                parent_liveness.close()
        if proxy is not None:
            with suppress(BaseException):
                proxy._request_close_with_fork_gate_held()
            try:
                _bounded_reap_exact_process(proxy._custody)
            except BaseException:
                with suppress(BaseException):
                    _force_reap_exact_process(proxy._custody)
            terminal = False
            should_notify = False
            with suppress(BaseException):
                terminal, should_notify = proxy._finish_close_with_fork_gate_held()
            if terminal and should_notify:
                with proxy._lock:
                    if proxy._close_notification_state == "pending":
                        object.__setattr__(
                            proxy,
                            "_close_notification_state",
                            "complete",
                        )
        elif custody is not None:
            try:
                _bounded_reap_exact_process(custody)
            except BaseException:
                with suppress(BaseException):
                    _force_reap_exact_process(custody)
        raise ComputerProviderSupervisorUnavailableError from None
    return proxy


def _spawn_and_adopt_exact_process(
    *,
    launch_control: _ComputerSupervisorInFlightLaunchControl,
    custody: _ExactChildCustody,
    executable_arguments: tuple[str, ...],
    control_descriptor: int,
    liveness_descriptor: int,
    expected_parent_pid: int,
) -> subprocess.Popen[bytes]:
    """Bound spawn and publish custody only after the caller claims it."""

    return _bounded_spawn_and_adopt_exact_process(
        custody=custody,
        executable_arguments=executable_arguments,
        control_descriptor=control_descriptor,
        liveness_descriptor=liveness_descriptor,
        expected_parent_pid=expected_parent_pid,
        process_factory=subprocess.Popen,
        retain_spawned_process=launch_control.retain_spawned_process,
        cancellation_requested=launch_control.cancellation_requested,
        timeout_seconds=COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS,
    )
