"""Exact selected persistence for the admitted personal function-tool callbacks.

This composes existing participants, not another grant or worker authority.
Lifecycle publication and cross-thread cancellation have separate owners.
"""

from contextlib import contextmanager

from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.durable import (
    _lineage_matches,
    _phase_states_match,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
    require_private_turn_in_session,
)
from branespace.app.services.agents.sessions.personal.artifacts import (
    require_private_attachments,
)
from branespace.app.services.agents.sessions.personal.storage import SELECTED_FUNCTION_TOOL_PROFILES
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SelectedFunctionToolCurrentness:
    def __init__(self, *, storage, history, profile, authority_scope, computer, remote_context):
        publication = profile.agent.generation._publication_metadata
        resource = computer._run_resource
        origin = authority_scope.payload["initiator"]["command_origin"]
        remote = remote_context
        if origin == "remote.channel":
            from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority

            if (
                type(remote) is not _RemoteTurnAuthority
                or remote.initiator.payload != authority_scope.payload["initiator"]
                or remote.home != profile.home
                or remote._history != history
            ):
                raise ValueError("function_tool_selected_remote_custody_unavailable")
        elif origin not in {"local.cli", "local.http"} or remote is not None:
            raise ValueError("function_tool_selected_currentness_unavailable")
        if (
            storage is None
            or type(history) is not CoreHistoryAdmission
            or profile.record.document.execution_profile not in SELECTED_FUNCTION_TOOL_PROFILES
            or any(
                tool.binding.payload["authentication_class"]
                not in {"none", "static_bearer", "oauth_bearer"}
                for tool in profile.remote_tools
            )
            or resource._storage_history != history
            or publication is None
            or publication.home != profile.home
            or (publication.cursor.store_id, publication.cursor.history_id)
            != (history.identity.store_id, history.history_id)
        ):
            raise ValueError("function_tool_selected_currentness_unavailable")
        self.storage, self.history = storage, history
        self._remote_context = remote
        self._home = profile.home
        self._execution_profile = profile.record.document.execution_profile
        self._participants = self._current_participants()
        self._scope = None
        self._snapshot_depth = 0
        with self.snapshot():
            pass

    def _current_participants(self):
        session = self.storage
        return tuple(
            getattr(session, name)
            for name in (
                "transactions",
                "history",
                "runtime",
                "sequential_delegations",
                "scoped_permissions",
                "function_tool_turns",
                "personal_turns",
                "local_identity",
                "events",
                "branes",
                "relations",
                "ownership",
                "channel_records",
                "sequential_computer_operations",
                "sequential_computer_approvals",
            )
        )

    def _require_identity(self):
        if any(
            a is not b
            for a, b in zip(self._current_participants(), self._participants, strict=True)
        ):
            raise ValueError("function_tool_selected_participants_changed")
        self.storage.history.require_current(self.history)

    def require(self, scope=None):
        # Callback methods without a scope argument join only the writer that
        # their immediately preceding admission checkpoint authenticated.
        current = self._scope if scope is None else scope
        self.storage.require_participants(current)
        self._require_identity()
        self._scope = current

    @contextmanager
    def snapshot(self):
        with self.storage.read_snapshot():
            self._require_identity()
            self._snapshot_depth += 1
            try:
                yield
                self._require_identity()
            finally:
                self._snapshot_depth -= 1

    @contextmanager
    def candidate_read(self):
        # Model T1 already owns a writer; native callbacks ask before T1.
        # A failed participant/history check must never become a new snapshot.
        try:
            self.storage.transactions.require_active(self._scope)
        except TransactionScopeError:
            with self.snapshot():
                yield
        else:
            self.require()
            yield
            self.require()

    def turn(self, *, job_id, run_id):
        if self._snapshot_depth:
            self._require_identity()
        else:
            self.require()
        rows = self.storage.function_tool_turns.for_run(job_id=job_id, run_id=run_id)
        if rows is None:
            raise ValueError("function_tool_selected_turn_missing")
        principal = require_personal_scope(self.storage)
        owned = require_private_turn_in_session(self.storage, rows.turn)
        if owned.execution_profile != self._execution_profile:
            raise ValueError("function_tool_selected_turn_changed")
        require_private_attachments(
            self._home, self.storage, principal, owned.attachments, record=owned
        )
        return rows

    def lifecycle(self, live, *, phase, scope, job, run, delegation):
        if phase is SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK:
            if scope is None:
                if not self._snapshot_depth:
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
                self._require_identity()
            else:
                self.require(scope)
        elif phase in {
            SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
            SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
        }:
            self.require(scope)
        else:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        if not _phase_states_match(
            phase=phase, job=job, run=run, delegation=delegation
        ) or not _lineage_matches(
            captured_job=live._job,
            captured_run=live._run,
            captured_delegation=live._delegation,
            binding=live._binding,
            authority_scope=live._authority,
            job=job,
            run=run,
            delegation=delegation,
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        if (
            self.storage.runtime.get_job(job.id) != job
            or self.storage.runtime.get_run(run.id) != run
            or self.storage.sequential_delegations.get(delegation.delegation_id) != delegation
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        return SEQUENTIAL_EXECUTION_CURRENT
