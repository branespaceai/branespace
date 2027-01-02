"""Selected, pinned persistence for the existing personal permission owner."""

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import asdict

from branespace.app.runtime.storage.selection import (
    admitted_publication_read,
    conversation_storage_scope,
    initial_preparation_provider_original,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantReadError,
    ScopedPermissionGrantReadError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant


@contextmanager
def permission_storage_scope(
    home, storage_provider=None, *, runtime_loading_result=None, preserve_result=None
):
    try:
        app_home = resolve_home(home)
        if storage_provider is None and runtime_loading_result is not None:
            publication = runtime_loading_result._publication_metadata
            if publication is not None:
                if publication.home != app_home:
                    raise PermissionGrantReadError("Permission runtime publication is unavailable.")
                storage_provider = publication.storage_provider
        with conversation_storage_scope(
            app_home, storage_provider, preserve_result=preserve_result
        ) as provider:
            yield provider
    except CoreStorageUnavailable:
        raise PermissionGrantReadError("Permission persistence is unavailable.") from None


@contextmanager
def permission_read_session(
    home, storage_provider=None, *, runtime_loading_result=None, expected_history=None
):
    try:
        publication = None
        if runtime_loading_result is not None:
            publication = runtime_loading_result._publication_metadata
            if publication is None or publication.home != resolve_home(home):
                raise PermissionGrantReadError("Permission runtime publication is unavailable.")
            expected_history = publication.history
        with (
            permission_storage_scope(
                home, storage_provider, runtime_loading_result=runtime_loading_result
            ) as provider,
            provider.phase_session(readonly=True, expected_history=expected_history) as owner,
            admitted_publication_read(provider, owner, publication) as (session, _),
        ):
            if publication is not None:
                changes = session.preparation_changes.read(
                    cursor=publication.cursor, runtime_only=True
                )
                if changes.invalidate_all or changes.changed_keys:
                    raise PermissionGrantReadError("Permission runtime publication changed.")
            yield session
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise PermissionGrantReadError("Permission persistence is unavailable.")
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        TransactionError,
    ):
        raise PermissionGrantReadError("Permission persistence is unavailable.") from None


def read_permission_grants(
    home,
    *,
    storage_provider=None,
    caller_plugin_id=None,
    capability_name=None,
    status=None,
    limit=100,
    runtime_loading_result=None,
):
    from branespace.kernel.domain.governance.permissions import PermissionGrantStatus

    if (
        status is PermissionGrantStatus.ACTIVE
        and runtime_loading_result is not None
        and caller_plugin_id is not None
        and capability_name is not None
        and limit == 100
    ):
        publication = getattr(runtime_loading_result, "_publication_metadata", None)
        if storage_provider is None or storage_provider is getattr(
            publication, "storage_provider", None
        ):
            return read_published_permission_grants(
                home,
                storage_provider=storage_provider,
                runtime_loading_result=runtime_loading_result,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
            )
        # An independently supplied owner keeps the existing history-pinned
        # route. A failed fixed admission never falls back to another owner.
    with permission_read_session(
        home, storage_provider, runtime_loading_result=runtime_loading_result
    ) as session:
        return session.permissions.list_filtered_grants(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            status=status,
            limit=limit,
        )


def read_published_permission_grants(
    home,
    *,
    storage_provider,
    runtime_loading_result,
    caller_plugin_id,
    capability_name,
):
    """Fixed ordinary admission; each caller boundary acquires afresh."""
    from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
        RuntimePublicationMetadata,
    )
    from branespace.app.services.governance.capabilities.admissions.observations import (
        PermissionAdmissionObservation,
    )
    from branespace.kernel.domain.governance.permissions import PermissionRequest
    from branespace.kernel.ports.governance.authority_storage import (
        RuntimeAuthorityFacts,
        RuntimeAuthorityRequest,
    )

    try:
        publication = runtime_loading_result._publication_metadata
        if type(publication) is not RuntimePublicationMetadata or publication.home != resolve_home(
            home
        ):
            raise PermissionGrantReadError("Permission runtime publication is unavailable.")
        with permission_storage_scope(
            home,
            storage_provider,
            runtime_loading_result=runtime_loading_result,
        ) as provider:
            if provider is not publication.storage_provider:
                raise PermissionGrantReadError("Permission runtime storage differs.")
            request = RuntimeAuthorityRequest(
                publication.history,
                (publication.cursor,),
                (),
                (),
                permission_request=PermissionRequest(caller_plugin_id, capability_name),
            )
            facts = provider.permission_admission_facts(request)
            if runtime_loading_result._publication_metadata is not publication:
                raise PermissionGrantReadError("Permission runtime publication changed.")
            if type(facts) is not RuntimeAuthorityFacts or facts.request != request:
                raise PermissionGrantReadError("Permission acquisition changed its selectors.")
            values = dict(
                home=home,
                provider=provider,
                runtime=runtime_loading_result,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
            )
            with PermissionAdmissionObservation.for_runtime_authority(
                facts=facts, **values
            ) as observed:
                return observed.require_grants(**values)
    except Exception:
        # Native adapter errors must cross this read boundary as the permission
        # contract's content-free unavailable result, never as driver exceptions.
        raise PermissionGrantReadError(
            "Permission grants contradict canonical authority or are unavailable."
        ) from None


def read_published_scoped_admission(
    home,
    *,
    storage_provider,
    runtime_loading_result,
    selectors,
    permission_request=None,
    context=None,
    run_locator=None,
):
    """One fresh publication-bound acquisition, closed before the caller applies policy."""
    from branespace.app.runtime.storage.managed_history import has_native_scoped_reader
    from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
        RuntimePublicationMetadata,
    )
    from branespace.app.services.governance.capabilities.admissions.observations import (
        require_permission_runtime_cursor,
    )
    from branespace.kernel.ports.governance.authority_storage import (
        RuntimeAuthorityFacts,
        RuntimeAuthorityRequest,
        RuntimeScopedGrantFacts,
    )
    from branespace.kernel.ports.governance.permissions import validate_current_grant_records
    from branespace.kernel.ports.models.currentness import ContextCurrentnessFacts

    if not has_native_scoped_reader(storage_provider) or not 1 <= len(selectors) <= 4:
        return NotImplemented
    publication = _require_authority_publication(
        home=home,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
    )
    if type(publication) is not RuntimePublicationMetadata:
        return NotImplemented
    try:
        request = RuntimeAuthorityRequest(
            publication.history,
            (publication.cursor,),
            (),
            selectors,
            permission_request=permission_request,
        )
        if run_locator is not None:
            from branespace.kernel.services.agent_runs.facts import AgentRunFactValidationResult

            acquire = getattr(storage_provider, "model_run_admission_facts", None)
            if context is not None or acquire is None:
                return NotImplemented
            result = acquire(request, run_locator)
        else:
            result = (
                storage_provider.scoped_admission_facts(request)
                if context is None
                else storage_provider.model_disclosure_facts(request, context)
            )
        if result is NotImplemented:
            return NotImplemented
        if run_locator is not None:
            facts, run = result
            if (
                type(run) is not AgentRunFactValidationResult
                or run.job is None
                or run.run is None
                or run.move is None
                or (run.agent_run_invocation_id, run.job.id, run.run.id, run.move.id)
                != (
                    run_locator.agent_run_invocation_id,
                    run_locator.job_id,
                    run_locator.run_id,
                    run_locator.move_id,
                )
            ):
                return NotImplemented
        elif context is None:
            facts = result
        else:
            facts, projection = result
            if type(projection) is not ContextCurrentnessFacts or projection.request != context:
                raise PermissionGrantReadError("Context disclosure changed its selectors.")
        if (
            runtime_loading_result._publication_metadata is not publication
            or type(facts) is not RuntimeAuthorityFacts
            or facts.request != request
            or type(facts.scoped_grants) is not tuple
            or any(type(fact) is not RuntimeScopedGrantFacts for fact in facts.scoped_grants)
            or tuple(fact.selector for fact in facts.scoped_grants) != selectors
        ):
            raise PermissionGrantReadError("Exact grant acquisition changed its selectors.")
        require_permission_runtime_cursor(facts, publication.cursor)
        validate_current_grant_records(
            selectors, tuple((f.record, f.event_revision) for f in facts.scoped_grants)
        )
        return result
    except Exception as exc:
        raise ScopedPermissionGrantReadError("Exact authority is unavailable.") from exc


RESTORED_GRANT_REVIEW_REQUIRED = (
    "This permission predates the restore. Revoke the saved permission before reviewing it again."
)


def require_effective_grant_repeat(session, history, request, record, prior):
    """Confirm a restored repeat against its exact occurrence in the same writer."""
    if prior is not ScopedPermissionGrantStatus.ACTIVE or history.transition_sequence is None:
        return
    current, revision = session.scoped_permissions.get_current_with_event_revision(
        **asdict(request.grant)
    )
    if (
        current is None
        or current != record
        or current.status is not ScopedPermissionGrantStatus.ACTIVE
        or current.to_grant() != request.grant
        or current.authority_scope != request.authority_scope
    ):
        raise ScopedPermissionGrantReadError("Exact permission changed.")
    if effective_scoped_grant(history, current, revision) is None:
        raise ScopedPermissionValidationError(RESTORED_GRANT_REVIEW_REQUIRED)


def effective_runtime_grants(facts):
    """Project validated runtime evidence without changing the raw fact bundle."""
    return tuple(
        effective_scoped_grant(facts.request.history, fact.record, fact.event_revision)
        for fact in facts.scoped_grants
    )


@contextmanager
def runtime_authority_transaction(
    *, home, runtime_loading_result, storage_provider: ConversationStorageProvider
):
    """Commit authority against the exact runtime's storage, history and current facts."""
    publication = _require_authority_publication(
        home=home, runtime_loading_result=runtime_loading_result, storage_provider=storage_provider
    )
    committed = False
    try:
        with ExitStack() as resources:
            if initial_preparation_provider_original(storage_provider):
                owner = resources.enter_context(
                    storage_provider.phase_session(
                        expected_history=publication.history,
                    )
                )
                # This existing helper yields to generic composed grant
                # writers. Their raw canonical writes are not closed-command
                # acknowledgements; retain ordinary native writer ownership.
                transaction = owner.transaction()
            else:
                # Supplied provider/session programs retain their original
                # dispatch. Only the fixed owner receives the admitted pin.
                session = resources.enter_context(storage_provider.session())
                transaction = session.transaction()
                owner = None
            with transaction as acquired:
                if owner is None:
                    scope = acquired
                else:
                    session, scope = acquired
                session.require_participants(scope)
                session.history.require_current(publication.history, scope=scope)
                session.preparation_changes.require_runtime_current(publication.cursor, scope=scope)
                yield session, scope
            committed = True
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Authority acknowledgement is unavailable.")
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Authority acknowledgement is unavailable."
            ) from exc
        raise


def initial_runtime_authority_snapshot(*, home, runtime_loading_result, storage_provider):
    """Offer a read-only authority snapshot only for an original preparation provider."""
    if not initial_preparation_provider_original(storage_provider):
        return nullcontext(None)
    return runtime_authority_snapshot(
        home=home,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
    )


@contextmanager
def runtime_authority_snapshot(
    *,
    home,
    runtime_loading_result,
    storage_provider: ConversationStorageProvider,
    storage_session=None,
    transaction_scope=None,
):
    """Read exact authority from a coherent snapshot of the admitted runtime history."""
    publication = _require_authority_publication(
        home=home, runtime_loading_result=runtime_loading_result, storage_provider=storage_provider
    )
    with ExitStack() as owned:
        session = storage_session
        if session is None:
            if transaction_scope is not None:
                raise ScopedPermissionGrantReadError("Exact authority owner is unavailable.")
            owner = owned.enter_context(
                storage_provider.phase_session(
                    readonly=True,
                    expected_history=publication.history,
                )
            )
            session, _ = owned.enter_context(
                admitted_publication_read(storage_provider, owner, publication)
            )
        if transaction_scope is None:
            session.require_coherent_read()
        else:
            session.require_participants(transaction_scope)
        session.require_observed_history(publication.history)
        changes = session.preparation_changes.read(
            cursor=publication.cursor,
            runtime_only=True,
            scope=transaction_scope,
        )
        if changes.invalidate_all or changes.changed_keys:
            raise ScopedPermissionGrantReadError("Exact authority runtime changed.")
        yield session
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if storage_session is None and cleanup is not None and cleanup.confirmed is not True:
        raise ScopedPermissionGrantReadError("Exact authority read cleanup is unconfirmed.")


def _require_authority_publication(*, home, runtime_loading_result, storage_provider):
    publication = getattr(runtime_loading_result, "_publication_metadata", None)
    if (
        storage_provider is None
        or publication is None
        or publication.storage_provider is not storage_provider
        or publication.history is None
        or publication.home != resolve_home(home)
        or not runtime_loading_result.active_capabilities.sealed
    ):
        raise ScopedPermissionGrantReadError("Exact authority runtime is unavailable.")
    return publication
