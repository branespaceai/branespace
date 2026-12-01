"""Installed-product, real-Safari transient live-activity acceptance phase."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from tools.web_shell.acceptance.agentic_ui import AgenticUi, LiveActivityUi
from tools.web_shell.acceptance.live_activity_ollama import (
    ScriptedOllama,
    eviction_scenario,
    happy_scenario,
    held_terminal_scenario,
    malformed_scenario,
    scripted_ollama,
    truncated_scenario,
)
from tools.web_shell.acceptance.live_model_session import BasicSessionCommands, authorize_basic_text
from tools.web_shell.acceptance.phase_contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import BrowserPhase, safari_phase
from tools.web_shell.runtime_harness.runtime import (
    InstalledWebShell,
    LifecycleObservation,
    installed_web_shell_workspace,
)

_HAPPY_FIRST = "A genuine streamed "
_HAPPY_FINAL = "A genuine streamed response."
_EVICTION_DELTA_COUNT = 520
_MAX_METADATA_READS_PER_STEP = 64
# Reopening the complete tab layout for each admission uses up to 209 tags reads
# in the installed Shell. The focused tab return also reads profile readiness.
_MAX_TOTAL_TAGS_READS = 256
_MAX_TOTAL_SHOW_READS = 64
_PROVIDER_SCENARIO_COUNT = 6
_PROVISIONAL_ONLY = "provisional only"
_MALFORMED_BODY = "{not-json}"
_RESOURCE_CUSTODY_SCRIPT = "".join(
    (
        "return performance.getEntriesByType('resource').every(entry=>",
        "!entry.name.includes('#')&&!entry.name.includes('branespace_handoff')",
        "&&!entry.name.includes('branespace_presenter_handoff'));",
    )
)


@dataclass(frozen=True, slots=True)
class _LiveOutcome:
    buffer_delta_count: int
    hard_loss: LifecycleObservation
    launch_count: int
    reconnect_count: int
    terminal_failure_count: int


@dataclass(frozen=True, slots=True)
class _BeforeLossOutcome:
    buffer_delta_count: int
    process_loss_session_id: str


@dataclass(slots=True)
class _MetadataReads:
    peer: ScriptedOllama
    previous: tuple[int, int] = (0, 0)
    by_step: dict[str, tuple[int, int]] = field(default_factory=dict)

    def checkpoint(self, step: str) -> None:
        current = self.peer.metadata_request_counts()
        tags = current[0] - self.previous[0]
        show = current[1] - self.previous[1]
        if not (
            0 <= tags <= _MAX_METADATA_READS_PER_STEP and 0 <= show <= _MAX_METADATA_READS_PER_STEP
        ):
            raise WebShellAcceptanceError("live-activity metadata exceeded its operation budget")
        earlier = self.by_step.get(step, (0, 0))
        self.by_step[step] = (earlier[0] + tags, earlier[1] + show)
        self.previous = current


def run(context: AcceptanceContext) -> Mapping[str, object]:
    model_id, model_digest = _locked_inference_coordinate(context)
    with (
        scripted_ollama(
            model_id=model_id, model_digest=model_digest, model_lock=context.lock
        ) as peer,
        installed_web_shell_workspace(context) as workspace,
        safari_phase(context) as browser,
    ):
        profile = workspace.prepare_ollama_agentic_profile(
            scripted_ollama_base_url=peer.base_url,
        )
        if profile.model_id != model_id or profile.endpoint_kind != "scripted_loopback":
            raise WebShellAcceptanceError("live-activity installed profile was invalid")

        reads = _MetadataReads(peer)
        commands = BasicSessionCommands.review(context.installed_python, workspace, profile)
        with workspace.launch() as product:
            with _visited_agentic_product(browser, product) as ui:
                authorize_basic_text(ui, commands)
                reads.checkpoint("setup")
                outcome = _exercise_before_core_loss(
                    ui, peer, model_id=model_id, commands=commands, metadata=reads
                )
            hard_loss = product.force_core_loss()

        peer.release("process_loss")
        peer.wait_completed("process_loss")
        workspace.require_quiescent()

        before_restart_requests = peer.request_count()
        with (
            workspace.launch() as restarted_product,
            _visited_agentic_product(
                browser,
                restarted_product,
                expected_session_id=outcome.process_loss_session_id,
            ) as restarted,
        ):
            if (
                restarted.wait_latest_state(
                    {"outcome_unknown"},
                    previous_turn_count=0,
                )
                != "outcome_unknown"
            ):
                raise WebShellAcceptanceError(
                    "live-activity Core loss did not preserve uncertainty"
                )
            restarted_live = LiveActivityUi(restarted)
            restarted_live.wait_no_provisional_output()
            restarted_live.require_private_fragments_absent((_PROVISIONAL_ONLY,))
            restarted.refresh()
            restarted.wait_session(outcome.process_loss_session_id)
            if (
                restarted.wait_latest_state(
                    {"outcome_unknown"},
                    previous_turn_count=0,
                )
                != "outcome_unknown"
                or peer.request_count() != before_restart_requests
            ):
                raise WebShellAcceptanceError("live-activity Core loss redispatched provider work")

        lifecycle = workspace.require_quiescent()
        reads.checkpoint("navigation")
        observation = peer.observation()
        session = browser.evidence()

    if lifecycle != hard_loss:
        raise WebShellAcceptanceError("live-activity lifecycle custody was inconsistent")
    if (
        observation.generate_request_count != _PROVIDER_SCENARIO_COUNT
        or observation.completed_scenario_count != _PROVIDER_SCENARIO_COUNT
        or not 1 <= observation.tags_request_count <= _MAX_TOTAL_TAGS_READS
        or not 1 <= observation.show_request_count <= _MAX_TOTAL_SHOW_READS
    ):
        raise WebShellAcceptanceError("live-activity provider protocol count was invalid")

    result = _LiveOutcome(
        buffer_delta_count=outcome.buffer_delta_count,
        hard_loss=hard_loss,
        launch_count=2,
        reconnect_count=1,
        terminal_failure_count=2,
    )
    return phase_evidence(
        "live_activity",
        {
            "buffer_evicted_delta_count": _EVICTION_DELTA_COUNT - result.buffer_delta_count,
            "cancellation_fenced_completion": True,
            "client_disconnect_count": observation.client_disconnect_count,
            "completed_reconciliation_count": 2,
            "core_status_visible": True,
            "fresh_product_generation_count": result.launch_count + 1,
            "fresh_launcher_count": result.launch_count,
            "generate_request_count": observation.generate_request_count,
            "hard_loss_outcome_unknown": True,
            "hard_loss_redispatch_count": 0,
            "metadata_setup_tags": reads.by_step["setup"][0],
            "metadata_setup_show": reads.by_step["setup"][1],
            "metadata_navigation_tags": reads.by_step["navigation"][0],
            "metadata_navigation_show": reads.by_step["navigation"][1],
            "metadata_peak_turn_tags": max(
                value[0]
                for key, value in reads.by_step.items()
                if key not in {"navigation", "setup"}
            ),
            "metadata_peak_turn_show": max(
                value[1]
                for key, value in reads.by_step.items()
                if key not in {"navigation", "setup"}
            ),
            "metadata_show_request_count": observation.show_request_count,
            "metadata_tags_request_count": observation.tags_request_count,
            "orphan_child_count": result.hard_loss.orphan_child_count,
            "orphan_listener_count": result.hard_loss.orphan_listener_count,
            "provider_scenario_count": observation.completed_scenario_count,
            "provider_scenario_record_sha256": observation.scenario_record_sha256,
            "reconnect_count": result.reconnect_count,
            "reconnect_redispatch_count": 0,
            "stream_failure_count": result.terminal_failure_count,
            "transient_content_survival_count": 0,
        },
        webdriver_sessions=(session,),
    )


def _exercise_before_core_loss(
    ui: AgenticUi,
    peer: ScriptedOllama,
    *,
    model_id: str,
    commands: BasicSessionCommands,
    metadata: _MetadataReads,
) -> _BeforeLossOutcome:
    live = LiveActivityUi(ui)

    peer.enqueue(happy_scenario(model_id=model_id))
    previous = _submit(ui, commands, "Exercise live replay and exact durable reconciliation.")
    peer.wait_held("happy")
    live.wait_core_status()
    live.wait_provisional_exact(_HAPPY_FIRST)
    happy_request_count = peer.request_count()
    live.reconnect_current_stream()
    live.wait_provisional_exact(_HAPPY_FIRST)
    if peer.request_count() != happy_request_count:
        raise WebShellAcceptanceError("live-activity reconnect redispatched provider work")
    peer.release("happy")
    peer.wait_completed("happy")
    _require_terminal(ui, previous_turn_count=previous, expected={"completed"})
    if ui.latest_output() != _HAPPY_FINAL:
        raise WebShellAcceptanceError("live-activity durable reconciliation changed output")
    live.wait_no_provisional_output()

    metadata.checkpoint("happy")
    _new_session(ui)
    metadata.checkpoint("navigation")
    peer.enqueue(eviction_scenario(model_id=model_id, delta_count=_EVICTION_DELTA_COUNT))
    previous = _submit(ui, commands, "Exercise bounded live buffer loss and final reconciliation.")
    peer.wait_held("eviction")
    live.wait_provisional_exact("x" * _EVICTION_DELTA_COUNT)
    eviction_request_count = peer.request_count()
    eviction_session_id = ui.session_id()
    ui.driver.refresh()
    ui.wait_session(eviction_session_id)
    ui.wait_latest_state({"running"}, previous_turn_count=previous)
    observed_delta_count = live.wait_evicted_unit_output(
        unit="x",
        original_count=_EVICTION_DELTA_COUNT,
    )
    if peer.request_count() != eviction_request_count:
        raise WebShellAcceptanceError("live-activity reload redispatched provider work")
    peer.release("eviction")
    peer.wait_completed("eviction")
    _require_terminal(ui, previous_turn_count=previous, expected={"completed"})
    if ui.latest_output() != "x" * _EVICTION_DELTA_COUNT:
        raise WebShellAcceptanceError("live-activity buffer loss changed durable output")
    live.wait_no_provisional_output()
    ui.refresh()
    ui.wait_session(eviction_session_id)
    if ui.latest_output() != "x" * _EVICTION_DELTA_COUNT:
        raise WebShellAcceptanceError("live-activity final output did not survive reload")

    metadata.checkpoint("eviction")
    _new_session(ui)
    metadata.checkpoint("navigation")
    peer.enqueue(malformed_scenario())
    previous = _submit(ui, commands, "Exercise malformed provider stream closure.")
    peer.wait_completed("malformed")
    _require_terminal(
        ui,
        previous_turn_count=previous,
        expected={"failed", "outcome_unknown"},
    )
    live.wait_no_provisional_output()
    live.require_private_fragments_absent((_MALFORMED_BODY,))
    if ui.output_count() != 0:
        raise WebShellAcceptanceError("malformed live stream produced durable output")

    metadata.checkpoint("malformed")
    _new_session(ui)
    metadata.checkpoint("navigation")
    peer.enqueue(truncated_scenario(model_id=model_id))
    previous = _submit(ui, commands, "Exercise truncated provider stream closure.")
    peer.wait_held("truncated")
    live.wait_provisional_exact(_PROVISIONAL_ONLY)
    peer.release("truncated")
    peer.wait_completed("truncated")
    _require_terminal(
        ui,
        previous_turn_count=previous,
        expected={"failed", "outcome_unknown"},
    )
    live.wait_no_provisional_output()
    live.require_private_fragments_absent((_PROVISIONAL_ONLY,))
    if ui.output_count() != 0:
        raise WebShellAcceptanceError("truncated live stream produced durable output")

    metadata.checkpoint("truncated")
    _new_session(ui)
    metadata.checkpoint("navigation")
    peer.enqueue(held_terminal_scenario(model_id=model_id, name="cancellation"))
    previous = _submit(ui, commands, "Exercise cancellation fencing after provider dispatch.")
    peer.wait_held("cancellation")
    live.wait_provisional_exact(_PROVISIONAL_ONLY)
    cancellation_request_count = peer.request_count()
    ui.stop_active_turn()
    ui.wait_latest_state({"cancellation_requested"}, previous_turn_count=previous)
    peer.release("cancellation")
    peer.wait_completed("cancellation")
    _require_terminal(ui, previous_turn_count=previous, expected={"cancelled"})
    if peer.request_count() != cancellation_request_count or ui.output_count() != 0:
        raise WebShellAcceptanceError("live-activity cancellation crossed its fence")
    live.wait_no_provisional_output()
    live.require_private_fragments_absent((_PROVISIONAL_ONLY,))

    metadata.checkpoint("cancellation")
    process_loss_session_id = _new_session(ui)
    metadata.checkpoint("navigation")
    peer.enqueue(held_terminal_scenario(model_id=model_id, name="process_loss"))
    previous = _submit(ui, commands, "Exercise process-generation loss after provider dispatch.")
    peer.wait_held("process_loss")
    live.wait_provisional_exact(_PROVISIONAL_ONLY)
    ui.wait_latest_state({"running"}, previous_turn_count=previous)

    metadata.checkpoint("process_loss")
    return _BeforeLossOutcome(
        buffer_delta_count=observed_delta_count,
        process_loss_session_id=process_loss_session_id,
    )


def _submit(ui: AgenticUi, commands: BasicSessionCommands, goal: str) -> int:
    if ui.transcript().states:
        raise WebShellAcceptanceError("live-activity scenario session was not fresh")
    session_id = ui.session_id()
    commands.submit(session_id, goal)
    # The HTTP stream closes when the visible conversation has no active turn.
    # Read the turn just admitted by the CLI and attach the real browser observer.
    LiveActivityUi(ui).revisit_session_tab()
    return 0


def _new_session(ui: AgenticUi) -> str:
    session_id = ui.open_new_session()
    if ui.transcript().states:
        raise WebShellAcceptanceError("live-activity new session was not empty")
    return session_id


def _require_terminal(
    ui: AgenticUi,
    *,
    previous_turn_count: int,
    expected: set[str],
) -> str:
    state = ui.wait_terminal(previous_turn_count=previous_turn_count)
    if state not in expected:
        raise WebShellAcceptanceError("live-activity terminal state was invalid")
    return state


@contextmanager
def _visited_agentic_product(
    browser: BrowserPhase,
    product: InstalledWebShell,
    *,
    expected_session_id: str | None = None,
) -> Iterator[AgenticUi]:
    browser.preflight_origin(product.launch.origin)
    browser.driver.navigate(_trusted_agentic_url(product, expected_session_id))
    ui = AgenticUi(browser)
    try:
        ui.wait_ready()
        session_id = ui.wait_session(expected_session_id)
        _require_scrubbed_agentic_url(
            browser,
            origin=product.launch.origin,
            session_id=session_id,
        )
        yield ui
    except BaseException:
        with suppress(BaseException):
            browser.clear_origin_storage()
        raise
    else:
        browser.require_storage_postcondition(record_required=True)
        browser.clear_origin_storage()


def _trusted_agentic_url(
    product: InstalledWebShell,
    session_id: str | None,
) -> str:
    trusted = urlsplit(product.launch.url())
    query = "" if session_id is None else urlencode({"session": session_id})
    return urlunsplit((trusted.scheme, trusted.netloc, trusted.path, query, trusted.fragment))


def _require_scrubbed_agentic_url(
    browser: BrowserPhase,
    *,
    origin: str,
    session_id: str,
) -> None:
    current = urlsplit(browser.driver.current_url())
    try:
        query = parse_qs(current.query, strict_parsing=True)
    except ValueError:
        raise WebShellAcceptanceError("live-activity browser URL custody failed") from None
    if (
        f"{current.scheme}://{current.netloc}" != origin
        or current.path != "/"
        or query != {"session": [session_id]}
        or current.fragment
        or browser.driver.execute_script(_RESOURCE_CUSTODY_SCRIPT) is not True
    ):
        raise WebShellAcceptanceError("live-activity browser URL custody failed")


def _locked_inference_coordinate(context: AcceptanceContext) -> tuple[str, str]:
    models = context.lock.get("models")
    inference = models.get("inference") if type(models) is dict else None
    if type(inference) is not dict:
        raise WebShellAcceptanceError("live-activity locked inference model is unavailable")
    model_id = inference.get("model_id")
    digest = inference.get("manifest_sha256")
    if (
        type(model_id) is not str
        or not model_id
        or model_id != model_id.strip()
        or len(model_id.encode("utf-8")) > 255
        or type(digest) is not str
        or len(digest) != 71
        or not digest.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in digest[7:])
    ):
        raise WebShellAcceptanceError("live-activity locked inference model is invalid")
    return model_id, digest[7:]


__all__ = ("run",)
