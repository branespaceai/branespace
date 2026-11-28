"""Closed projection commands with original native custody and whole abort."""

from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.canonical_commands.event_commands import _enter
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import (
    _ClosedCommandPhase,
    closed_writer_phase,
    repository_write,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionValidationError,
    require_projection_job_authorization,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    require_projection_maintenance_grant,
)
from branespace.kernel.ports.relevance.projection_commands import (
    ProjectionCommandPermissionDenied,
    ProjectionJobAcquisition,
    ProjectionReceiptSettlement,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .native import settle_checkpoint
from .reader import read_command_facts

_ACTOR = "ai.branespace.core.relevance"


def execute_projection_command(provider, command, *, dialect):
    if type(command) not in (ProjectionJobAcquisition, ProjectionReceiptSettlement):
        raise ValueError("Projection writer requires its exact fixed command.")
    # Reject arbitrary scalar/container implementations before copying or opening
    # any native owner. The detached graph cannot retain a mutable caller backing.
    command.__post_init__()
    command = detached(command)
    command.__post_init__()
    history = read_history_pin(provider.expected_history, command.expected_history)
    committed = False
    try:
        with closed_writer_phase(provider.phase_session(expected_history=history)) as owner:
            result = _execute(owner, command, dialect=dialect)
            committed = True
        cleanup = getattr(owner._session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Projection command cleanup is unconfirmed.")
        return result
    except TransactionOutcomeUnknownError:
        raise
    except Exception as error:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Projection command cleanup is uncertain."
            ) from error
        raise


def _execute(owner, command, *, dialect):
    session = _enter(owner, command.expected_history)
    phase = None
    try:
        if dialect == "sqlite":
            from branespace.data_layer.sqlite.transactions.snapshots import _admitted_writer

            boundary = _admitted_writer(
                session.transactions, defer_unstarted=type(command) is ProjectionJobAcquisition
            )
        else:
            boundary = session.transactions.transaction(
                defer_unstarted=type(command) is ProjectionJobAcquisition
            )
        with boundary as scope:
            original = session.transactions.phase_checkpoint(scope)
            observation, facts = read_command_facts(session, command, dialect=dialect)
            _require_facts(command, facts)
            command.__post_init__()
            session.transactions.require_phase_unchanged(scope, original)
            phase = _ClosedCommandPhase(session, scope, observation, dialect)
            session.transactions._storage_phase = phase
            try:
                with repository_write(session.relevance_projections, scope):
                    result = _apply(session, scope, command, facts, dialect=dialect)
                session._require_read_participants()
                if owner._closed:
                    raise TransactionScopeError("Projection command owner closed before commit.")
                witness = phase.witness()
                if phase._exit_owner is not None:
                    phase._exit_owner.seal(witness)
            except BaseException:
                # No caller can catch a failed fragment and commit a prefix.
                phase.close()
                raise
            finally:
                session.transactions._storage_phase = None
                phase.close()
        return result
    except BaseException:
        if session._idle_proof is not None:
            session._idle_proof.fail()
        raise
    finally:
        owner._entered = False


def _require_facts(command, facts):
    if (
        facts.identity is None
        or PrincipalScope(facts.identity.principal_id, facts.identity.private_space_id)
        != command.principal
    ):
        raise TransactionScopeError("Projection command private owner changed.")
    current = facts.durable
    if current is None or current.authorization != command.record.authorization:
        raise RelevanceHostProjectionValidationError(
            "Projection command lost its Job authorization."
        )
    require_projection_job_authorization(current.authorization, facts.job)
    if command.authority_scope is not None:
        if facts.grant is None:
            raise RelevanceHostProjectionValidationError(
                "Projection maintenance permission is needed."
            )
        try:
            require_projection_maintenance_grant(facts.grant, command.authority_scope)
        except ValueError as error:
            raise ProjectionCommandPermissionDenied(
                "Projection maintenance permission is unavailable."
            ) from error
    if type(command) is ProjectionJobAcquisition and current != command.record:
        raise RelevanceHostProjectionValidationError("Projection acquisition lost its exact fence.")


def _apply(session, scope, command, facts, *, dialect):
    if type(command) is ProjectionReceiptSettlement:
        return settle_checkpoint(session, command, facts, dialect=dialect)
    if facts.job.state is JobState.QUEUED:
        RuntimeService(
            runtime=session.runtime, events=session.events, transactions=session.transactions
        ).transition_job_in_current_transaction(
            scope=scope,
            job_id=command.record.job_id,
            state=JobState.RUNNING,
            actor_id=_ACTOR,
        )
    record = command.record
    return session.relevance_projections.acquire(
        job_id=record.job_id,
        authorization_digest=record.authorization_digest,
        expected_lifecycle_state=record.lifecycle_state,
        expected_acquisition_generation=record.acquisition_generation,
        now=command.now,
    )
