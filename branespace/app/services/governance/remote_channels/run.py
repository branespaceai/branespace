"""Host custody of an admitted channel turn, before and after its Run exists."""

from datetime import UTC, datetime, timedelta
from threading import Event, current_thread
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_private_turn_in_session,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.governance.channel_transport import CHANNEL_SEND_CAPABILITY
from branespace.kernel.domain.governance.remote_channels import RemoteChannelUnavailable

from .control import _ChannelTurnAdmission
from .presenter import _ChannelRouteControls, _RemotePresenterSession, _RemoteRunPresenter
from .queries import _authority_from_session


class _RemoteTurnAuthority:
    """One accepted message, never a local command or a reusable channel credential."""

    def __init__(self, admission, claimed, controls, *, lifetime_seconds):
        if (
            type(admission) is not _ChannelTurnAdmission
            or type(controls) is not _ChannelRouteControls
            or controls.transport is not admission.transport
            or type(lifetime_seconds) is not int
            or not 1 <= lifetime_seconds <= 86_400
        ):
            raise RemoteChannelUnavailable("remote_turn_authority_unavailable")
        admission.require_current()
        self.admission, self.controls, self.claimed = admission, controls, claimed
        self.route, self.home = admission.binding, admission.transport.calls.home
        self._storage_provider = admission.transport.calls._storage_provider
        self.context = self.route.approval_context(claimed.turn_id)
        self.initiator = AgentRunInitiator.for_remote_channel(self.route, turn_id=claimed.turn_id)
        self.session = _RemotePresenterSession(
            str(uuid4()),
            (datetime.now(UTC) + timedelta(seconds=lifetime_seconds)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
        )
        self.cancelled, self._closed = Event(), Event()
        self._thread, self.presenter = current_thread(), None
        self.require_current()
        with (
            self._storage_provider.session(readonly=True) as storage,
            storage.read_snapshot(),
        ):
            self._history = storage.history.current()
            self.require_in_session(storage)

    def require_current(self):
        if (
            current_thread() is not self._thread
            or self.cancelled.is_set()
            or self._closed.is_set()
            or datetime.now(UTC) >= datetime.fromisoformat(self.session.expires_at)
            or not self.controls.transport.receiver.active
        ):
            raise RemoteChannelUnavailable("remote_turn_authority_unavailable")
        self.controls.transport.require_current(CHANNEL_SEND_CAPABILITY)
        return self.session

    def require_in_session(self, storage):
        from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
            require_function_tool_turn,
        )

        self.require_current()
        storage.history.require_current(self._history)
        authority = _authority_from_session(storage)
        route = authority.require_active(self.route.route_id, self.route.revision)
        receipt = authority.admission(self.route.route_id, self.admission.message.external_id)
        rows = storage.function_tool_turns.by_id(self.claimed.turn_id)
        turn = None if rows is None else require_function_tool_turn(rows)
        if (
            not route.configuration.allow_submit
            or not route.configuration.allow_review
            or route.configuration.binding(
                revision=route.revision, host_generation=self.route.host_generation
            )
            != self.route
            or receipt is None
            or receipt["result_event_id"] != self.claimed.accepted_event_id
            or turn is None
            or turn.state.value != "running"
            or turn.command_origin != "remote.channel"
            or turn.conversation_id != self.route.session_id
            or turn.selection.preset_id != self.route.profile_id
            or turn.selection.preset_revision != self.route.profile_revision
            or turn.accepted_event_id != self.claimed.accepted_event_id
            or turn.claimed_generation_id != self.claimed.claimed_generation_id
        ):
            raise RemoteChannelUnavailable("remote_turn_authority_unavailable")
        return require_private_turn_in_session(storage, turn)

    def bind_run(self, custody):
        from branespace.app.services.agents.runs.function_tools.preparation.launch_custody import (
            FunctionToolInitialLaunchCustody,
        )

        self.require_current()
        if (
            type(custody) is not FunctionToolInitialLaunchCustody
            or custody._prepared.remote is not self
            or self.presenter is not None
            or custody._turn.turn_id != self.claimed.turn_id
            or custody._prepared.authority.payload["initiator"] != self.initiator.payload
        ):
            raise RemoteChannelUnavailable("remote_run_authority_unavailable")
        with (
            self._storage_provider.session(readonly=True) as storage,
            storage.read_snapshot(),
        ):
            turn = self.require_in_session(storage)
            if (turn.run_id, turn.job_id) != (custody._turn.run_id, custody._turn.job_id):
                raise RemoteChannelUnavailable("remote_run_authority_unavailable")
        self.presenter = _RemoteRunPresenter(
            self.controls,
            turn_id=turn.turn_id,
            run_id=turn.run_id,
            deadline=self.session.expires_at,
            cancelled=self.cancelled,
            _session=self.session,
        )
        return self.presenter

    def notify_cancellation(self):
        self.cancelled.set()
        if self.presenter is not None:
            self.presenter.notify_cancellation()

    def close(self):
        self._closed.set()
        if self.presenter is not None:
            self.presenter.close()

    def __repr__(self):
        return "<private admitted remote turn>"

    def __reduce_ex__(self, protocol):
        raise TypeError("remote_turn_not_serializable")
