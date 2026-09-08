"""Exact pre-Run grants for an already prepared MCP Profile.

The host supplies actual Profile and computer preparation custody. Public
commands accept opaque selectors only. This owner neither creates a Run nor
approves an operation; typed capability-specific scope preparation is pending.
"""

from __future__ import annotations

import math
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from threading import Event, current_thread

from branespace.app.services.agent_runs.sequential.computer_resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agent_tools.function_tool_profile_preparation import (
    PreparedFunctionToolProfile,
)
from branespace.data_layer.sqlite.command_idempotency.store import SQLiteCommandIdempotencyRegistry
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.authority import ToolUseAuthorityScope
from branespace.kernel.domain.agent_tools.primitives import require_correlation_id
from branespace.kernel.domain.agents.composition_presets import validate_preset_revision
from branespace.kernel.domain.agents.sequential_session_metadata import (
    sequential_function_tool_context_egress_scope,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
)

from .function_tool_dependencies import (
    FunctionToolLeafDependents,
    query_function_tool_leaf_dependents,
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


@dataclass(frozen=True, slots=True)
class FunctionToolAuthorityMutationResult:
    preset_id: str
    preset_revision: str
    operation: str
    duplicate: bool


@dataclass(frozen=True, slots=True, repr=False)
class _Requirement:
    view: FunctionToolGrantRequirement
    request: ScopedPermissionGrantRequest


@dataclass(frozen=True, slots=True, repr=False)
class _Snapshot:
    identity: str
    requirements: tuple[_Requirement, ...]
    deadline: float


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
        monotonic=time.monotonic,
    ) -> None:
        with _boundary():
            if (
                type(profile) is not PreparedFunctionToolProfile
                or type(computer) is not SequentialRunComputerResourcePreparation
                or profile.projections
            ):
                raise FunctionToolAuthorityUnavailable("tool_profile_leaf_scope_unavailable")
            self._profile, self._computer = profile, computer
            self._clock = monotonic
            self._owner_thread = current_thread()
            self._closed = Event()
            self._busy = False
            self._snapshots: dict[str, _Snapshot] = {}
            self._binding = profile.bind_memory_disabled(computer=computer)
            self._requirements = self._derive()

    def inspect(self) -> FunctionToolGrantInspection:
        with self._entry(), self._profile.mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(self._inspect)

    def _inspect(self):
        self._expire()
        if len(self._snapshots) >= _MAX_SNAPSHOTS:
            raise FunctionToolAuthorityUnavailable("tool_profile_requirement_capacity")
        self._require_current()
        with (
            closing(connect_readonly_database(self._database)) as database,
            sqlite_read_snapshot(database),
        ):
            states = self._read_states(database, self._requirements)
        snapshot = _Snapshot(
            str(uuid.uuid4()),
            tuple(
                replace(
                    requirement,
                    view=replace(
                        requirement.view,
                        requirement_id=str(uuid.uuid4()),
                        grant_status="missing" if state[0] is None else state[0].status.value,
                        grant_revision=state[1],
                    ),
                )
                for requirement, state in zip(self._requirements, states, strict=True)
            ),
            self._now() + _LIFETIME_SECONDS,
        )
        self._snapshots[snapshot.identity] = snapshot
        return FunctionToolGrantInspection(
            snapshot.identity,
            self._profile.record.preset_id,
            self._profile.record.revision,
            self._binding.digest,
            tuple(item.view for item in snapshot.requirements),
            max(0, math.floor(snapshot.deadline - self._now())),
        )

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
                    "expected_preset_revision": self._profile.record.revision,
                    "requirement_id": requirement_id,
                },
            )
            requirement = requirements[0].view
            if requirement.role != "leaf_effect":
                raise FunctionToolAuthorityUnavailable("tool_profile_dependency_not_remote_leaf")
            result = query_function_tool_leaf_dependents(
                home=self._profile.home,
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
                    lambda: self._mutate("authorize_all", command_origin, idempotency_key, payload)
                )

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

    def _mutate(self, action, origin, key, payload):
        idempotency_scope, digest = self._command(action, origin, key, payload)
        now = datetime.now(UTC)
        timestamps = {
            "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        duplicate = False
        with closing(connect_existing_database(self._database)) as database:
            transactions = SQLiteUnitOfWork(database)
            grants = SQLiteScopedPermissionGrantStore(database)
            service = ScopedPermissionGrantService(
                grants=grants, events=SQLiteEventStore(database), transactions=transactions
            )
            idempotency = SQLiteCommandIdempotencyRegistry(database)
            with transactions.transaction() as scope:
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
                    before = self._read_states(database, requirements)
                    self._require_revisions(action, payload, requirements, before)
                    if action == "authorize_all":
                        self._require_current()
                        service.grant_many_in_current_transaction(
                            scope=scope,
                            requests=tuple(item.request for item in requirements),
                            actor_id="local.node.operator",
                        )
                        self._require_current()
                    else:
                        service.revoke_in_current_transaction(
                            scope=scope,
                            **asdict(requirements[0].request.grant),
                            actor_id="local.node.operator",
                        )
                    after = self._read_states(database, requirements)
                    if any(
                        (record is None or record.status.value != "active")
                        if action == "authorize_all"
                        else (record is not None and record.status.value != "revoked")
                        for record, _ in after
                    ):
                        raise FunctionToolAuthorityUnavailable(
                            "tool_profile_grant_state_unconfirmed"
                        )
                    self._require_deadline(snapshot)
                    idempotency.complete(
                        expected_reservation=reservation.record,
                        scope=idempotency_scope,
                        idempotency_key=key,
                        selected_provider_id=None,
                        invocation_id=None,
                        trace_event_id=None,
                        trace_event_sequence=None,
                        now=timestamps["now"],
                    )
        try:
            if not self._completed(action, origin, key, payload):
                raise ValueError
        except Exception:
            raise FunctionToolAuthorityOutcomeUnknown(
                "tool_profile_grant_acknowledgement_unavailable"
            ) from None
        return self._result(action, payload["expected_preset_revision"], duplicate)

    def _completed(self, action, origin, key, payload):
        scope, digest = self._command(action, origin, key, payload)
        with closing(connect_readonly_database(self._database)) as database:
            record = SQLiteCommandIdempotencyRegistry(database).get(
                scope=scope, idempotency_key=key
            )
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
        if payload["expected_preset_revision"] != self._profile.record.revision:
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

    def _read_states(self, database, requirements):
        grants = SQLiteScopedPermissionGrantStore(database)
        states = tuple(
            grants.get_current_with_event_revision(**asdict(item.request.grant))
            for item in requirements
        )
        if any(
            record is not None and record.authority_scope != item.request.authority_scope
            for item, (record, _) in zip(requirements, states, strict=True)
        ):
            raise FunctionToolAuthorityUnavailable("tool_profile_grant_invalid")
        return states

    def _derive(self):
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
        ):
            grant = ScopedPermissionGrant(
                caller, capability, risk, authority.schema_id, authority.digest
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
            ("conversation_context", sequential_function_tool_context_egress_scope(self._binding)),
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
        for remote in profile.remote_tools:
            tool = remote.binding.payload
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
            observation = remote._catalog._binding_observation_at(tool["observed_catalog_revision"])
            destination = observation.requirement.selection.endpoint_projection.payload["endpoint"]
            for role, capability, risk, scope in (
                ("agent_use", "agent.run.tool_use", RiskClass.CRITICAL, authority),
                (
                    "leaf_effect",
                    "mcp.tool.invoke",
                    remote._route._provider.risk_class,
                    remote.authority_scope,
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
        return tuple(requirements)

    def _require_current(self):
        if (
            self._closed.is_set()
            or self._profile.bind_memory_disabled(computer=self._computer) != self._binding
        ):
            raise FunctionToolAuthorityUnavailable("tool_profile_authority_stale")

    def _payload(self, revision, **selectors):
        validate_preset_revision(revision)
        for name, value in selectors.items():
            if name != "expected_grant_revision":
                require_correlation_id(value)
        return {
            "preset_id": self._profile.record.preset_id,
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

    def _result(self, action, revision, duplicate):
        return FunctionToolAuthorityMutationResult(
            self._profile.record.preset_id, revision, action, duplicate
        )

    @property
    def _database(self):
        return database_path(self._profile.home)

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

    def __copy__(self):
        raise TypeError("tool Profile authority cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("tool Profile authority cannot be copied")

    def __reduce__(self):
        raise TypeError("tool Profile authority cannot be serialized")


def _admit(action, origin):
    try:
        _POLICY.require_allowed(CommandRequest(_PREFIX + action, origin))
    except CommandPolicyDenied, TypeError, ValueError:
        raise FunctionToolAuthorityUnavailable("tool_profile_grant_command_denied") from None


@contextmanager
def _boundary():
    try:
        yield
    except FunctionToolAuthorityUnavailable:
        raise
    except TransactionOutcomeUnknownError:
        raise FunctionToolAuthorityOutcomeUnknown("tool_profile_grant_outcome_unknown") from None
    except Exception:
        raise FunctionToolAuthorityUnavailable("tool_profile_authority_unavailable") from None
