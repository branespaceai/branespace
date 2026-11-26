"""One selected writer for the original personal MCP acceptance command.

Captured Profile/history inputs are inert. Current dependency and saved-catalog
facts belong to this writer after acquisition, including its final validation.
No observation publishes a preparation frontier or authorizes a later Run.
Custom metadata dispatch and other intake owners keep their ordinary path.
"""

from contextlib import contextmanager
from threading import get_ident

from branespace.app.runtime.storage.managed_history import has_native_phase_reader
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.personal.storage import (
    PersonalExecutionStorage,
    PersonalTurnAccess,
    PersonalTurnSession,
)
from branespace.app.services.agents.tools.authority.binding_observation import _plain_fields
from branespace.app.services.agents.tools.preparation import profile as profile_module
from branespace.app.services.agents.tools.preparation import services as tool_services
from branespace.app.services.agents.tools.preparation.configuration import (
    _initial_profile_sources,
)
from branespace.app.services.agents.tools.preparation.index import ProfilePreparationStale
from branespace.app.services.agents.tools.preparation.profile import FunctionToolProfileUnavailable
from branespace.app.services.agents.tools.preparation.storage import (
    require_profile_readiness_after_read,
    runtime_storage_provider,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

_CHECK_TYPED_AUTHORIZATIONS = tool_services._require_typed_authorizations


def prepare_submission_owner(*, execution, profile, preparation, remote):
    """Select before invoking any replaceable metadata callback; never acquire."""
    if remote or preparation is not profile or type(execution) is not PersonalExecutionStorage:
        return None
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    if not _original_sources(execution, profile, provider):
        return None
    return _PersonalSubmissionOwner(execution, profile, provider)


def _original_sources(execution, profile, provider):
    return (
        _plain_fields(execution, ("provider", "expected_history"))
        and execution.provider is provider
        and has_native_phase_reader(provider)
        and _CHECK_TYPED_AUTHORIZATIONS is profile_module._require_typed_authorizations
        and _CHECK_TYPED_AUTHORIZATIONS is tool_services._require_typed_authorizations
        and _initial_profile_sources(profile, provider, consumer_local=True, native_metadata=True)
        and execution.expected_history
        in (None, profile.agent.generation._publication_metadata.history)
    )


class _PersonalSubmissionOwner:
    """Thread-affine metadata and one writer; no repository or verdict escapes."""

    def __init__(self, execution, profile, provider):
        self._execution, self._profile, self._provider = execution, profile, provider
        self._publication = profile.agent.generation._publication_metadata
        self.history = self._publication.history
        # Each check consumes its own observation. Both retain the same captured
        # dependency interval; neither may rebase to this command's own writes.
        self._observations = (
            profile._capture_configuration_observation(),
            profile._capture_configuration_observation(),
        )
        self._thread, self._entered = get_ident(), False
        self._readiness = []

    def _require_metadata(self):
        if (
            self._thread != get_ident()
            or not _original_sources(self._execution, self._profile, self._provider)
            or self._profile.agent.generation._publication_metadata is not self._publication
            or self._publication.history != self.history
            or self._execution.expected_history not in (None, self.history)
        ):
            raise FunctionToolProfileUnavailable("function_tool_submission_owner_changed")

    def _require_current(self, session, scope, observation):
        """Preserve both command checks on the same serialized native scope."""
        self._require_metadata()
        transactions = session.transactions
        checkpoint = transactions.phase_checkpoint(scope)
        session.require_participants(scope)
        session.history.require_current(self.history, scope=scope)
        profile, configuration = self._profile, self._profile._configuration
        try:
            try:
                changes = session.preparation_changes.read(cursor=observation.cursor, scope=scope)
            except BaseException:
                configuration.lease.fail_observation(observation)
                raise
            configuration.lease.reconcile_observation(observation, changes, publish=False)
            # profile_read_session previously owned this publication check in
            # a separate snapshot. The accepting writer now owns it as well.
            runtime = session.preparation_changes.read(
                cursor=self._publication.cursor,
                runtime_only=True,
                scope=scope,
            )
            if runtime.invalidate_all or runtime.changed_keys:
                raise FunctionToolProfileUnavailable("profile_runtime_publication_changed")
            configuration._require_profile_matches(profile)
            _CHECK_TYPED_AUTHORIZATIONS(profile, storage_session=session, transaction_scope=scope)
            observations = {}
            for tool in profile.remote_tools:
                tool._require_current_with_observations(
                    observations,
                    _storage_session=session,
                    _transaction_scope=scope,
                )
            self._readiness.extend(observations.values())
            configuration.lease.require_local_configuration(configuration)
            configuration._require_profile_matches(profile)
        except ProfilePreparationStale as error:
            profile._configuration_failure(error)
        except RemoteFunctionToolUnavailable:
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable") from None
        self._require_metadata()
        if session.transactions is not transactions:
            raise TransactionScopeError("Submission validation changed its transaction owner.")
        session.require_participant_lifetime(scope)
        transactions.require_phase_unchanged(scope, checkpoint)

    @contextmanager
    def transaction(self, *, execution_profile, admitted=False):
        if self._entered or self._thread != get_ident():
            raise TransactionScopeError("Submission writer is unavailable or already used.")
        self._entered = True
        committed = False
        try:
            self._require_metadata()
            with self._provider.phase_session(expected_history=self.history) as owner:
                # Only the selected complete command requests observation custody.
                # Its excluded/replay paths leave without writing and start a new
                # ordinary owner; generic callbacks retain their original guards.
                boundary = (
                    owner.admitted_transaction(
                        runtime_hint=self._publication.cursor,
                        profile_hint=self._observations[0].cursor,
                    )
                    if admitted
                    else owner.transaction()
                )
                with boundary as acquired:
                    session, scope = acquired[:2]
                    self._require_current(session, scope, self._observations[0])
                    principal = require_personal_scope(session)
                    yield PersonalTurnSession(
                        session,
                        scope,
                        principal,
                        PersonalTurnAccess(
                            session.personal_turns, principal, (execution_profile,), scope
                        ),
                        session.brane_commands,
                    )
                    self._require_current(session, scope, self._observations[1])
                committed = True
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is None or cleanup.confirmed is not True:
                raise TransactionCommittedCleanupError("Submission cleanup is unconfirmed.")
            self._require_metadata()
            require_profile_readiness_after_read(self._profile, self._readiness)
        except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
            raise
        except BaseException as error:
            if committed:
                raise TransactionCommittedCleanupError(
                    "Committed submission cleanup is unconfirmed."
                ) from error
            raise
