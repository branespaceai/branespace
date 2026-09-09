"""Bounded Web review handles around the shared, durable OAuth coordinator."""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field

from branespace.app.services.local_access.web_shell_presenter.oauth_proof import (
    OAuthWebPresenterProof,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.connections import validate_connection_id

from .discovery_attempt import OAuthDiscoveryDeclined, OAuthDiscoveryUnavailable, _DiscoveryAttempt
from .registration_selections import OAuthClientRegistrationSelectionCommands


@dataclass(slots=True, repr=False)
class _ReviewHandle:
    attempt: _DiscoveryAttempt
    binding: object
    connection_id: str
    request_id: str
    review: object = None
    allow_refresh: bool = False
    closed: bool = False
    timer: object = None
    selection: object = None
    registration_option_id: str | None = None
    lock: object = field(default_factory=threading.RLock)


class OAuthWebSetup:
    """Memory holds presentation/runtime handles, never consent or credential truth.

    A dropped HTTP response does not close a handle. Both prepared approvals and
    all effects remain canonical; a host restart leaves them for explicit local
    recovery. Review expiry releases only this cooperative host owner.
    """

    def __init__(
        self, *, home, plugin_source_roots, mounted_runtime, core_port, presenter_registry
    ):
        self._home = resolve_home(home)
        self._roots, self._mounted = tuple(plugin_source_roots), mounted_runtime
        self._port, self._presenters = core_port, presenter_registry
        self._lock, self._handles, self._closed = threading.Lock(), {}, False

    def _binding(self, presenter, shell_origin):
        if (
            self._presenters is None
            or not isinstance(presenter, dict)
            or set(presenter)
            != {
                "presenter_session_id",
                "host_generation_id",
            }
        ):
            raise OAuthDiscoveryUnavailable
        binding = self._presenters.resolve_session(
            **presenter,
            shell_origin=shell_origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self._home}",
        )
        if binding is None:
            raise OAuthDiscoveryUnavailable
        return binding

    def _require_binding(self, binding):
        if (
            self._binding(
                {
                    "presenter_session_id": binding.presenter_session_id,
                    "host_generation_id": binding.host_generation_id,
                },
                binding.shell_origin,
            )
            != binding
        ):
            raise OAuthDiscoveryUnavailable

    def prepare(
        self,
        *,
        connection_id,
        source_id,
        expected_source_revision,
        replace_existing,
        presenter,
        shell_origin,
        consumer_class="remote_mcp",
    ):
        validate_connection_id(connection_id)
        binding = self._binding(presenter, shell_origin)
        # No network, credential access or durable authorization is created by options.
        with self._lock:
            if self._closed:
                raise OAuthDiscoveryUnavailable
            existing = self._handles.get(connection_id)
            if existing is None:
                if len(self._handles) >= 32:
                    raise OAuthDiscoveryUnavailable
                attempt = _DiscoveryAttempt(
                    self._home,
                    self._roots,
                    self._mounted,
                    self._port,
                    source_id,
                    expected_source_revision,
                )
                attempt._replace_existing = replace_existing
                attempt._connection_id = connection_id
                attempt._consumer_class = consumer_class
                attempt._runtime_scope = self._mounted.open_operation_scope()
                attempt._require_presenter_current = lambda: self._require_binding(binding)
                try:
                    prepared = OAuthClientRegistrationSelectionCommands(
                        home=self._home,
                        plugin_source_roots=self._roots,
                        mounted_runtime=self._mounted,
                        core_port=self._port,
                    ).prepare(
                        runtime_scope=attempt._runtime_scope,
                        source_id=source_id,
                        expected_source_revision=expected_source_revision,
                        connection_id=connection_id,
                        consumer_class=consumer_class,
                        presenter_session_id=binding.presenter_session_id,
                    )
                    if prepared.origin.connection_id != connection_id:
                        raise OAuthDiscoveryUnavailable
                    if prepared.has_current_choice:
                        options = attempt.prepare_options(
                            presenter_session_id=binding.presenter_session_id
                        )
                        existing = _ReviewHandle(
                            attempt, binding, connection_id, options.snapshot["snapshot_id"]
                        )
                    else:
                        existing = _ReviewHandle(
                            attempt,
                            binding,
                            connection_id,
                            prepared.snapshot["snapshot_id"],
                            selection=prepared,
                        )
                    self._handles[connection_id] = existing
                except Exception:
                    attempt.close()
                    attempt._runtime_scope.revoke()
                    raise
        with existing.lock:
            self._require_handle(existing, binding)
            if (
                existing.attempt._source_id != source_id
                or existing.attempt._consumer_class != consumer_class
                or existing.attempt._revision != expected_source_revision
                or existing.attempt._replace_existing != replace_existing
            ):
                raise OAuthDiscoveryUnavailable
            self._arm_expiry(existing)
            return self._view(existing)

    def inspect(self, *, connection_id, presenter, shell_origin):
        binding = self._binding(presenter, shell_origin)
        with self._lock:
            handle = self._handles.get(connection_id)
        if handle is None:
            return self._idle(connection_id)
        with handle.lock:
            self._require_handle(handle, binding)
            return self._view(handle)

    def select(
        self, *, connection_id, request_id, option_id, allow_refresh, presenter, shell_origin
    ):
        if type(allow_refresh) is not bool:
            raise OAuthDiscoveryUnavailable
        handle = self._handle(connection_id, request_id)
        binding = self._binding(presenter, shell_origin)
        with handle.lock:
            self._require_handle(handle, binding)
            if handle.registration_option_id == option_id:
                if allow_refresh:
                    raise OAuthDiscoveryUnavailable
                return self._view(handle)
            if handle.selection is not None:
                if allow_refresh:
                    raise OAuthDiscoveryUnavailable
                try:
                    handle.selection.owner.select_prepared(
                        handle.selection,
                        option_id,
                        runtime_scope=handle.attempt._runtime_scope,
                    )
                    handle.registration_option_id = option_id
                    handle.selection = None
                    handle.attempt.prepare_options(
                        presenter_session_id=binding.presenter_session_id
                    )
                    self._arm_expiry(handle)
                    return self._view(handle)
                except Exception:
                    self._release(handle)
                    raise
            if handle.review is not None:
                # A transport retry retrieves only the same selected review.
                if (
                    handle.attempt._review.approval.payload["parents"]["adapter_choice"][
                        "option_id"
                    ]
                    != option_id
                    or handle.allow_refresh != allow_refresh
                ):
                    raise OAuthDiscoveryUnavailable
                return self._view(handle)
            try:
                handle.review = handle.attempt.prepare_discovery(handle.attempt._options, option_id)
                handle.allow_refresh = allow_refresh
                self._arm_expiry(handle)
                return self._view(handle)
            except Exception:
                self._release(handle)
                raise

    def decide(self, *, connection_id, request_id, proof, shell_origin):
        proof = OAuthWebPresenterProof(proof)
        handle = self._handle(connection_id, request_id)
        with handle.lock:
            self._require_handle(handle, handle.binding)
            if handle.review is None:
                raise OAuthDiscoveryUnavailable
            review = handle.review
            try:
                approved = self._presenters.apply_verified_oauth_proof(
                    proof=proof,
                    approval=review.approval,
                    shell_origin=shell_origin,
                    approval_cas=lambda proof_digest: handle.attempt.decide_review(
                        review,
                        proof.payload["decision"] == "approve",
                        presenter_proof_digest=proof_digest,
                    ),
                )
            except OAuthDiscoveryDeclined:
                self._release(handle)
                return self._idle(connection_id)
            # Only the bounded approval CAS ran under the presenter lock.
            # No browser or metadata effect can run on a rejected proof.
            try:
                if review.approval.payload["phase"] == "metadata_discovery":
                    handle.attempt.consume_discovery(approved)
                    handle.attempt.read("protected_resource")
                    handle.attempt.read("authorization_server")
                    handle.review = handle.attempt.prepare_ceremony(
                        allow_refresh=handle.allow_refresh
                    )
                    self._arm_expiry(handle)
                    return self._view(handle)
                handle.attempt.start_browser()
                self._release(handle)
                return self._idle(connection_id)
            except Exception:
                self._release(handle)
                raise

    def _handle(self, connection_id, request_id):
        with self._lock:
            handle = self._handles.get(connection_id)
        if handle is None or handle.request_id != request_id:
            raise OAuthDiscoveryUnavailable
        return handle

    def _require_handle(self, handle, binding):
        if self._closed or handle.closed or binding != handle.binding:
            raise OAuthDiscoveryUnavailable
        self._require_binding(binding)

    @staticmethod
    def _idle(connection_id):
        return {
            "schema_version": 1,
            "connection_id": connection_id,
            "request_id": None,
            "step": "idle",
            "options": None,
            "registrations": None,
            "review": None,
        }

    def _view(self, handle):
        result = self._idle(handle.connection_id) | {"request_id": handle.request_id}
        if handle.selection is not None:
            prepared = handle.selection
            prepared.require_live()
            return result | {
                "step": "registration",
                "registrations": {
                    "expires_at_epoch_ms": prepared.snapshot["expires_at_epoch_ms"],
                    "items": [
                        {
                            "option_id": item["option_id"],
                            **{
                                name: item["registration_record"][name]
                                for name in (
                                    "registration_id",
                                    "client_id",
                                    "issuer",
                                    "protected_resource",
                                )
                            },
                        }
                        for item in prepared.snapshot["options"]
                    ],
                },
            }
        if handle.review is None:
            options = handle.attempt._options
            options.require_live()
            return result | {
                "step": "options",
                "options": {
                    "expires_at_epoch_ms": options.snapshot["expires_at_epoch_ms"],
                    "items": [
                        {
                            "option_id": o["option_id"],
                            "adapter_id": o["descriptor_record"]["adapter_id"],
                        }
                        for o in options.snapshot["options"]
                    ],
                },
            }
        r = handle.review
        a = r.approval.payload
        if time.time_ns() // 1_000_000 >= a["deadline_epoch_ms"]:
            raise OAuthDiscoveryUnavailable
        return result | {
            "step": "review",
            "review": {
                **{
                    k: a[k]
                    for k in (
                        "phase",
                        "approval_id",
                        "operation_id",
                        "authorization_id",
                        "challenge_id",
                        "trusted_rendering_digest",
                        "options_snapshot_id",
                        "options_snapshot_digest",
                        "presenter_session_id",
                        "nonce",
                        "issued_at_epoch_ms",
                    )
                },
                "approval_record_digest": r.approval.digest,
                "expires_at_epoch_ms": a["deadline_epoch_ms"],
                "rendering_schema_id": r.rendering["schema_id"],
                "display_text": r.display.decode("ascii"),
                "fingerprint": a["trusted_rendering_digest"].removeprefix("sha256:")[:16],
            },
        }

    def _arm_expiry(self, handle):
        if handle.timer is not None:
            handle.timer.cancel()
        end = (
            handle.selection.monotonic_end
            if handle.selection is not None
            else (
                handle.attempt._options.monotonic_end
                if handle.review is None
                else getattr(handle.review, "monotonic_end", handle.attempt._options.monotonic_end)
            )
        )
        timer = threading.Timer(max(0, end - time.monotonic()), self._expire, args=(handle,))
        timer.daemon = True
        handle.timer = timer
        timer.start()

    def _expire(self, handle):
        with handle.lock:
            if not handle.closed:
                handle.attempt._reason = "expired"
                # The canonical lease and uncertain facts remain inspectable.
                with suppress(Exception):
                    self._release(handle)

    def _release(self, handle):
        handle.closed = True
        if handle.timer is not None:
            handle.timer.cancel()
        try:
            handle.attempt.close()
        finally:
            handle.attempt._runtime_scope.revoke()
            with self._lock:
                if self._handles.get(handle.connection_id) is handle:
                    del self._handles[handle.connection_id]

    def close(self):
        with self._lock:
            self._closed = True
            handles = tuple(self._handles.values())
        for handle in handles:
            with handle.lock:
                # Shutdown/transport loss is not a human denial or consent.
                handle.attempt._keep_pending = True
                self._release(handle)
