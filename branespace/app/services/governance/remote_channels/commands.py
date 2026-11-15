"""Private host approval rendezvous; transport callbacks never receive its owner.

The existing action owner consumes a decision on its own thread and transaction.
This object supplies no grant, dispatch callback, browser key or CLI authority.
"""

from __future__ import annotations

import secrets
import time
from datetime import UTC, datetime
from math import ceil
from queue import Empty, Full, Queue
from threading import Condition

from branespace.app.services.governance.local_access.web_shell_presenter.waiting import ReviewWake
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_RECEIVER_CONTEXT_ID,
    ChannelIncomingText,
    require_channel_message,
)
from branespace.kernel.domain.governance.remote_channels import (
    APPROVAL_ALPHABET,
    MAX_APPROVAL_ATTEMPTS,
    MAX_APPROVAL_SECONDS,
    MAX_REVIEW_UTF8_BYTES,
    RemoteActionBinding,
    RemoteChannelUnavailable,
    RemoteRouteBinding,
    require_identity,
    text_commitment,
)

from .dtos import _GUARD, RemoteApprovalDecision, _Pending


class RemoteApprovalRendezvous:
    """A bounded route/generation-affine holder owned only by Core composition.

    Callers must hold current route and disclosure authority before publishing;
    consumers must apply the result through the original operation's atomic CAS
    with live grants. This holder alone cannot authorize that CAS or any effect.
    """

    def __init__(self, route: RemoteRouteBinding, *, clock=time.monotonic):
        if type(route) is not RemoteRouteBinding:
            raise ValueError("invalid_remote_route")
        self._route = route
        self._clock = clock
        self._condition = Condition()
        self._wake = ReviewWake(self._condition)
        self._pending: _Pending | None = None
        self._revoked = False

    def prepare(
        self,
        binding: RemoteActionBinding,
        review: str,
        *,
        lifetime: float,
        command_prefix="",
    ) -> str:
        if (
            type(binding) is not RemoteActionBinding
            or binding.route != self._route
            or type(review) is not str
            or not review.strip()
            or "\0" in review
            or len(review.encode("utf-8")) > MAX_REVIEW_UTF8_BYTES
            or text_commitment(review) != binding.review_commitment
            or type(lifetime) not in (int, float)
            or not 0 < lifetime <= MAX_APPROVAL_SECONDS
            or command_prefix not in ("", "!brane ")
        ):
            raise RemoteChannelUnavailable("remote_review_unavailable")
        with self._condition:
            if self._revoked or self._pending is not None:
                raise RemoteChannelUnavailable("remote_review_unavailable")
            code = "".join(secrets.choice(APPROVAL_ALPHABET) for _ in range(8))
            self._pending = _Pending(binding, code, self._clock() + lifetime)
            return (
                f"{review}\n\nExpires within {ceil(lifetime)} seconds."
                f"\nApprove once: {command_prefix}/approve {code}"
                f"\nDeny: {command_prefix}/deny {code}"
            )

    def delivered(self, binding: RemoteActionBinding) -> None:
        """Only after every review chunk has an acknowledged durable send result."""
        with self._condition:
            pending = self._current(binding)
            if pending.ready:
                raise RemoteChannelUnavailable("remote_review_already_delivered")
            pending.ready = True

    def offer(
        self,
        *,
        route: RemoteRouteBinding,
        message_id: str,
        code: str,
        decision: str,
    ) -> bool:
        """Accept a candidate only from an already admitted control message.

        The caller records message admission atomically before offering it. The
        operation owner still verifies the exact live action before consumption.
        """
        require_identity(message_id)
        if (
            type(route) is not RemoteRouteBinding
            or type(decision) is not str
            or decision not in ("approve", "deny")
            or type(code) is not str
            or len(code) != 8
            or any(character not in APPROVAL_ALPHABET for character in code)
        ):
            return False
        with self._condition:
            pending = self._pending
            if (
                self._revoked
                or route != self._route
                or pending is None
                or not pending.ready
                or self._clock() >= pending.deadline
                or pending.consumed
                or pending.candidate is not None
                or pending.failed_attempts >= MAX_APPROVAL_ATTEMPTS
            ):
                return False
            if not secrets.compare_digest(code.encode("utf-8"), pending.code.encode("ascii")):
                pending.failed_attempts += 1
                self._wake.signal("decision")
                return False
            pending.candidate = decision
            pending.message_id = message_id
            self._wake.signal("decision")
            return True

    def take(
        self, binding: RemoteActionBinding, *, timeout: float = 0
    ) -> RemoteApprovalDecision | None:
        """One private decision on the original owner's thread; never restartable."""
        if type(timeout) not in (int, float) or not 0 <= timeout <= 1:
            raise ValueError("invalid_remote_wait")
        with self._condition:
            pending = self._current(binding)
            if pending.candidate is None and timeout:
                self._condition.wait(min(timeout, max(0, pending.deadline - self._clock())))
                pending = self._current(binding)
            if not pending.ready or pending.candidate is None:
                return None
            pending.consumed = True
            return RemoteApprovalDecision(
                binding,
                pending.candidate,
                pending.message_id,
                text_commitment(f"/{pending.candidate} {pending.code}"),
                _GUARD,
            )

    def pending_action(self):
        """Snapshot for host control admission; no code or dispatch authority escapes."""
        with self._condition:
            if self._pending is None:
                raise RemoteChannelUnavailable("remote_approval_unavailable")
            pending = self._current(self._pending.binding)
            if not pending.ready:
                raise RemoteChannelUnavailable("remote_approval_unavailable")
            return pending.binding

    def finish(self, binding: RemoteActionBinding) -> None:
        with self._condition:
            if self._pending is not None and self._pending.binding == binding:
                self._pending = None
                self._wake.signal("decision")

    def revoke(self) -> None:
        with self._condition:
            self._revoked = True
            self._pending = None
            self._wake.signal("decision")

    def _current(self, binding):
        pending = self._pending
        if (
            type(binding) is not RemoteActionBinding
            or self._revoked
            or pending is None
            or pending.binding != binding
            or pending.consumed
            or self._clock() >= pending.deadline
            or pending.failed_attempts >= MAX_APPROVAL_ATTEMPTS
        ):
            raise RemoteChannelUnavailable("remote_approval_unavailable")
        return pending

    def __repr__(self):
        return "<private remote approval holder>"

    def __reduce_ex__(self, protocol):
        raise TypeError("remote_approval_not_serializable")


class _ChannelReceiver:
    """Host-owned, bounded intake with revocable custody across provider calls.

    The application supplies the exact mounted release/route/grant revalidator.
    Enqueue is not durable acceptance. The original session or control owner
    records admission in its transaction before performing work.
    """

    context_id = CHANNEL_RECEIVER_CONTEXT_ID

    def __init__(self, *, route, direction, require_current, guard, clock=None):
        if (
            guard is not _GUARD
            or type(route) is not RemoteRouteBinding
            or direction not in ("incoming", "self")
            or not callable(require_current)
        ):
            raise RemoteChannelUnavailable("channel_receiver_unavailable")
        self._route = route
        self._direction = direction
        self._require_current = require_current
        self._clock = clock or (lambda: datetime.now(UTC))
        self._enabled_at = self._clock()
        self._queue = Queue(maxsize=128)
        self._guard = Condition()
        self._revoked = False
        self._observation = None

    @property
    def active(self):
        with self._guard:
            if self._revoked:
                return False
            try:
                if self._require_current(self._route) is False:
                    raise RemoteChannelUnavailable("channel_receiver_revoked")
            except Exception:
                self._revoked = True
                return False
            return True

    def offer(self, message):
        if type(message) is not ChannelIncomingText:
            raise RemoteChannelUnavailable("channel_message_unavailable")
        with self._guard:
            if not self.active:
                raise RemoteChannelUnavailable("channel_receiver_revoked")
            require_channel_message(
                message,
                self._route,
                direction=self._direction,
                not_before=self._enabled_at,
                now=self._clock(),
            )
            try:
                self._queue.put_nowait(message)
            except Full:
                self._revoked = True
                raise RemoteChannelUnavailable("channel_receiver_overflow") from None

    def take(self, *, timeout=0):
        if type(timeout) not in (float, int) or not 0 <= timeout <= 1:
            raise ValueError("invalid_channel_wait")
        if not self.active:
            raise RemoteChannelUnavailable("channel_receiver_revoked")
        try:
            message = self._queue.get(timeout=timeout)
        except Empty:
            return None
        if not self.active:
            raise RemoteChannelUnavailable("channel_receiver_revoked")
        require_channel_message(
            message,
            self._route,
            direction=self._direction,
            not_before=self._enabled_at,
            now=self._clock(),
        )
        return message

    def close(self):
        with self._guard:
            self._revoked = True
            while True:
                try:
                    self._queue.get_nowait()
                except Empty:
                    break

    def __repr__(self):
        return "<private remote channel receiver>"

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_receiver_not_serializable")


def _declared_connection_type(runtime, plugin_id):
    """The provider plugin's single declared connection type in its loaded release.

    Ownership, activation currentness and the default connection are rechecked by
    the host resolver on every use; zero or several declarations bind nothing.
    """
    from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
        DeclaredPluginConnectionTypeCatalog,
    )

    manifests = [
        item.manifest
        for item in runtime._published_activation_candidates or ()
        if item.plugin_id == plugin_id and item.manifest is not None
    ]
    if len(manifests) != 1:
        return None
    declared = DeclaredPluginConnectionTypeCatalog.from_manifests(manifests).connection_types()
    return declared[0].connection_type_id if len(declared) == 1 else None


def _create_channel_receiver(*, route, direction, require_current, clock=None):
    return _ChannelReceiver(
        route=route,
        direction=direction,
        require_current=require_current,
        clock=clock,
        guard=_GUARD,
    )


class _ScopedChannelReceiver:
    __slots__ = ("_call",)

    def __init__(self, call):
        self._call = call

    @property
    def context_id(self):
        return CHANNEL_RECEIVER_CONTEXT_ID

    @property
    def active(self):
        try:
            return self._call(("active", None)) is True
        except Exception:
            return False

    def offer(self, message):
        self._call(("offer", message))

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_receive_not_serializable")

    def __repr__(self):
        return "<scoped channel receive context>"


def scoped_channel_receiver(receiver, operation_scope):
    if type(receiver) is not _ChannelReceiver:
        raise ValueError("channel_receive_unavailable")

    def dispatch(value):
        kind, message = value
        if kind == "active":
            return receiver.active
        if kind == "offer":
            return receiver.offer(message)
        raise ValueError("channel_receive_unavailable")

    return _ScopedChannelReceiver(
        operation_scope.register(dispatch, unavailable_message="channel receive unavailable")
    )


class _ChannelProviderCalls:
    """Dedicated host invocations over one exact mounted provider release.

    This private composition primitive does not itself admit inbound messages or
    grant disclosure. The local setup owner or durable route owner supplies the
    last-moment authority check; no plugin receives this object or its methods.
    """

    def __init__(self, *, home, roots, mounted, plugin_id, _guard):
        from pathlib import Path

        from branespace.app.services.extensions.runtime import MountedPluginRuntime
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _capture_published_runtime_participant,
        )
        from branespace.bootstrap.home.paths import resolve_home

        if _guard is not _GUARD or type(mounted) is not MountedPluginRuntime:
            raise RemoteChannelUnavailable("channel_runtime_unavailable")
        self.home = resolve_home(Path(home))
        self.roots = tuple(Path(root).resolve() for root in roots)
        self.mounted = mounted
        self.plugin_id = require_identity(plugin_id)
        self.runtime = mounted.loading_result_for_host(app_home=self.home, source_roots=self.roots)
        if self.runtime is None:
            raise RemoteChannelUnavailable("channel_runtime_unavailable")
        self.participant = _capture_published_runtime_participant(
            home=self.home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            selected_plugin_ids=(plugin_id,),
            mounted_runtime=mounted,
        )
        if self.participant is None:
            raise RemoteChannelUnavailable("channel_runtime_unavailable")
        publication = self.runtime._publication_metadata
        if publication is None or publication.home != self.home:
            raise RemoteChannelUnavailable("channel_runtime_unavailable")
        self._storage_provider = publication.storage_provider
        self.connection_type_id = _declared_connection_type(self.runtime, self.plugin_id)

    def require_current(self, capability_name, *, runtime_revision=None):
        from .queries import _channel_provider, _require_channel_grant

        # The permission acquisition below also checks this exact publication's
        # complete canonical dependencies. Keep local lifetime on both sides.
        self.participant._require_local_identity(
            runtime_snapshot=self.runtime,
            home=self.home,
            plugin_source_roots=self.roots,
        )
        if self._storage_provider is not self.runtime._publication_metadata.storage_provider:
            raise RemoteChannelUnavailable("channel_runtime_unavailable")
        provider = _channel_provider(
            self.runtime, self.plugin_id, capability_name, runtime_revision=runtime_revision
        )
        _require_channel_grant(
            home=self.home,
            roots=self.roots,
            runtime=self.runtime,
            provider=provider,
            storage_provider=self._storage_provider,
        )
        self.participant._require_local_identity(
            runtime_snapshot=self.runtime,
            home=self.home,
            plugin_source_roots=self.roots,
        )
        if self._storage_provider is not self.runtime._publication_metadata.storage_provider:
            raise RemoteChannelUnavailable("channel_runtime_unavailable")
        return provider

    def invoke(
        self,
        capability_name,
        payload,
        *,
        command_origin,
        require_authority,
        runtime_revision=None,
        receiver=None,
        dispatch=None,
    ):
        from uuid import uuid4

        from branespace.app.services.governance.capabilities.invocations.handler_selection import (
            selected_provider_handler,
        )
        from branespace.app.services.governance.capabilities.invocations.queries import (
            _invoke_provider_handler_membrane,
        )
        from branespace.kernel.domain.capabilities.capability_invocations import (
            CapabilityInvocationRequestEnvelope,
        )
        from branespace.kernel.domain.governance.channel_contracts import validate_channel_payload
        from branespace.kernel.domain.governance.channel_setup_contracts import (
            CHANNEL_SETUP_ACTION_CAPABILITY,
            CHANNEL_SETUP_CAPABILITIES,
            CHANNEL_SETUP_RISKS,
            validate_channel_setup_payload,
        )
        from branespace.kernel.domain.governance.channel_transport import (
            CHANNEL_INSPECT_CAPABILITY,
            CHANNEL_RECEIVE_CAPABILITY,
            CHANNEL_SEND_CAPABILITY,
            CHANNEL_TRANSPORT_CAPABILITIES,
        )
        from branespace.kernel.domain.governance.remote_channels import (
            REMOTE_CHANNEL_COMMAND_ORIGIN,
        )

        from .dtos import _ChannelDispatchCustody, _ChannelInvocationPreparation

        local_setup = capability_name in CHANNEL_SETUP_CAPABILITIES or (
            capability_name == CHANNEL_INSPECT_CAPABILITY
        )
        if (
            capability_name not in CHANNEL_TRANSPORT_CAPABILITIES | CHANNEL_SETUP_CAPABILITIES
            or not callable(require_authority)
            or (capability_name == CHANNEL_RECEIVE_CAPABILITY)
            != (type(receiver) is _ChannelReceiver)
            or (capability_name == CHANNEL_SEND_CAPABILITY)
            != (type(dispatch) is _ChannelDispatchCustody)
            or local_setup
            and command_origin not in ("local.cli", "local.http")
            or not local_setup
            and command_origin != REMOTE_CHANNEL_COMMAND_ORIGIN
        ):
            raise RemoteChannelUnavailable("channel_invocation_unavailable")
        validate = (
            validate_channel_setup_payload
            if capability_name in CHANNEL_SETUP_CAPABILITIES
            else validate_channel_payload
        )
        frozen = validate(capability_name, payload)
        provider = self.require_current(capability_name, runtime_revision=runtime_revision)
        if dispatch is not None:
            from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

            dispatch.claim(provider, text_commitment(canonical_json_bytes(frozen).decode("utf-8")))
        preparation = _ChannelInvocationPreparation(
            self.home,
            "kernel.remote_channels." + capability_name.removeprefix("channel."),
            command_origin,
            self.plugin_id,
            capability_name,
            provider.provider_id,
        )
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id=str(uuid4()),
            command_name=preparation.command_name,
            command_origin=command_origin,
            caller_plugin_id=self.plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider.provider_id,
            selected_provider_id=provider.provider_id,
            selected_provider_plugin_id=self.plugin_id,
            selected_capability_name=capability_name,
            selected_risk_class=CHANNEL_SETUP_RISKS.get(capability_name, "high"),
            payload=frozen,
        )
        handler = selected_provider_handler(
            self.runtime.provider_handlers, request_envelope=envelope
        )
        if handler is None or not handler.accepts_context:
            raise RemoteChannelUnavailable("channel_handler_unavailable")
        observation = None if receiver is None else receiver._observation
        reporter = None if observation is None else observation.reporter(envelope.invocation_id)
        with self.mounted.open_operation_scope() as lifetime:

            def current():
                try:
                    lifetime.ensure_active()
                    if (
                        self.require_current(capability_name, runtime_revision=runtime_revision)
                        != provider
                    ):
                        return False
                    return require_authority() is True
                except Exception:
                    return False

            result = _invoke_provider_handler_membrane(
                storage_provider=self._storage_provider,
                preparation=preparation,
                request_envelope=envelope,
                handler_ref=handler,
                plugin_source_roots=self.roots,
                vault=None,
                enforce_bound_connection_type=True,
                # ADR-170 2026-09-28: transport calls may use only the default
                # connection of the provider's own single declared type; setup
                # calls receive no credentials.
                bound_connection_type_id=(
                    None
                    if capability_name in CHANNEL_SETUP_CAPABILITIES
                    else self.connection_type_id
                ),
                channel_receive_context=receiver,
                operation_authority_guard=current,
                pre_handler_check=lambda: None if current() else "channel_authority_unavailable",
                provider_exception_is_outcome_unknown=capability_name
                in (
                    CHANNEL_SEND_CAPABILITY,
                    CHANNEL_SETUP_ACTION_CAPABILITY,
                ),
                response_validator=lambda value: validate(capability_name, value, response=True),
                _operational_result_reporter=reporter,
            )
        if (
            capability_name == CHANNEL_SETUP_ACTION_CAPABILITY
            and result.invocation_state != "succeeded"
        ):
            return validate(
                capability_name,
                {
                    "schema_version": 1,
                    "state": "outcome_unknown",
                    "reason_code": "native_setup_outcome_unknown",
                    "message": "The native setup result could not be confirmed. Check the Mac before trying again.",
                },
                response=True,
            )
        if result.invocation_state != "succeeded":
            raise RemoteChannelUnavailable("channel_provider_unavailable")
        return result.response_envelope.data

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_owner_not_serializable")

    def __repr__(self):
        return "<private channel provider owner>"


class _ChannelRouteTransport:
    """One canonical enabled route, with durable before-send custody.

    The session/approval owner supplies the canonical source event and approved
    text. This owner cannot create turns, choose a Profile, grant permissions,
    fabricate an approval or publish model output before its original gate.
    """

    def __init__(self, calls, route_id):
        from branespace.kernel.domain.governance.channel_transport import CHANNEL_RECEIVE_CAPABILITY

        from .queries import _channel_records

        if type(calls) is not _ChannelProviderCalls:
            raise RemoteChannelUnavailable("channel_transport_unavailable")
        self.calls = calls
        with _channel_records(calls._storage_provider) as (service, _):
            route = service.route(route_id)
            service.require_active(route_id, route.revision)
        self.route = route
        self._closed = False
        config = route.configuration
        provider = calls.require_current(
            CHANNEL_RECEIVE_CAPABILITY, runtime_revision=config.runtime_revision
        )
        if (
            provider.provider_id != config.provider_id
            or provider.provider_plugin_id != config.plugin_id
        ):
            raise RemoteChannelUnavailable("channel_transport_unavailable")
        self.binding = config.binding(
            revision=route.revision,
            host_generation=calls.mounted.computer_resources.host_generation_id,
        )
        self.receiver = _create_channel_receiver(
            route=self.binding,
            direction=config.direction,
            require_current=lambda _: self.require_current(CHANNEL_RECEIVE_CAPABILITY),
        )

    def require_current(self, capability_name):
        self._current_provider(capability_name)
        return True

    def _current_provider(self, capability_name):
        from .queries import _channel_records

        config = self.route.configuration
        if self._closed:
            raise RemoteChannelUnavailable("channel_transport_closed")
        if self.calls.mounted.computer_resources.host_generation_id != self.binding.host_generation:
            raise RemoteChannelUnavailable("channel_generation_changed")
        provider = self.calls.require_current(
            capability_name, runtime_revision=config.runtime_revision
        )
        with _channel_records(self.calls._storage_provider) as (service, _):
            if service.require_active(config.route_id, self.route.revision) != self.route:
                raise RemoteChannelUnavailable("channel_route_changed")
        return provider

    def _route_payload(self):
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

        config = self.route.configuration
        return {
            "account_id": config.account_id,
            "chat_id": config.chat_id,
            "participant_id": config.participant_id,
            "direction": config.direction,
            "settings_json": canonical_json_bytes(config.transport_settings).decode("utf-8"),
        }

    def listen(self):
        from branespace.kernel.domain.governance.channel_transport import CHANNEL_RECEIVE_CAPABILITY

        from .operational import capture_receive_observation

        try:
            self.require_current(CHANNEL_RECEIVE_CAPABILITY)
            self.receiver._observation = capture_receive_observation(self)
            return self.calls.invoke(
                CHANNEL_RECEIVE_CAPABILITY,
                {"schema_version": 1, "route": self._route_payload()},
                command_origin="remote.channel",
                receiver=self.receiver,
                runtime_revision=self.binding.runtime_revision,
                require_authority=lambda: self.receiver.active,
            )
        finally:
            if not self._closed:
                from .queries import _channel_records

                try:
                    with (
                        _channel_records(self.calls._storage_provider, readonly=False) as (
                            service,
                            transactions,
                        ),
                        transactions.transaction() as scope,
                    ):
                        service.pause_failed_route(
                            self.binding.route_id,
                            expected_revision=self.binding.revision,
                            scope=scope,
                        )
                finally:
                    self.close()

    def receive_admitted(self, session, authority, message, scope):
        observation = self.receiver._observation
        if observation is not None:
            observation.admitted(session, authority, message, scope)

    def turn_admission(self, message):
        from .control import _ChannelTurnAdmission

        return _ChannelTurnAdmission(self, message, guard=_GUARD)

    def send(self, *, source_event_id, purpose, text, chunk=0):
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.governance.channel_contracts import validate_channel_payload
        from branespace.kernel.domain.governance.channel_transport import CHANNEL_SEND_CAPABILITY

        from .dtos import _ChannelDispatchCustody
        from .queries import _channel_records

        provider = self._current_provider(CHANNEL_SEND_CAPABILITY)
        payload = validate_channel_payload(
            CHANNEL_SEND_CAPABILITY,
            {
                "schema_version": 1,
                "route": self._route_payload(),
                "text": text,
            },
        )
        if type(text) is not str:
            # Legacy string subclasses can run code during contract validation.
            # Preserve their original fresh authority boundary before intent.
            provider = self.calls.require_current(
                CHANNEL_SEND_CAPABILITY, runtime_revision=self.binding.runtime_revision
            )
        with (
            _channel_records(self.calls._storage_provider, readonly=False) as (
                service,
                transactions,
            ),
            transactions.transaction() as scope,
        ):
            intent = service.begin_delivery(
                self.binding.route_id,
                expected_revision=self.binding.revision,
                source_event_id=source_event_id,
                purpose=purpose,
                chunk=chunk,
                content=text,
                scope=scope,
            )
        # Exiting the transaction is the acknowledgement. A commit exception
        # never reaches the provider; an existing dispatch never mints custody.
        if not intent.fresh:
            return intent.delivery
        dispatch = _ChannelDispatchCustody(
            provider, text_commitment(canonical_json_bytes(payload).decode("utf-8")), guard=_GUARD
        )
        state = "outcome_unknown"
        try:
            result = self.calls.invoke(
                CHANNEL_SEND_CAPABILITY,
                payload,
                command_origin="remote.channel",
                runtime_revision=self.binding.runtime_revision,
                dispatch=dispatch,
                require_authority=lambda: self.require_current(CHANNEL_SEND_CAPABILITY),
            )
            state = result["state"]
        except Exception:
            # No effect retry, even when the provider's return was malformed or
            # dispatch authority disappeared after the durable intent commit.
            pass
        with (
            _channel_records(self.calls._storage_provider, readonly=False) as (
                service,
                transactions,
            ),
            transactions.transaction() as scope,
        ):
            return service.finish_delivery(intent.delivery.delivery_id, state=state, scope=scope)

    def close_if_drained(self):
        """Retire listener custody atomically with the last received message.

        The host has already fenced tasks and settled dispatch. An offer either
        precedes this check and prevents retirement, or sees revoked custody.
        """
        with self.receiver._guard:
            if self._closed or not self.receiver.active:
                raise RemoteChannelUnavailable("channel_transport_unavailable")
            if not self.receiver._queue.empty():
                return False
            self.close()
            return True

    def close(self):
        self._closed = True
        self.receiver.close()

    def __reduce_ex__(self, protocol):
        raise TypeError("channel_transport_not_serializable")

    def __repr__(self):
        return "<private canonical channel transport>"
