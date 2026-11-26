"""One writer for the original local MCP conversation Context selection.

Detached binding and dependency inputs precede acquisition. The selected writer
owns fresh metadata and canonical Context facts; nothing authorizes later consent
or model disclosure, and no provisional preparation frontier is published.
"""

from contextlib import contextmanager
from threading import get_ident

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.function_tools.preparation.initial_observation import (
    _source_provider,
)
from branespace.app.services.agents.tools.preparation.index import ProfilePreparationStale
from branespace.app.services.agents.tools.preparation.profile import (
    _require_computer_source,
    function_tool_profile_binding_payload,
)
from branespace.app.services.agents.tools.preparation.storage import (
    require_profile_readiness_after_read,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)


def prepare_context_selection_owner(*, profile, computer, memory, web_roles):
    """Select the original metadata path before invoking replaceable callbacks."""
    if memory is not None or web_roles is not None:
        return None
    provider = _source_provider(profile, computer)
    if provider is None:
        return None
    return _ContextSelectionOwner(profile, computer, provider)


class _ContextSelectionOwner:
    def __init__(self, profile, computer, provider):
        self._profile, self._computer, self._provider = profile, computer, provider
        self._publication = profile.agent.generation._publication_metadata
        self._history = self._publication.history
        self._thread, self._entered = get_ident(), False
        self._readiness = []
        self._require_metadata()
        self.binding = SequentialAgentRunBinding(
            function_tool_profile_binding_payload(
                profile,
                computer,
                profile._binding_fields(computer, None),
            )
        )
        # Both one-use observations retain the pre-acquisition dependency
        # interval. The second must not rebase to this writer's own event.
        self._observations = (
            profile._capture_configuration_observation(),
            profile._capture_configuration_observation(),
        )

    def _require_metadata(self):
        if (
            self._thread != get_ident()
            or _source_provider(self._profile, self._computer) is not self._provider
            or self._profile.agent.generation._publication_metadata is not self._publication
            or self._publication.history != self._history
            or self._computer._storage_history != self._history
        ):
            raise TransactionScopeError("Context selection changed its captured metadata.")

    def _require_current(self, session, scope, observation):
        self._require_metadata()
        transactions = session.transactions
        checkpoint = transactions.phase_checkpoint(scope)
        session.require_participants(scope)
        session.history.require_current(self._history, scope=scope)
        profile, configuration = self._profile, self._profile._configuration
        try:
            try:
                changes = session.preparation_changes.read(cursor=observation.cursor, scope=scope)
            except BaseException:
                configuration.lease.fail_observation(observation)
                raise
            configuration.lease.reconcile_observation(observation, changes, publish=False)
            configuration._require_profile_matches(profile)
            observations = {}
            for tool in profile.remote_tools:
                tool._require_current_with_observations(
                    observations,
                    _storage_session=session,
                    _transaction_scope=scope,
                )
            self._readiness.extend(observations.values())
            profile._require_captured_binding(self.binding, computer=self._computer)
            _require_computer_source(
                profile,
                self._computer,
                storage_session=session,
                transaction_scope=scope,
            )
            configuration.lease.require_local_configuration(configuration)
            configuration._require_profile_matches(profile)
        except ProfilePreparationStale as error:
            profile._configuration_failure(error)
        self._require_metadata()
        if session.transactions is not transactions:
            raise TransactionScopeError("Context selection changed its transaction owner.")
        session.require_participant_lifetime(scope)
        transactions.require_phase_unchanged(scope, checkpoint)

    @contextmanager
    def transaction(self):
        if self._entered or self._thread != get_ident():
            raise TransactionScopeError("Context selection writer is unavailable or already used.")
        self._entered = True
        committed = False
        try:
            self._require_metadata()
            with (
                plugin_runtime_callback_gate(),
                self._provider.phase_session(expected_history=self._history) as owner,
            ):
                # Ordinary graph/event participants keep their native checks.
                # This owner never acknowledges arbitrary callback writes.
                with owner.transaction() as (session, scope):
                    self._require_current(session, scope, self._observations[0])
                    yield session, scope
                    self._require_current(session, scope, self._observations[1])
                committed = True
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is None or cleanup.confirmed is not True:
                raise TransactionCommittedCleanupError("Context selection cleanup is unconfirmed.")
            self._require_metadata()
            require_profile_readiness_after_read(self._profile, self._readiness)
        except TransactionOutcomeUnknownError:
            raise
        except TransactionCommittedCleanupError as error:
            raise TransactionOutcomeUnknownError(
                "Context selection cleanup is unconfirmed."
            ) from error
        except BaseException as error:
            if committed:
                raise TransactionOutcomeUnknownError(
                    "Context selection acknowledgement is unavailable."
                ) from error
            raise
