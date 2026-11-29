"""Bounded Web review handles around the shared, durable OAuth coordinator."""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field

from branespace.app.services.governance.authorizations.registration.adapters import (
    client_adapter_option,
)
from branespace.app.services.governance.authorizations.registration.selections import (
    ClientRegistrationRequired,
    OAuthClientRegistrationSelectionCommands,
)
from branespace.app.services.governance.authorizations.registration.setup import (
    OAuthClientSetupCommands,
)
from branespace.app.services.governance.local_access.web_shell_presenter.oauth_proof import (
    OAuthWebPresenterProof,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    SETUP_PROOF,
)

from .discovery import OAuthDiscoveryDeclined, OAuthDiscoveryUnavailable, _DiscoveryAttempt


class OAuthSetupPresenterUnavailable(OAuthDiscoveryUnavailable):
    """The page must renew its presenter before preparing or reading a review."""


@dataclass(slots=True, repr=False)
class _ReviewHandle:
    attempt: _DiscoveryAttempt
    binding: object
    connection_id: str
    request_id: str
    replacement_requested: bool
    review: object = None
    allow_refresh: bool = False
    closed: bool = False
    timer: object = None
    selection: object = None
    registration_option_id: str | None = None
    registration_setup_id: str | None = None
    lock: object = field(default_factory=threading.RLock)


class OAuthWebSetup:
    """Memory holds presentation/runtime handles, never consent or credential truth.

    A dropped HTTP response does not close a handle. Both prepared approvals and
    all effects remain canonical; a host restart leaves them for explicit local
    recovery. Review expiry releases only this cooperative host owner.
    """

    def __init__(
        self,
        *,
        home,
        plugin_source_roots,
        mounted_runtime,
        core_port,
        presenter_registry,
        storage_provider,
    ):
        self._storage_provider = storage_provider
        self._home = resolve_home(home)
        self._roots, self._mounted = tuple(plugin_source_roots), mounted_runtime
        self._port, self._presenters = core_port, presenter_registry
        self._lock, self._handles, self._closed = threading.Lock(), {}, False
        self._client_setup = OAuthClientSetupCommands(
            storage_provider=self._storage_provider,
            home=self._home,
            plugin_source_roots=self._roots,
            mounted_runtime=self._mounted,
            core_port=self._port,
            presenter_registry=self._presenters,
        )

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
            raise OAuthSetupPresenterUnavailable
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
        configure_client=False,
    ):
        validate_connection_id(connection_id)
        binding = self._binding(presenter, shell_origin)
        if (
            type(replace_existing) is not bool
            or type(configure_client) is not bool
            or configure_client
            and consumer_class != "remote_mcp"
        ):
            raise OAuthDiscoveryUnavailable
        replacing = self._retire_previous_review(connection_id, binding, replace_existing)
        # No network, credential access or durable authorization is created by options.
        with self._lock:
            if self._closed:
                raise OAuthDiscoveryUnavailable
            existing = self._handles.get(connection_id)
            if configure_client:
                if existing is not None:
                    raise OAuthDiscoveryUnavailable
                return self._client_view(
                    self._client_setup.prepare(
                        connection_id=connection_id,
                        source_id=source_id,
                        revision=expected_source_revision,
                        binding=binding,
                    )
                )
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
                    storage_provider=self._storage_provider,
                )
                attempt._replace_existing = replacing
                attempt._connection_id = connection_id
                attempt._consumer_class = consumer_class
                attempt._runtime_scope = self._mounted.open_operation_scope()
                attempt._require_presenter_current = lambda: self._require_binding(binding)
                try:
                    prepared = OAuthClientRegistrationSelectionCommands(
                        storage_provider=self._storage_provider,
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
                            attempt,
                            binding,
                            connection_id,
                            options.snapshot["snapshot_id"],
                            replace_existing,
                        )
                    else:
                        existing = _ReviewHandle(
                            attempt,
                            binding,
                            connection_id,
                            prepared.snapshot["snapshot_id"],
                            replace_existing,
                            selection=prepared,
                        )
                    self._handles[connection_id] = existing
                except ClientRegistrationRequired:
                    attempt.close()
                    attempt._runtime_scope.revoke()
                    return self._client_view(
                        self._client_setup.prepare(
                            connection_id=connection_id,
                            source_id=source_id,
                            revision=expected_source_revision,
                            binding=binding,
                        )
                    )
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
                or existing.replacement_requested != replace_existing
            ):
                raise OAuthDiscoveryUnavailable
            self._arm_expiry(existing)
            return self._view(existing)

    def _retire_previous_review(self, connection_id, binding, replace_existing):
        with self._lock:
            handle = self._handles.get(connection_id)
        if handle is None or handle.binding == binding:
            return replace_existing
        # An explicit new preparation may retire another page's presentation.
        # Serialize with its command so a running effect is never abandoned.
        with handle.lock:
            if self._closed:
                raise OAuthDiscoveryUnavailable
            self._require_binding(binding)
            if not handle.closed:
                # close() proves pre-exchange cancellation where possible;
                # pending callbacks and uncertain effects keep their own fences.
                self._release(handle)
                if (
                    replace_existing
                    and handle.attempt._reserved
                    and not handle.attempt._uncertain
                    and not handle.attempt._keep_pending
                ):
                    # Proven cancellation restores the exact predecessor. An
                    # interrupted first sign-in is absent again, not replaceable.
                    # Fresh option preparation still validates that durable state.
                    return handle.attempt._replace_existing
        return replace_existing

    def inspect(self, *, connection_id, presenter, shell_origin):
        binding = self._binding(presenter, shell_origin)
        with self._lock:
            handle = self._handles.get(connection_id)
        if handle is None:
            self._client_setup.recover(connection_id, binding=binding)
            setup = self._client_setup.inspect(connection_id)
            if setup is not None and (
                setup.payload["state"] != "ready" or self._client_setup.awaiting_sign_in(setup)
            ):
                return self._client_view(setup)
            return self._idle(connection_id)
        if handle.binding != binding:
            # A reload cannot inherit another page's review or consent. There
            # is no review for this presenter; canonical status remains separate.
            return self._idle(connection_id)
        with handle.lock:
            self._require_handle(handle, binding)
            return self._view(handle)

    def select(
        self,
        *,
        connection_id,
        request_id,
        option_id,
        allow_refresh,
        presenter,
        shell_origin,
        client_setup_input=None,
        expected_client_setup_id=None,
    ):
        if type(allow_refresh) is not bool:
            raise OAuthDiscoveryUnavailable
        if expected_client_setup_id is not None and (
            allow_refresh or client_setup_input is not None
        ):
            raise OAuthDiscoveryUnavailable
        if client_setup_input is not None:
            binding = self._binding(presenter, shell_origin)
            return self._client_view(
                self._client_setup.configure(
                    connection_id=connection_id,
                    request_id=request_id,
                    binding=binding,
                    configuration=client_setup_input,
                )
            )
        handle = self._handle(connection_id, request_id)
        binding = self._binding(presenter, shell_origin)
        with handle.lock:
            self._require_handle(handle, binding)
            if handle.registration_option_id == option_id:
                if allow_refresh or (
                    expected_client_setup_id is not None
                    and expected_client_setup_id != handle.registration_setup_id
                ):
                    raise OAuthDiscoveryUnavailable
                return self._view(handle)
            if handle.selection is not None:
                if allow_refresh:
                    raise OAuthDiscoveryUnavailable
                if expected_client_setup_id is not None:
                    # The combined save-and-use action names the publication the
                    # operator just reviewed. A replacement requires a new choice.
                    origin = handle.selection.registration.payload["origin"]
                    if origin.get("command_operation_id") != expected_client_setup_id:
                        return self._view(handle)
                try:
                    handle.selection.owner.select_prepared(
                        handle.selection,
                        option_id,
                        runtime_scope=handle.attempt._runtime_scope,
                    )
                    handle.registration_option_id = option_id
                    handle.registration_setup_id = expected_client_setup_id
                    handle.selection = None
                    handle.attempt.prepare_options(
                        presenter_session_id=binding.presenter_session_id
                    )
                    self._arm_expiry(handle)
                    return self._view(handle)
                except Exception:
                    self._release(handle)
                    raise
            if expected_client_setup_id is not None:
                raise OAuthDiscoveryUnavailable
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
        if isinstance(proof, dict) and proof.get("schema_id") == SETUP_PROOF:
            return self._client_view(
                self._client_setup.decide(
                    connection_id=connection_id,
                    request_id=request_id,
                    proof=proof,
                    shell_origin=shell_origin,
                )
            )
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

    def _client_view(self, setup):
        v = setup.payload
        choice = v.get("selection")
        metadata = v["metadata"]
        configuration = None
        if choice is not None:
            issuers = (
                v["effects"][0]["public_result"]["authorization_servers"]
                if v["effects"] and v["effects"][0]["public_result"]
                else []
            )
            methods = []
            adapters = []
            if metadata:
                if metadata.get("client_metadata_document_supported"):
                    methods.append("metadata_document")
                if metadata["registration_endpoint"]:
                    if v["state"] == "client_configuration":
                        adapters = [
                            client_adapter_option(facet)
                            for facet in self._client_setup.current_adapters(
                                setup, list_adapters=True
                            )
                        ]
                    if adapters or v["state"] != "client_configuration":
                        methods.append("dynamic")
                methods.append("manual")
            configuration = {
                "adapters": adapters,
                "issuers": list(issuers),
                "issuer": choice["issuer"],
                "methods": methods,
                "metadata_uri": choice["metadata_uri"],
                "scopes": list(choice["scopes"]),
            }
        return {
            "schema_version": 1,
            "connection_id": v["parents"]["connection_id"],
            "request_id": v["id"],
            "step": "client_setup",
            "registrations": None,
            "options": None,
            "review": None,
            "client_setup": {
                "operation_id": v["id"],
                "record_digest": setup.digest,
                "state": v["state"],
                "display_text": setup.display_text,
                "rendering_digest": setup.rendering_digest,
                "presenter_session_id": v["presenter_session_id"],
                "host_generation_id": v["host_generation_id"],
                "nonce": v["nonce"],
                "issued_at_epoch_ms": v["issued_at_epoch_ms"],
                "expires_at_epoch_ms": v["deadline_epoch_ms"],
                "reason": v["reason"],
                "configuration": configuration,
            },
        }

    @staticmethod
    def _idle(connection_id):
        return {
            "schema_version": 1,
            "connection_id": connection_id,
            "request_id": None,
            "step": "idle",
            "client_setup": None,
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
