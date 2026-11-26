"""Exact pre-Run grants for an already prepared finite tool Profile.

The host supplies actual Profile and computer preparation custody. Public
commands accept opaque selectors only. This owner neither creates a Run nor
approves an operation; each leaf retains its independent authority.
"""

from __future__ import annotations

import math
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from inspect import getattr_static
from pathlib import Path
from threading import Event, current_thread

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesToolsChanged,
    PreparedFunctionToolRunRoles,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    function_tool_context_scope,
)
from branespace.app.services.agents.tools.authority.grants import read_current_grant_set
from branespace.app.services.agents.tools.authority.leaf import (
    prepared_function_tool_leaves,
    require_captured_remote_destinations,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileToolsChanged,
    PreparedFunctionToolProfile,
)
from branespace.app.services.agents.tools.preparation.storage import profile_read_session
from branespace.app.services.models.context.provider import read_compaction_selection
from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_revision
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.authority.scopes import ToolUseAuthorityScope
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
)

from .function_tool_dependencies import (
    FunctionToolLeafDependents,
    read_function_tool_leaf_dependents,
)
from .function_tool_grant_storage import (
    grant_read,
    grant_validation,
    grant_writer,
    initialize_requirements,
    publish_inspection,
    require_receipt,
)

_PREFIX = "kernel.agent_tools.profile_grants."
_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(_PREFIX + action, ("local.cli", "local.http"))
        for action in ("authorize_all", "revoke")
    )
)
_LIFETIME_SECONDS = 60
_MAX_SNAPSHOTS = 16


class FunctionToolAuthorityUnavailable(RuntimeError):
    """Content-free failed preparation or command, never a tool settlement."""


class FunctionToolAuthorityToolsChanged(FunctionToolAuthorityUnavailable):
    """The saved catalog lineage requires Profile review, not another grant."""


class FunctionToolAuthorityCatalogExpired(FunctionToolAuthorityUnavailable):
    """The saved tool catalog needs an explicit refresh before grant review."""


class FunctionToolAuthorityConflict(FunctionToolAuthorityUnavailable):
    """An exact requirement, revision, or idempotency coordinate changed."""


class FunctionToolAuthorityOutcomeUnknown(FunctionToolAuthorityUnavailable):
    """The local grant transaction could not be acknowledged; inspect before retrying."""


@dataclass(frozen=True, slots=True)
class FunctionToolGrantRequirement:
    requirement_id: str
    role: str
    grant: ScopedPermissionGrant
    grant_status: str
    grant_revision: int | None
    tool_binding_id: str | None
    destination: str
    effect_class: str
    data_egress_class: str
    operation_approval_class: str | None
    # Exact grants are shared authority, including with other saved Profiles.
    # This is deliberately not a claim that revocation affects only this row.
    revocation_scope: str = "all_exact_grant_dependents"
    authentication_class: str | None = None


@dataclass(frozen=True, slots=True)
class FunctionToolGrantInspection:
    grant_requirements_snapshot_id: str
    preset_id: str
    preset_revision: str
    binding_digest: str
    requirements: tuple[FunctionToolGrantRequirement, ...]
    expires_in_seconds: int
    compaction_configuration_revision: str | None = None


@dataclass(frozen=True, slots=True)
class FunctionToolAuthorityMutationResult:
    preset_id: str
    preset_revision: str
    operation: str
    duplicate: bool
    grant_states: tuple[
        tuple[ScopedPermissionGrant, ScopedPermissionGrantRecord | None, int | None], ...
    ] = ()


@dataclass(frozen=True, slots=True, repr=False)
class _Requirement:
    view: FunctionToolGrantRequirement
    request: ScopedPermissionGrantRequest


@dataclass(frozen=True, slots=True, repr=False)
class _Snapshot:
    identity: str
    requirements: tuple[_Requirement, ...]
    deadline: float


@dataclass(frozen=True, slots=True, repr=False)
class _DetachedFunctionToolGrantReview:
    """Reviewed grant data only; no preparation, pin, handler or Run custody."""

    home: Path
    preset_id: str
    preset_revision: str
    snapshot: _Snapshot
    owner_thread: object
    storage_provider: ConversationStorageProvider
    history: CoreHistoryAdmission


class FunctionToolProfileAuthority:
    """One host-affine prepared Profile; bounded immutable requirement snapshots.

    Grant writes revalidate the full prepared binding and every observed canonical
    grant revision in one write transaction. Revocation withdraws a captured exact
    grant even when its provider or Profile has since become stale. A replayed
    command acknowledges the old mutation and never renews revoked authority.
    """

    def __init__(
        self,
        *,
        profile: PreparedFunctionToolProfile,
        computer: SequentialRunComputerResourcePreparation,
        memory=None,
        monotonic=time.monotonic,
    ) -> None:
        with _boundary():
            if (
                type(profile) is not PreparedFunctionToolProfile
                or type(computer) is not SequentialRunComputerResourcePreparation
            ):
                raise FunctionToolAuthorityUnavailable("tool_profile_leaf_scope_unavailable")
            self._initialize(
                profile,
                computer,
                memory,
                monotonic,
                profile.bind(computer=computer, memory=memory),
            )

    @classmethod
    def from_initial_consent(
        cls,
        prepared,
        *,
        monotonic=time.monotonic,
        _storage_session=None,
        _readiness=None,
    ):
        """Derive requirements; the capture owner admits consent before release."""
        from branespace.app.services.agents.runs.function_tools.preparation.initial import (
            PreparedFunctionToolInitialConsent,
        )

        with _boundary():
            if type(prepared) is not PreparedFunctionToolInitialConsent:
                raise FunctionToolAuthorityUnavailable("tool_profile_leaf_scope_unavailable")
            # This factory publishes no inspection, grant or execution authority.
            # Its sole host caller checks complete consent after acquiring facts.
            prepared.profile._require_captured_binding(
                prepared.binding,
                computer=prepared.computer,
                memory=prepared.memory,
                storage_session=_storage_session,
            )
            authority = cls.__new__(cls)
            authority._initialize(
                prepared.profile,
                prepared.computer,
                prepared.memory,
                monotonic,
                prepared.binding,
                _initial_capture=True,
                **({} if _storage_session is None else {"_storage_session": _storage_session}),
                **({} if _readiness is None else {"_readiness": _readiness}),
            )
            return authority

    @classmethod
    def from_prepared_roles(cls, roles: PreparedFunctionToolRunRoles, *, monotonic=time.monotonic):
        """Reuse exact local role metadata; inspection still revalidates before publication."""
        with _boundary():
            if type(roles) is not PreparedFunctionToolRunRoles:
                raise FunctionToolAuthorityUnavailable("tool_profile_leaf_scope_unavailable")

            def construct():
                roles._require_context_current()
                authority = cls.__new__(cls)
                authority._initialize(
                    roles.profile, roles.computer, roles.memory, monotonic, roles.binding
                )
                return authority

            return roles._scope._run_while_active(construct)

    def _initialize(
        self,
        profile,
        computer,
        memory,
        monotonic,
        binding,
        *,
        _storage_session=None,
        _readiness=None,
        _initial_capture=False,
    ):
        initialize_requirements(
            self,
            profile,
            computer,
            memory,
            monotonic,
            binding,
            storage_session=_storage_session,
            readiness=_readiness,
            initial_capture=_initial_capture,
        )

    def _initialize_metadata(self, home, preset_id, preset_revision, monotonic, provider, history):
        if type(history) is not CoreHistoryAdmission or not callable(
            getattr(provider, "session", None)
        ):
            raise ValueError("tool_profile_storage_unavailable")
        self._storage_provider, self._history = provider, history
        self._home, self._preset_id, self._preset_revision = home, preset_id, preset_revision
        self._clock = monotonic
        self._owner_thread = current_thread()
        self._closed = Event()
        self._busy = False
        self._snapshots: dict[str, _Snapshot] = {}
        self._profile = self._computer = self._memory = self._binding = None
        self._memory_children = None
        self._memory_child_currentness = None
        self._requirements = ()
        self._compaction_selection = None

    def _detach_review(self, snapshot_id):
        with self._entry():
            snapshot = self._snapshots[snapshot_id]
            self._require_deadline(snapshot)
            return _DetachedFunctionToolGrantReview(
                self._home,
                self._preset_id,
                self._preset_revision,
                snapshot,
                self._owner_thread,
                self._storage_provider,
                self._history,
            )

    @classmethod
    def _from_detached_review(cls, review, *, monotonic):
        """Permit only old-key revocation and completed-command inspection."""
        with _boundary():
            if (
                type(review) is not _DetachedFunctionToolGrantReview
                or review.owner_thread is not current_thread()
            ):
                raise ValueError
            authority = cls.__new__(cls)
            authority._initialize_metadata(
                review.home,
                review.preset_id,
                review.preset_revision,
                monotonic,
                review.storage_provider,
                review.history,
            )
            authority._require_deadline(review.snapshot)
            authority._snapshots[review.snapshot.identity] = review.snapshot
            return authority

    def _adopt_review(self, review):
        """Join fresh roles to exactly the reviewed requests; retain old CAS/deadline."""
        with self._entry():
            if (
                type(review) is not _DetachedFunctionToolGrantReview
                or review.owner_thread is not self._owner_thread
                or review.history != self._history
                or (review.home, review.preset_id, review.preset_revision)
                != (self._home, self._preset_id, self._preset_revision)
                or self._profile is None
                or tuple(_reviewed_requirement(item) for item in self._requirements)
                != tuple(_reviewed_requirement(item) for item in review.snapshot.requirements)
            ):
                raise FunctionToolAuthorityConflict("tool_profile_review_changed")
            self._require_deadline(review.snapshot)
            self._snapshots[review.snapshot.identity] = review.snapshot

    def inspect(self) -> FunctionToolGrantInspection:
        with self._entry(), self._profile.mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(self._inspect)

    def _inspect(self):
        self._expire()
        if len(self._snapshots) >= _MAX_SNAPSHOTS:
            raise FunctionToolAuthorityUnavailable("tool_profile_requirement_capacity")
        with self._read_session() as session:
            self._require_current(session)
            states = self._read_states(session.scoped_permissions, self._requirements)
        return publish_inspection(self, states)

    def leaf_dependents(
        self,
        *,
        requirement_id: str,
        limit: int = 50,
        after_preset_id: str | None = None,
    ) -> FunctionToolLeafDependents:
        """Inspect captured shared leaf impact even if live preparation became stale."""
        with self._entry():
            require_correlation_id(requirement_id)
            snapshot, requirements = self._select(
                "revoke",
                {
                    "expected_preset_revision": self._preset_revision,
                    "requirement_id": requirement_id,
                },
            )
            requirement = requirements[0].view
            if requirement.role != "leaf_effect":
                raise FunctionToolAuthorityUnavailable("tool_profile_dependency_not_remote_leaf")
            with self._read_session() as session:
                result = read_function_tool_leaf_dependents(
                    store=session.agent_profile_presets,
                    grant=requirement.grant,
                    limit=limit,
                    after_preset_id=after_preset_id,
                )
            self._require_deadline(snapshot)
            return result

    def authorize_all(
        self,
        *,
        grant_requirements_snapshot_id: str,
        expected_preset_revision: str,
        idempotency_key: str,
        command_origin: str | None,
        require_review_current: Callable[..., None] | None = None,
    ) -> FunctionToolAuthorityMutationResult:
        _admit("authorize_all", command_origin)
        with self._entry():
            payload = self._payload(
                expected_preset_revision, snapshot_id=grant_requirements_snapshot_id
            )
            # A completed duplicate is read-only and requires no live provider.
            duplicate = self._completed("authorize_all", command_origin, idempotency_key, payload)
            if duplicate:
                return self._result("authorize_all", expected_preset_revision, True)
            with self._profile.mounted_runtime.open_operation_scope() as operation:
                return operation._run_while_active(
                    lambda: self._mutate(
                        "authorize_all",
                        command_origin,
                        idempotency_key,
                        payload,
                        require_review_current,
                    )
                )

    def _completed_authorize_all(
        self,
        *,
        grant_requirements_snapshot_id,
        expected_preset_revision,
        idempotency_key,
        command_origin,
    ):
        """Read the original command before reacquiring any live preparation."""
        _admit("authorize_all", command_origin)
        with self._entry():
            payload = self._payload(
                expected_preset_revision, snapshot_id=grant_requirements_snapshot_id
            )
            if self._completed("authorize_all", command_origin, idempotency_key, payload):
                return self._result("authorize_all", expected_preset_revision, True)
            return None

    def revoke(
        self,
        *,
        requirement_id: str,
        expected_preset_revision: str,
        expected_grant_revision: int | None,
        idempotency_key: str,
        command_origin: str | None,
    ) -> FunctionToolAuthorityMutationResult:
        _admit("revoke", command_origin)
        with self._entry():
            if expected_grant_revision is not None and (
                type(expected_grant_revision) is not int or not 1 <= expected_grant_revision < 2**63
            ):
                raise ValueError
            payload = self._payload(
                expected_preset_revision,
                requirement_id=requirement_id,
                expected_grant_revision=expected_grant_revision,
            )
            return self._mutate("revoke", command_origin, idempotency_key, payload)

    def _mutate(self, action, origin, key, payload, require_review_current=None):
        idempotency_scope, digest = self._command(action, origin, key, payload)
        now = datetime.now(UTC)
        timestamps = {
            "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        duplicate = False
        grant_states = ()
        with grant_writer(self._storage_provider, self._history) as (session, scope):
            grants = session.scoped_permissions
            service = ScopedPermissionGrantService(
                grants=grants, events=session.events, transactions=session
            )
            idempotency = session.idempotency
            session.require_participants(scope)
            session.history.require_current(self._history, scope=scope)
            reservation = idempotency.reserve(
                scope=idempotency_scope,
                idempotency_key=key,
                request_digest=digest,
                selected_provider_id=None,
                invocation_id=None,
                **timestamps,
            )
            if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                duplicate = True
            elif reservation.state is not CommandIdempotencyReservationState.RESERVED:
                raise FunctionToolAuthorityConflict("tool_profile_idempotency_conflict")
            else:
                snapshot, requirements = self._select(action, payload)
                before = self._read_states(grants, requirements)
                self._require_revisions(action, payload, requirements, before)
                if require_review_current is not None:
                    with grant_validation(session, scope):
                        require_review_current(storage_session=session)
                if action == "authorize_all":
                    with grant_validation(session, scope):
                        self._require_current(session, scope)
                    service.grant_many_in_current_transaction(
                        scope=scope,
                        requests=tuple(item.request for item in requirements),
                        actor_id="local.node.operator",
                    )
                    with grant_validation(session, scope):
                        self._require_current(session, scope)
                else:
                    service.revoke_in_current_transaction(
                        scope=scope,
                        **asdict(requirements[0].request.grant),
                        actor_id="local.node.operator",
                    )
                after = self._read_states(grants, requirements)
                if any(
                    (record is None or record.status.value != "active")
                    if action == "authorize_all"
                    else (record is not None and record.status.value != "revoked")
                    for record, _ in after
                ):
                    raise FunctionToolAuthorityUnavailable("tool_profile_grant_state_unconfirmed")
                grant_states = tuple(
                    (item.request.grant, record, revision)
                    for item, (record, revision) in zip(requirements, after, strict=True)
                )
                self._require_deadline(snapshot)
                if require_review_current is not None:
                    with grant_validation(session, scope):
                        require_review_current(storage_session=session)
                receipt = idempotency.complete(
                    expected_reservation=reservation.record,
                    scope=idempotency_scope,
                    idempotency_key=key,
                    selected_provider_id=None,
                    invocation_id=None,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now=timestamps["now"],
                )
            if duplicate:
                receipt = reservation.record
            with grant_validation(session, scope):
                require_receipt(receipt, scope=idempotency_scope, key=key, digest=digest)
        return self._result(action, payload["expected_preset_revision"], duplicate, grant_states)

    def _completed(self, action, origin, key, payload):
        scope, digest = self._command(action, origin, key, payload)
        with self._read_session() as session:
            record = session.idempotency.get(scope=scope, idempotency_key=key)
        if record is None:
            return False
        if record.request_digest != digest:
            raise FunctionToolAuthorityConflict("tool_profile_idempotency_conflict")
        if record.state is not CommandIdempotencyRecordState.COMPLETED:
            raise FunctionToolAuthorityOutcomeUnknown(
                "tool_profile_grant_acknowledgement_unavailable"
            )
        return True

    def _select(self, action, payload):
        self._expire()
        if payload["expected_preset_revision"] != self._preset_revision:
            raise FunctionToolAuthorityConflict("tool_profile_revision_conflict")
        if action == "authorize_all":
            snapshot = self._snapshots.get(payload["snapshot_id"])
            if snapshot is not None:
                return snapshot, snapshot.requirements
        else:
            for snapshot in self._snapshots.values():
                for requirement in snapshot.requirements:
                    if requirement.view.requirement_id == payload["requirement_id"]:
                        return snapshot, (requirement,)
        raise FunctionToolAuthorityConflict("tool_profile_requirement_unavailable")

    def _require_revisions(self, action, payload, requirements, states):
        for requirement, (_, revision) in zip(requirements, states, strict=True):
            expected = (
                requirement.view.grant_revision
                if action == "authorize_all"
                else payload["expected_grant_revision"]
            )
            if revision != expected:
                raise FunctionToolAuthorityConflict("tool_profile_grant_revision_conflict")

    def _read_states(self, grants, requirements):
        selectors = tuple(item.request.grant for item in requirements)
        if len(set(selectors)) != len(selectors):
            states = tuple(
                grants.get_current_with_event_revision(**asdict(grant)) for grant in selectors
            )
        else:
            states = read_current_grant_set(grants, selectors)
        if any(
            record is not None and record.authority_scope != item.request.authority_scope
            for item, (record, _) in zip(requirements, states, strict=True)
        ):
            raise FunctionToolAuthorityUnavailable("tool_profile_grant_invalid")
        return states

    def _derive(self, storage_session=None, *, _readiness=None):
        profile, binding = self._profile, self._binding.payload
        model = profile.agent.model
        caller = binding["agent_provider_plugin_id"]
        requirements = []

        def append(
            role,
            capability,
            risk,
            authority,
            binding_id,
            destination,
            effect,
            egress,
            approval,
            *,
            authentication=None,
            grant_caller=caller,
        ):
            grant = ScopedPermissionGrant(
                grant_caller, capability, risk, authority.schema_id, authority.digest
            )
            requirements.append(
                _Requirement(
                    FunctionToolGrantRequirement(
                        str(uuid.uuid4()),
                        role,
                        grant,
                        "missing",
                        None,
                        binding_id,
                        destination,
                        effect,
                        egress,
                        approval,
                        authentication_class=authentication,
                    ),
                    ScopedPermissionGrantRequest(grant, authority.payload),
                )
            )

        for role, authority in (
            ("model_tools", model.authority_scope),
            (
                "conversation_context",
                function_tool_context_scope(self._binding, memory=self._memory),
            ),
        ):
            append(
                role,
                "model.infer",
                model.provider.risk_class,
                authority,
                None,
                binding["model_provider_id"] + ":" + binding["model_id"],
                "model_inference",
                model.authority_scope.payload["data_egress"]["class"],
                None,
            )
        self._compaction_selection = (
            self._read_compaction()
            if storage_session is None
            else self._read_compaction(storage_session)
        )
        if self._compaction_selection is not None:
            compact = self._compaction_selection
            append(
                "context_compaction",
                "context.compact",
                RiskClass.HIGH,
                compact.authority,
                None,
                compact.authority.provider_id,
                "private_context_retention",
                "none",
                None,
            )
            append(
                "compaction_summary",
                "model.infer",
                RiskClass.HIGH,
                compact.summary_authority,
                None,
                binding["model_provider_id"] + ":" + binding["model_id"],
                "model_inference",
                compact.summary_authority.payload["data_egress"]["class"],
                None,
                grant_caller=compact.authority.provider_plugin_id,
            )
        for saved, leaf_scope, leaf_risk, destination in prepared_function_tool_leaves(
            profile,
            **({} if storage_session is None else {"_storage_session": storage_session}),
            **({} if _readiness is None else {"_readiness": _readiness}),
            _capture_remote_metadata=True,
        ):
            tool = saved.payload
            policy = tool["effective_policy"]
            authority = ToolUseAuthorityScope.from_binding_set(
                execution_profile=binding["execution_profile"],
                agent_provider={
                    "provider_id": binding["agent_provider_id"],
                    "provider_plugin_id": caller,
                    "runtime_artifact_revision": binding["agent_runtime_artifact_revision"],
                },
                bindings=profile.record.document.function_tool_bindings,
                binding_id=tool["binding_id"],
            )
            for role, capability, risk, scope in (
                ("agent_use", "agent.run.tool_use", RiskClass.CRITICAL, authority),
                (
                    "leaf_effect",
                    tool["capability_name"],
                    leaf_risk,
                    leaf_scope,
                ),
            ):
                append(
                    role,
                    capability,
                    risk,
                    scope,
                    tool["binding_id"],
                    destination,
                    policy["effect_floor"],
                    policy["data_egress_floor"],
                    policy["operation_approval_class"],
                    authentication=tool["authentication_class"],
                )
        for name in ("image_generation", "web_search"):
            native = getattr(profile, name)
            if native is not None:
                value = native.binding.payload
                append(
                    "native_" + name,
                    value["capability_name"],
                    RiskClass.HIGH,
                    native.authority_scope,
                    None,
                    value["provider_id"] + ":" + value["model_id"],
                    name,
                    value["data_egress_class"],
                    None,
                )
        if (
            self._memory is not None
            and self._computer.policy.payload["schema_id"]
            == "computer.execute.remote_channel.policy.v1"
        ):
            # A phone turn must never create the exact Memory grants that the
            # local initial ceremony normally supplies. Review them locally.
            for role, plan in (
                ("memory_recall", self._memory._recall_admitted.plan),
                ("memory_observe", self._memory._observe_admitted.plan),
            ):
                if len(plan.participants) != 1:
                    raise FunctionToolAuthorityUnavailable("channel_memory_pair_unavailable")
                participant = plan.participants[0]
                append(
                    role,
                    participant.binding.capability_name,
                    participant.provider.risk_class,
                    participant.authority_scope,
                    None,
                    participant.provider.provider_id,
                    role,
                    "selected_memory_provider_and_locally_authorized_model_dependencies",
                    None,
                    grant_caller=participant.binding.caller_plugin_id,
                )
        if self._memory_children is not None:
            self._require_memory_disclosure_requirements()
            for child in self._memory_children.requirements:
                scope_type = (
                    ModelInferenceAuthorityScope
                    if child.capability_name == "model.infer"
                    else ModelEmbeddingAuthorityScope
                )
                append(
                    child.kind,
                    child.capability_name,
                    child.risk_class,
                    scope_type.from_payload(child.authority_scope),
                    None,
                    child.provider_id + ":" + child.model_id,
                    child.kind,
                    child.data_egress_class,
                    None,
                    grant_caller=child.caller_plugin_id,
                )
        return tuple(requirements)

    def _require_memory_disclosure_requirements(self):
        """Displayed child recipients must equal the admitted pair's actual targets."""
        from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
            _embedding_requirement,
            _retention_requirement,
        )

        if self._memory is None or self._memory_children is None:
            raise FunctionToolAuthorityUnavailable("tool_profile_memory_disclosure_unavailable")
        plan = self._memory._observe_admitted.plan
        plan.__post_init__()
        dependency = plan.participants[0].selection.dependency
        expected = []
        if dependency.retention_inference is not None:
            expected.append(_retention_requirement(dependency.retention_inference))
        embedding = dependency.document_embedding
        if embedding is None:
            embedding = self._memory._recall_admitted.plan.participants[
                0
            ].selection.dependency.query_embedding
        if embedding is not None:
            expected.append(_embedding_requirement(embedding))
        # Legacy providers can have no operation-bound model dependencies. Their
        # v5 intent retains exact evidence; configured child grants cannot invent
        # a prospective target or make a later changed binding match this grant.
        reviewed = {child.kind: child for child in self._memory_children.requirements}
        if any(reviewed.get(child.kind) != child for child in expected):
            raise FunctionToolAuthorityUnavailable("tool_profile_memory_disclosure_changed")

    def _prepare_memory_children(self):
        from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
            _prepare_sequential_memory_child_authority_currentness,
        )

        if self._memory is None:
            return None
        profile = self._profile
        operation_embedding = self._memory._observe_admitted.plan.participants[
            0
        ].selection.dependency.document_embedding
        if operation_embedding is None:
            operation_embedding = self._memory._recall_admitted.plan.participants[
                0
            ].selection.dependency.query_embedding
        return _prepare_sequential_memory_child_authority_currentness(
            preset_id=self._preset_id,
            app_home=profile.home,
            source_roots=profile.source_roots,
            runtime_snapshot=profile.agent.generation,
            _operation_embedding=operation_embedding,
            **{
                key: self._binding.payload[key]
                for key in (
                    "memory_plugin_id",
                    "memory_recall_provider_id",
                    "memory_observe_provider_id",
                    "memory_scope_id",
                )
            },
        )

    def _read_compaction(self, session=None):
        profile = self._profile
        if profile.record.document.compaction_provider_id is None:
            return None
        if session is not None:
            return read_compaction_selection(
                session=session,
                runtime=profile.agent.generation,
                record=profile.record,
            )
        with profile_read_session(profile.home, profile.agent.generation) as session:
            return read_compaction_selection(
                session=session, runtime=profile.agent.generation, record=profile.record
            )

    def _require_current(self, session, scope=None, *, _readiness=None):
        if self._closed.is_set() or self._profile is None:
            raise FunctionToolAuthorityUnavailable("tool_profile_authority_stale")
        if self._computer._channel_grant_review is not None:
            # Grant-only channel preparation carries the exact local review,
            # including its live route and Shell presenter, not execution custody.
            self._computer._channel_grant_review.require_current(
                storage_session=session,
                transaction_scope=scope,
            )
        self._profile.require_binding_current(
            self._binding,
            computer=self._computer,
            memory=self._memory,
            storage_session=session,
            transaction_scope=scope,
            **({} if _readiness is None else {"_readiness": _readiness}),
        )
        require_captured_remote_destinations(self._profile, self._requirements)
        if self._read_compaction(session) != self._compaction_selection:
            raise FunctionToolAuthorityUnavailable("tool_profile_compaction_changed")
        if self._memory_child_currentness is not None:
            self._memory_child_currentness.require_current(
                self._memory_children,
                storage_session=session,
                transaction_scope=scope,
            )
            self._require_memory_disclosure_requirements()
        elif self._memory_children is not None or self._memory is not None:
            raise FunctionToolAuthorityUnavailable("tool_profile_authority_stale")

    def _payload(self, revision, **selectors):
        validate_preset_revision(revision)
        for name, value in selectors.items():
            if name != "expected_grant_revision":
                require_correlation_id(value)
        return {
            "preset_id": self._preset_id,
            "expected_preset_revision": revision,
            **selectors,
        }

    def _command(self, action, origin, key, payload):
        validate_idempotency_key(key)
        scope = CommandIdempotencyScope(
            command_name=_PREFIX + action,
            command_origin=origin,
            authority_scope="local_operator",
            profile_namespace="agent_tools.profile_grants",
        )
        return scope, command_idempotency_request_digest(scope=scope, payload=payload)

    def _result(self, action, revision, duplicate, grant_states=()):
        return FunctionToolAuthorityMutationResult(
            self._preset_id, revision, action, duplicate, grant_states
        )

    @contextmanager
    def _read_session(self):
        with grant_read(self._storage_provider, self._history) as session:
            yield session

    def _now(self):
        value = self._clock()
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError
        return value

    def _expire(self):
        now = self._now()
        self._snapshots = {
            key: value for key, value in self._snapshots.items() if now < value.deadline
        }

    def _require_deadline(self, snapshot):
        if self._closed.is_set() or self._now() >= snapshot.deadline:
            raise FunctionToolAuthorityUnavailable("tool_profile_requirement_expired")

    @contextmanager
    def _entry(self):
        with _boundary():
            if self._closed.is_set() or current_thread() is not self._owner_thread or self._busy:
                raise FunctionToolAuthorityUnavailable("tool_profile_authority_unavailable")
            self._busy = True
            try:
                yield
            finally:
                self._busy = False

    def close(self):
        self._closed.set()
        if self._memory_child_currentness is not None:
            self._memory_child_currentness.close()

    def __copy__(self):
        raise TypeError("tool Profile authority cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("tool Profile authority cannot be copied")

    def __reduce__(self):
        raise TypeError("tool Profile authority cannot be serialized")


# Capture at the defining owner, before another module can observe substituted dispatch.
_INITIAL_CAPTURE_DISPATCH = tuple(
    (name, getattr_static(FunctionToolProfileAuthority, name))
    for name in (
        "from_initial_consent",
        "_initialize",
        "_initialize_metadata",
        "_derive",
        "_read_compaction",
        "_prepare_memory_children",
        "close",
        "__new__",
        "__getattribute__",
    )
)

_GRANT_REVIEW_CLASS = FunctionToolProfileAuthority
_GRANT_REVIEW_DISPATCH = tuple(
    (name, getattr_static(FunctionToolProfileAuthority, name))
    for name in (
        "__init__",
        "inspect",
        "_inspect",
        "_require_current",
        "_read_states",
        "_entry",
        "_expire",
        "_now",
        "_read_session",
    )
)
_GRANT_REVIEW_READERS = tuple(
    (name, globals()[name])
    for name in (
        "initialize_requirements",
        "prepared_function_tool_leaves",
        "read_compaction_selection",
        "read_current_grant_set",
        "profile_read_session",
        "publish_inspection",
        "require_captured_remote_destinations",
    )
)


def _admit(action, origin):
    try:
        _POLICY.require_allowed(CommandRequest(_PREFIX + action, origin))
    except CommandPolicyDenied, TypeError, ValueError:
        raise FunctionToolAuthorityUnavailable("tool_profile_grant_command_denied") from None


def _reviewed_requirement(requirement):
    return (
        requirement.request,
        replace(requirement.view, requirement_id="", grant_status="missing", grant_revision=None),
    )


@contextmanager
def _boundary():
    try:
        yield
    except FunctionToolAuthorityUnavailable:
        raise
    except TransactionOutcomeUnknownError:
        raise FunctionToolAuthorityOutcomeUnknown("tool_profile_grant_outcome_unknown") from None
    except FunctionToolProfileToolsChanged, FunctionToolRunRolesToolsChanged:
        raise FunctionToolAuthorityToolsChanged("profile_tools_changed") from None
    except Exception:
        raise FunctionToolAuthorityUnavailable("tool_profile_authority_unavailable") from None
