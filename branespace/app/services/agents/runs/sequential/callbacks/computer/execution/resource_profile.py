"""Private ADR-123 computer-resource binding and preparation custody.

The mounted catalog seals ADR-122's direct-supervised binding because both
execution profiles share one provider/resource mount.  A sequential Run must
derive its own profile-specific binding, policy, and limits from that same
mount; the direct profile's policy/limits digests are never reused.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import re
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
from inspect import getattr_static
from pathlib import Path
from threading import RLock, get_ident
from types import FunctionType
from typing import Any, NoReturn

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    MountedComputerResourceCatalog,
    PreparedComputerResource,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterSessionBinding,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
    seal_sequential_run_computer_policy,
    sequential_run_computer_limits_from_direct,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalPacket,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    new_prepared_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_for_t1,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_BINDING_SCHEMA_ID,
    SEQUENTIAL_COMPUTER_EXECUTION_PROFILE,
    validate_sequential_computer_binding,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)

_COMMON_MOUNT_BINDING_FIELDS = (
    "capability_name",
    "host_generation_id",
    "provider_id",
    "provider_plugin_id",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "contract_steward_plugin_id",
    "contract_id",
    "contract_digest",
    "runtime_sidecar_steward_plugin_id",
    "runtime_sidecar_contract_id",
    "runtime_sidecar_contract_digest",
    "resource_reference",
    "provider_resource_id",
    "resource_descriptor_revision",
    "resource_descriptor_digest",
    "physical_resource_lock_id",
    "principal_class",
    "principal_digest",
    "trust_class",
    "containment",
)
_PROFILE_PREPARATION_GUARD = object()
_CHALLENGE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialRunWebPresenterContext:
    """Exact host-owned Web presenter custody retained for later approvals."""

    registry: InMemoryWebShellPresenterRegistry = field(repr=False)
    session: WebShellPresenterSessionBinding
    shell_origin: str

    def __post_init__(self) -> None:
        if (
            type(self.registry) is not InMemoryWebShellPresenterRegistry
            or type(self.session) is not WebShellPresenterSessionBinding
            or type(self.shell_origin) is not str
            or self.session.shell_origin != self.shell_origin
        ):
            raise TypeError("sequential Web presenter context is invalid.")

    def __repr__(self) -> str:
        return "<sequential Web presenter context material=redacted>"


class SequentialRunComputerResourcePreparation:
    """Process-local custody of one mounted resource under ADR-123 values."""

    __slots__ = (
        "_binding",
        "_app_home",
        "_catalog",
        "_challenge_token",
        "_delegation_id",
        "_limits",
        "_lock",
        "_operation_id",
        "_owner_thread_id",
        "_policy",
        "_prepared_resource",
        "_web_presenter",
        "_remote_presenter",
        "_channel_grant_review",
        "_used",
        "_storage_provider",
        "_storage_history",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        storage_provider,
        storage_history,
        catalog: MountedComputerResourceCatalog,
        prepared_resource: PreparedComputerResource,
        binding: Mapping[str, Any],
        policy: SequentialRunComputerPolicy,
        limits: SequentialRunComputerLimits,
        challenge_token: str,
        delegation_id: str | None,
        operation_id: str | None,
        lock: RLock,
        web_presenter: _SequentialRunWebPresenterContext | None,
        remote_presenter=None,
        channel_grant_review=None,
    ) -> None:
        if _guard is not _PROFILE_PREPARATION_GUARD:
            raise TypeError("sequential computer resource preparations must be host-minted.")
        self._owner_thread_id = get_ident()
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._storage_history = storage_history
        self._catalog = catalog
        self._prepared_resource = prepared_resource
        self._binding = binding
        self._policy = policy
        self._limits = limits
        self._challenge_token = _canonical_challenge_token(challenge_token)
        if (delegation_id is None) != (operation_id is None):
            raise ValueError("computer operation identity is incomplete.")
        self._delegation_id = delegation_id
        self._operation_id = operation_id
        self._lock = lock
        self._web_presenter = web_presenter
        self._remote_presenter = remote_presenter
        self._channel_grant_review = channel_grant_review
        self._used = False

    @property
    def binding(self) -> Mapping[str, Any]:
        self._require_thread()
        return self._binding

    @property
    def policy(self) -> SequentialRunComputerPolicy:
        self._require_thread()
        return self._policy

    @property
    def limits(self) -> SequentialRunComputerLimits:
        self._require_thread()
        return self._limits

    @property
    def provider_limits(self) -> ComputerExecutionLimits:
        self._require_thread()
        return self._prepared_resource.mounted_resource.descriptor.limits

    @property
    def physical_resource_lock_id(self) -> str:
        self._require_thread()
        return self._prepared_resource.physical_resource_lock_id

    @property
    def contract_id(self) -> str:
        self._require_thread()
        return self._binding["contract_id"]

    @property
    def safe_resource_descriptor(self) -> Mapping[str, Any]:
        self._require_thread()
        return self._prepared_resource.mounted_resource.descriptor.payload

    @property
    def operation_id(self) -> str | None:
        self._require_thread()
        return self._operation_id

    @property
    def operation_presenter_session_id(self) -> str | None:
        """Return the exact T0 presenter selection without returning key custody."""

        self._require_thread()
        if self._remote_presenter is not None:
            return self._remote_presenter.session.presenter_session_id
        context = self._web_presenter
        return None if context is None else context.session.presenter_session_id

    def _direct_binding_for_currentness(self) -> ComputerExecutionBinding:
        """Immutable metadata only; cancellation may inspect it on its own thread."""
        with self._lock:
            return self._prepared_resource.binding

    def _prepared_resource_for_currentness(self) -> PreparedComputerResource:
        self._require_thread()
        return self._prepared_resource

    def _challenge_token_for_currentness(self) -> str:
        """Return the sealed token value only to the private composition gate."""

        self._require_thread()
        return self._challenge_token

    def _web_presenter_context_for_operation_approval(
        self,
    ) -> _SequentialRunWebPresenterContext | None:
        """Return retained host custody only to the private operation presenter seam."""

        self._require_thread()
        return self._web_presenter

    def _remote_presenter_context_for_operation_approval(self):
        self._require_thread()
        return self._remote_presenter

    def _revoke_initial_challenge_preparation(self) -> None:
        """Revoke this exact pre-consumption mounted owner idempotently."""

        with self._lock:
            if self._used:
                return
            prepared_resource = self._prepared_resource
            self._catalog.revoke_prepared_resource_for_challenge(prepared_resource)
            self._used = True

    def _fresh_operation_from(
        self,
        *,
        prepared_resource: PreparedComputerResource,
        delegation_id: str | None,
        operation_id: str | None,
        lock: RLock,
    ) -> SequentialRunComputerResourcePreparation:
        """Rebind locally after the Run owner validates policy and fresh resource metadata."""

        self._require_thread()
        if self._channel_grant_review is not None:
            raise RuntimeError("channel_grant_review_is_not_execution_authority")
        if prepared_resource.binding != self._prepared_resource.binding:
            raise RuntimeError("sequential computer resource profile changed.")
        return SequentialRunComputerResourcePreparation(
            _guard=_PROFILE_PREPARATION_GUARD,
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            storage_history=self._storage_history,
            catalog=self._catalog,
            prepared_resource=prepared_resource,
            binding=self._binding,
            policy=self._policy,
            limits=self._limits,
            challenge_token=self._challenge_token,
            delegation_id=delegation_id,
            operation_id=operation_id,
            lock=lock,
            web_presenter=self._web_presenter,
            remote_presenter=self._remote_presenter,
        )

    def freeze_into(
        self,
        *,
        handoff: ComputerResourceOperationHandoff,
        durable_quarantined_physical_resource_lock_ids: tuple[str, ...],
    ) -> None:
        """Freeze the exact operation-bound preparation once."""

        self._require_thread()
        if type(handoff) is not ComputerResourceOperationHandoff:
            raise TypeError("computer resource operation handoff is invalid.")
        with self._lock:
            if self._used or self._operation_id is None:
                raise RuntimeError("sequential computer resource preparation is unavailable.")
            self._used = True
            self._catalog.freeze_prepared_resource(
                preparation=self._prepared_resource,
                operation_id=self._operation_id,
                durable_quarantined_physical_resource_lock_ids=durable_quarantined_physical_resource_lock_ids,
                handoff=handoff,
            )

    def operation_request_commitment(
        self,
        *,
        allowance_ordinal: int,
        request: ComputerExecutionRequest,
    ) -> str:
        """Commit one exact operation without exposing the Run challenge token."""

        self._require_thread()
        if self._operation_id is None or self._delegation_id is None:
            raise RuntimeError("sequential computer resource preparation is unavailable.")
        return sequential_run_computer_operation_request_commitment(
            challenge_token=self._challenge_token,
            operation_id=self._operation_id,
            delegation_id=self._delegation_id,
            allowance_ordinal=allowance_ordinal,
            request=request,
        )

    def create_operation_approval(
        self,
        *,
        delegation: SequentialRunDelegation,
        approval_id: str,
        worker_generation_id: str,
        callback_ordinal: int,
        predicate_ordinal: int,
        presenter_nonce: str,
        issued_at: str,
        request: ComputerExecutionRequest,
    ) -> tuple[
        SequentialComputerOperationApprovalPacket,
        SequentialComputerOperationApproval,
    ]:
        """Seal one CLI or Web T0 packet without exposing private authority."""

        self._require_thread()
        operation_id = self._operation_id
        if operation_id is None or self._delegation_id != delegation.delegation_id:
            raise RuntimeError("sequential computer resource preparation is unavailable.")
        request_commitment = self.operation_request_commitment(
            allowance_ordinal=delegation.next_allowance_ordinal,
            request=request,
        )
        context = self._web_presenter
        if context is not None and (
            context.registry.resolve_active_successor(
                presenter_session_id=context.session.presenter_session_id,
                shell_origin=context.shell_origin,
                actor_id=context.session.actor_id,
                authority_scope=context.session.authority_scope,
                host_generation_id=context.session.host_generation_id,
            )
            is None
        ):
            raise RuntimeError("Web computer operation presenter session is unavailable.")
        presenter_session_id = None if context is None else context.session.presenter_session_id
        presenter_session_expires_at = None if context is None else context.session.expires_at
        if self._remote_presenter is not None:
            remote = self._remote_presenter
            remote.require_current()
            if (
                remote.presenter is None
                or remote.presenter.run_id != delegation.scope.payload["run_id"]
            ):
                raise RuntimeError("remote computer presenter is unavailable.")
            presenter_session_id = remote.session.presenter_session_id
            presenter_session_expires_at = remote.session.expires_at
        plan = build_sequential_computer_operation_approval_plan(
            delegation=delegation,
            approval_id=approval_id,
            worker_generation_id=worker_generation_id,
            callback_ordinal=callback_ordinal,
            predicate_ordinal=predicate_ordinal,
            operation_id=operation_id,
            operation_request_commitment=request_commitment,
            resource_reference=self._binding["resource_reference"],
            presenter_session_id=presenter_session_id,
            presenter_nonce=presenter_nonce,
            issued_at=issued_at,
            request=request,
            presenter_session_expires_at=presenter_session_expires_at,
        )
        packet = build_sequential_computer_operation_approval_packet(
            plan,
            challenge_token=self._challenge_token,
        )
        approval = new_prepared_sequential_computer_operation_approval(
            packet,
            challenge_token=self._challenge_token,
            delegation=delegation,
            presenter_session_expires_at=presenter_session_expires_at,
        )
        return packet, approval

    def create_cli_operation_approval(
        self,
        **kwargs: Any,
    ) -> tuple[
        SequentialComputerOperationApprovalPacket,
        SequentialComputerOperationApproval,
    ]:
        """Compatibility alias retained for existing CLI-only callers."""

        if (
            self._web_presenter is not None
            or self._remote_presenter is not None
            or self._channel_grant_review is not None
        ):
            raise RuntimeError("CLI computer operation approval is unavailable.")
        return self.create_operation_approval(**kwargs)

    def validate_operation_approval_for_t1(
        self,
        *,
        approval: SequentialComputerOperationApproval,
        packet: SequentialComputerOperationApprovalPacket,
        delegation: SequentialRunDelegation,
        request: ComputerExecutionRequest,
        observed_at: str,
    ) -> None:
        """Revalidate one approved packet under a fresh operation preparation."""

        self._require_thread()
        operation_id = self._operation_id
        if operation_id is None or self._delegation_id != delegation.delegation_id:
            raise RuntimeError("sequential computer resource preparation is unavailable.")
        plan = packet.plan.payload
        request_commitment = self.operation_request_commitment(
            allowance_ordinal=delegation.next_allowance_ordinal,
            request=request,
        )
        if (
            plan["operation_id"] != operation_id
            or plan["request"] != request.payload
            or plan["resource_reference"] != self._binding["resource_reference"]
            or not hmac.compare_digest(
                plan["operation_request_commitment"],
                request_commitment,
            )
        ):
            raise RuntimeError("computer operation approval changed before T1.")
        context = self._web_presenter
        expiry = None if context is None else context.session.expires_at
        if self._remote_presenter is not None:
            self._remote_presenter.require_current()
            expiry = self._remote_presenter.session.expires_at
        validate_sequential_computer_operation_approval_for_t1(
            approval,
            packet=packet,
            delegation=delegation,
            challenge_token=self._challenge_token,
            observed_at=observed_at,
            presenter_session_expires_at=expiry,
        )

    def validate_cli_operation_approval_for_t1(
        self,
        **kwargs: Any,
    ) -> None:
        """Compatibility alias retained for existing CLI-only callers."""

        if (
            self._web_presenter is not None
            or self._remote_presenter is not None
            or self._channel_grant_review is not None
        ):
            raise RuntimeError("CLI computer operation approval is unavailable.")
        self.validate_operation_approval_for_t1(**kwargs)

    def retain_process_local_quarantine(self) -> None:
        """Fence every mounted alias after process-local operation uncertainty."""

        self._require_thread()
        with self._lock:
            self._used = True
            self._catalog.retain_process_local_quarantine(self._prepared_resource)

    def __repr__(self) -> str:
        return "<sequential Run computer resource preparation>"

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential computer resource preparation is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("sequential computer resource preparation is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential computer resource preparation is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential computer resource preparation is nonserializable.")

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(
                "sequential computer resource preparation belongs to another thread."
            )


def prepare_sequential_run_computer_resource(
    *,
    app_home: Path,
    catalog: MountedComputerResourceCatalog,
    prepared_resource: PreparedComputerResource,
    presenter_id: str,
    approval_method: str,
    predicate_count: int,
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    challenge_token: str,
    delegation_id: str | None = None,
    operation_id: str | None = None,
    lock: RLock | None = None,
    web_presenter: _SequentialRunWebPresenterContext | None = None,
    remote_presenter=None,
    channel_grant_review=None,
    storage_provider,
    _storage_session=None,
) -> SequentialRunComputerResourcePreparation:
    """Derive exact ADR-123 values from one freshly mounted ADR-122 resource."""

    home = resolve_home(app_home)
    if (
        type(catalog) is not MountedComputerResourceCatalog
        or type(prepared_resource) is not PreparedComputerResource
    ):
        raise TypeError("sequential computer resource preparation is invalid.")
    direct = prepared_resource.binding
    if type(direct) is not ComputerExecutionBinding:
        raise TypeError("mounted computer binding is invalid.")
    if storage_provider is None:
        raise TypeError("computer resource preparation requires selected runtime storage.")
    provider = storage_provider
    with ExitStack() as reads:
        if _storage_session is None:
            owner = reads.enter_context(provider.phase_session(readonly=True))
            session, history = reads.enter_context(owner.admitted_read())
        else:
            # Only local host construction joins a caller-owned read. Remote
            # presenter callbacks retain their independent current boundary.
            if remote_presenter is not None or channel_grant_review is not None:
                raise ValueError("remote computer preparation requires its own read")
            session, history = _storage_session, _storage_session.admitted_history
            session.require_coherent_read()
        session.computer_delegation_policy.inspect().policy.require_permits(
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
        )
    descriptor = prepared_resource.mounted_resource.descriptor
    platform_family = "windows" if direct.platform_family == "windows" else "posix"
    limits = sequential_run_computer_limits_from_direct(
        descriptor.limits,
        platform_family=direct.platform_family,
    )
    policy = seal_sequential_run_computer_policy(
        presenter_id=presenter_id,
        approval_method=approval_method,
        limits=limits,
        predicate_count=predicate_count,
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        remote_channel=None if remote_presenter is None else remote_presenter.context,
        remote_actor_id=None if channel_grant_review is None else channel_grant_review.actor_id,
    )
    exact_challenge_token = _canonical_challenge_token(challenge_token)
    binding = validate_sequential_computer_binding(
        {
            "schema_id": SEQUENTIAL_COMPUTER_BINDING_SCHEMA_ID,
            "schema_version": 1,
            "profile_id": SEQUENTIAL_COMPUTER_EXECUTION_PROFILE,
            **{
                field_name: getattr(direct, field_name)
                for field_name in _COMMON_MOUNT_BINDING_FIELDS
            },
            "platform_family": platform_family,
            "policy_digest": policy.digest,
            "limits_digest": limits.digest,
        }
    )
    presenter_pair = (presenter_id, approval_method)
    web_pair = (
        SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    )
    if (web_presenter is not None) != (presenter_pair == web_pair):
        raise ValueError("sequential presenter custody does not match its policy.")
    from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
    from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
        REMOTE_RUN_APPROVAL_METHOD,
        REMOTE_RUN_PRESENTER_ID,
    )

    if (remote_presenter is not None or channel_grant_review is not None) != (
        presenter_pair == (REMOTE_RUN_PRESENTER_ID, REMOTE_RUN_APPROVAL_METHOD)
    ):
        raise ValueError("remote computer presenter does not match its policy.")
    if channel_grant_review is not None:
        from branespace.app.services.governance.remote_channels.setup import _ChannelGrantReview

        if (
            type(channel_grant_review) is not _ChannelGrantReview
            or remote_presenter is not None
            or web_presenter is not None
            or channel_grant_review.home != home
            or channel_grant_review.host_generation != binding["host_generation_id"]
        ):
            raise ValueError("channel grant review is unavailable.")
        channel_grant_review.require_current()
    if remote_presenter is not None:
        if (
            type(remote_presenter) is not _RemoteTurnAuthority
            or web_presenter is not None
            or remote_presenter.home != home
            or remote_presenter.route.host_generation != binding["host_generation_id"]
        ):
            raise ValueError("remote computer presenter is unavailable.")
        remote_presenter.require_current()
    if web_presenter is not None and (
        type(web_presenter) is not _SequentialRunWebPresenterContext
        or web_presenter.session.host_generation_id != binding["host_generation_id"]
    ):
        raise ValueError("sequential Web presenter generation is unavailable.")
    return SequentialRunComputerResourcePreparation(
        _guard=_PROFILE_PREPARATION_GUARD,
        app_home=home,
        storage_provider=provider,
        storage_history=history,
        catalog=catalog,
        prepared_resource=prepared_resource,
        binding=binding,
        policy=policy,
        limits=limits,
        challenge_token=exact_challenge_token,
        delegation_id=delegation_id,
        operation_id=operation_id,
        lock=RLock() if lock is None else lock,
        web_presenter=web_presenter,
        remote_presenter=remote_presenter,
        channel_grant_review=channel_grant_review,
    )


SequentialComputerOperationPreparation = SequentialRunComputerResourcePreparation


def _canonical_challenge_token(value: Any) -> str:
    if type(value) is not str or _CHALLENGE_TOKEN_PATTERN.fullmatch(value) is None:
        raise ValueError("sequential challenge token is invalid.")
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except ValueError, binascii.Error:
        raise ValueError("sequential challenge token is invalid.") from None
    if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=") != value:
        raise ValueError("sequential challenge token is invalid.")
    return value


def sequential_run_computer_resource_matches_profile(
    preparation: SequentialRunComputerResourcePreparation,
    *,
    binding: Mapping[str, Any],
    policy: SequentialRunComputerPolicy,
    limits: SequentialRunComputerLimits,
) -> bool:
    """Require exact run values and common mount/provider identity."""

    try:
        if (
            type(preparation) is not SequentialRunComputerResourcePreparation
            or type(policy) is not SequentialRunComputerPolicy
            or type(limits) is not SequentialRunComputerLimits
        ):
            return False
        # This comparison conveys no resource, token or execution custody.
        with preparation._lock:
            observed = preparation._binding
            observed_policy, observed_limits = preparation._policy, preparation._limits
        expected = validate_sequential_computer_binding(binding)
        return (
            observed == expected
            and observed_policy == policy
            and observed_limits == limits
            and observed["policy_digest"] == policy.digest
            and observed["limits_digest"] == limits.digest
        )
    except Exception:
        return False


# Exact host methods used by closed preparation reads, including inherited
# custody validators. These pins describe code, never retained authority.
_PREPARATION_DISPATCH = tuple(
    (
        kind,
        tuple(
            (name, value)
            for name, value in vars(kind).items()
            if isinstance(value, (FunctionType, staticmethod, classmethod, property))
        )
        + (
            tuple(
                (name, getattr_static(kind, name))
                for name in (
                    "_require_live_preparation_locked",
                    "_require_current_challenge_runtime_identity_locked",
                )
            )
            if kind is MountedComputerResourceCatalog
            else ()
        ),
    )
    for kind in (SequentialRunComputerResourcePreparation, MountedComputerResourceCatalog)
)


__all__: tuple[str, ...] = ()
