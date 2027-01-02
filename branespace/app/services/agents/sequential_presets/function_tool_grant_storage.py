"""Selected storage phases for Profile grant review and receipt acknowledgement."""

import math
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from inspect import getattr_static
from pathlib import Path

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    effective_scoped_grant,
)

from .dtos import FunctionToolGrantRequirement


def original_initial_authority_dispatch(authority=None):
    """Only the original grant factory/deriver may consume a supplied read."""
    from .function_tool_authority import (
        _INITIAL_CAPTURE_DISPATCH,
        FunctionToolProfileAuthority,
    )

    kind = FunctionToolProfileAuthority
    if (
        getattr_static(kind, "__getattr__", None) is not None
        or authority is not None
        and type(authority) is not kind
    ):
        return False
    return all(
        getattr_static(kind, name, None) is original
        and (authority is None or getattr_static(authority, name, None) is original)
        for name, original in _INITIAL_CAPTURE_DISPATCH
    )


def initialize_requirements(
    owner,
    profile,
    computer,
    memory,
    monotonic,
    binding,
    *,
    storage_session=None,
    readiness=None,
    initial_capture=False,
):
    """Initialize one grant owner from the exact binding, preserving ordinary derivation."""
    from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
    from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
        SequentialAgentRunBinding,
    )

    from .function_tool_authority import (
        FunctionToolAuthorityUnavailable,
        PreparedFunctionToolProfile,
        SequentialRunComputerResourcePreparation,
    )

    if (
        type(profile) is not PreparedFunctionToolProfile
        or type(computer) is not SequentialRunComputerResourcePreparation
        or type(binding) is not SequentialAgentRunBinding
    ):
        raise FunctionToolAuthorityUnavailable("tool_profile_leaf_scope_unavailable")
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    history = profile.agent.generation._publication_metadata.history
    owner._initialize_metadata(
        profile.home,
        profile.record.preset_id,
        profile.record.revision,
        monotonic,
        provider,
        history,
    )
    owner._profile, owner._computer, owner._memory = profile, computer, memory
    owner._binding = binding
    try:
        if initial_capture and memory is not None:
            from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
                _captured_memory_child_requirements,
            )

            owner._memory_children = _captured_memory_child_requirements(
                memory_plugin_id=binding.payload["memory_plugin_id"],
                recall=memory._recall_admitted.plan,
                observe=memory._observe_admitted.plan,
            )
        if owner._memory_children is None:
            owner._memory_child_currentness = owner._prepare_memory_children()
            owner._memory_children = (
                None
                if owner._memory_child_currentness is None
                else owner._memory_child_currentness.authority
            )
        # Captured requirements grant no review/mutation authority: without a
        # child-currentness owner, _require_current refuses those operations.
        # Initial capture separately admits the exact Memory child grants and
        # complete live consent before releasing its facts.
        owner._requirements = owner._derive(
            **({} if storage_session is None else {"storage_session": storage_session}),
            **({} if readiness is None else {"_readiness": readiness}),
        )
    except BaseException:
        owner.close()
        raise


def _review_status(history, record, revision):
    """Keep the saved revision available for reviewed revocation after a restore."""
    effective = effective_scoped_grant(history, record, revision)
    if effective is None:
        return "missing" if record is None else "historical"
    return effective.status.value


def publish_inspection(owner, states):
    """Detach review metadata after its owning read has closed."""
    from .function_tool_authority import (
        _LIFETIME_SECONDS,
        FunctionToolGrantInspection,
        _Snapshot,
    )

    snapshot = _Snapshot(
        str(uuid.uuid4()),
        tuple(
            replace(
                requirement,
                view=replace(
                    requirement.view,
                    requirement_id=str(uuid.uuid4()),
                    grant_status=_review_status(owner._history, *state),
                    grant_revision=state[1],
                ),
            )
            for requirement, state in zip(owner._requirements, states, strict=True)
        ),
        owner._now() + _LIFETIME_SECONDS,
    )
    owner._snapshots[snapshot.identity] = snapshot
    return FunctionToolGrantInspection(
        snapshot.identity,
        owner._preset_id,
        owner._preset_revision,
        owner._binding.digest,
        tuple(item.view for item in snapshot.requirements),
        max(0, math.floor(snapshot.deadline - owner._now())),
        None
        if owner._compaction_selection is None
        else owner._compaction_selection.configuration_revision,
    )


def _original_review_dispatch(owner=None):
    from . import function_tool_authority as authority

    kind = authority.FunctionToolProfileAuthority
    return (
        kind is authority._GRANT_REVIEW_CLASS
        and original_initial_authority_dispatch(owner)
        and all(
            getattr_static(kind, name, None) is original
            and (owner is None or getattr_static(owner, name, None) is original)
            for name, original in authority._GRANT_REVIEW_DISPATCH
        )
        and all(
            vars(authority).get(name) is original
            for name, original in authority._GRANT_REVIEW_READERS
        )
    )


def _review_provider(profile, computer, memory, owner=None):
    from branespace.app.services.agents.runs.function_tools.preparation.initial_observation import (
        _source_provider,
    )

    if memory is not None or not _original_review_dispatch(owner):
        return None
    return _source_provider(profile, computer)


def _prepare_cli_grant_review(roles):
    """Own one original local MCP review; later approval retains a fresh writer."""
    from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
        PreparedFunctionToolRunRoles,
    )
    from branespace.app.services.agents.tools.authority.binding_observation import _plain_fields
    from branespace.app.services.agents.tools.preparation.storage import (
        require_profile_readiness_after_read,
    )

    from . import function_tool_authority as authority_module
    from .function_tool_authority import FunctionToolProfileAuthority, _boundary

    with _boundary():
        # Decide before field access or a replaceable factory: a self-restoring
        # callback must keep ordinary dispatch for this whole review.
        plain = type(roles) is PreparedFunctionToolRunRoles and _plain_fields(
            roles,
            ("profile", "computer", "memory", "binding"),
        )
        profile, computer, memory = roles.profile, roles.computer, roles.memory
        provider = _review_provider(profile, computer, memory) if plain else None
        if provider is None:
            owner = FunctionToolProfileAuthority(profile=profile, computer=computer, memory=memory)
            try:
                return owner, owner.inspect()
            except BaseException:
                owner.close()
                raise
        owner = FunctionToolProfileAuthority.__new__(FunctionToolProfileAuthority)
        readiness, initialized = [], False
        try:
            with profile.mounted_runtime.open_operation_scope() as operation:

                def inspect():
                    nonlocal initialized
                    with authority_module.profile_read_session(
                        profile.home,
                        profile.agent.generation,
                    ) as session:
                        transactions = session.transactions
                        checkpoint = transactions.phase_checkpoint(None)
                        owner._initialize(
                            profile,
                            computer,
                            memory,
                            time.monotonic,
                            roles.binding,
                            _storage_session=session,
                            _readiness=readiness,
                        )
                        initialized = True
                        with owner._entry():
                            owner._require_current(session, _readiness=readiness)
                            states = owner._read_states(
                                session.scoped_permissions, owner._requirements
                            )
                        if (
                            _review_provider(profile, computer, memory, owner) is not provider
                            or session.transactions is not transactions
                        ):
                            raise ValueError("Profile grant review changed its owner.")
                        session.require_coherent_read()
                        transactions.require_phase_unchanged(None, checkpoint)
                    _require_cleanup(session)
                    if _review_provider(profile, computer, memory, owner) is not provider:
                        raise ValueError("Profile grant review changed its owner.")
                    require_profile_readiness_after_read(profile, readiness)
                    with owner._entry():
                        return authority_module.publish_inspection(owner, states)

                review = operation._run_while_active(inspect)
            return owner, review
        except BaseException:
            if initialized:
                owner.close()
            raise


def _require_cleanup(session):
    receipt = getattr(session, "_fact_cleanup_receipt", None)
    if receipt is None or receipt.confirmed is not True:
        raise TransactionOutcomeUnknownError("Profile grant storage cleanup is unconfirmed.")


@contextmanager
def grant_read(provider, history):
    with (
        provider.phase_session(readonly=True, expected_history=history) as owner,
        owner.admitted_read() as (session, observed),
    ):
        if observed != history:
            raise ValueError("Profile grant history changed.")
        yield session
    _require_cleanup(session)


@contextmanager
def grant_writer(provider, history):
    """The existing grant service owns ordinary repository writes in one transaction."""
    committed = False
    try:
        with (
            plugin_runtime_callback_gate(),
            provider.phase_session(expected_history=history) as owner,
        ):
            with owner.transaction() as (session, scope):
                session.require_participants(scope)
                session.history.require_current(history, scope=scope)
                yield session, scope
            committed = True
        _require_cleanup(session)
    except TransactionOutcomeUnknownError:
        raise
    except TransactionCommittedCleanupError as error:
        raise TransactionOutcomeUnknownError("Profile grant cleanup is unconfirmed.") from error
    except Exception as error:
        if committed:
            raise TransactionOutcomeUnknownError("Profile grant cleanup is unconfirmed.") from error
        raise


@contextmanager
def grant_validation(session, scope):
    """Pure host checks cannot add writes to the grant command, even via savepoints."""
    checkpoint = session.transactions.phase_checkpoint(scope)
    yield
    session.transactions.require_phase_unchanged(scope, checkpoint)


def require_receipt(record, *, scope, key, digest):
    from branespace.kernel.domain.governance.command_idempotency import (
        CommandIdempotencyRecord,
        CommandIdempotencyRecordState,
    )

    if (
        type(record) is not CommandIdempotencyRecord
        or record.scope != scope
        or record.idempotency_key != key
        or record.request_digest != digest
        or record.state is not CommandIdempotencyRecordState.COMPLETED
        or any(
            value is not None
            for value in (
                record.selected_provider_id,
                record.invocation_id,
                record.trace_event_id,
                record.trace_event_sequence,
                record.failure_category,
                record.failure_reason,
            )
        )
    ):
        raise ValueError("Profile grant receipt is invalid.")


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
