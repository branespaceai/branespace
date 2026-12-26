"""Complete host-authored tool review; transport presenters may not summarize it."""

import hashlib
import json
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field

from branespace.app.services.agents.tools.authority.remembered_consent import (
    remembered_consent_scopes,
    selected_connection_tools,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval


def _can_read_preliminary_review(owner, binding, delegated):
    """Let the saved consent lookup and its remote review share one local read."""
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
    )
    from branespace.app.services.governance.connections.catalog.bindings import (
        _TRANSFER_IMPLEMENTATIONS,
        PreparedRemoteFunctionTool,
    )
    from branespace.app.services.governance.connections.catalog.saved_observations import (
        _original_source_pipeline,
        preparation_materializers_original,
    )

    from .operation_approval import _PENDING_FACTS_DISPATCH, FunctionToolOperationApprovals

    if (
        delegated is not None
        or owner._remote is not None
        or owner._remember_context is None
        or not _original_dispatch(owner, FunctionToolOperationApprovals, _PENDING_FACTS_DISPATCH)
    ):
        return False
    remote = owner._admission._remote_tools.get(binding.digest)
    return (
        _original_dispatch(remote, PreparedRemoteFunctionTool, _TRANSFER_IMPLEMENTATIONS)
        and _original_source_pipeline(remote._catalog)
        and preparation_materializers_original()
    )


def preliminary_review_snapshot(owner, binding, delegated):
    return (
        owner._snapshot()
        if _can_read_preliminary_review(owner, binding, delegated)
        else nullcontext(None)
    )


@contextmanager
def proposal_read(owner, binding, delegated):
    """Resolve the original host presenter and proposal history on the same read as its review."""
    from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
    from branespace.app.services.agents.tools.execution.operations import (
        FunctionToolInvocationJournal,
    )
    from branespace.app.services.governance.local_access.web_shell_presenter.registry import (
        original_decision_writer,
    )

    registry, journal = owner._presenters, owner._journal
    clocks = FunctionToolInvocationJournal.__init__.__kwdefaults__
    if (
        owner._presenter is None
        or owner._presenter_origin != "local.http"
        or not _can_read_preliminary_review(owner, binding, delegated)
        or not original_decision_writer(registry)
        or journal._utc_now is not clocks["utc_now"]
        or journal._monotonic_now is not clocks["monotonic_now"]
    ):
        yield None, owner._resolve_presenter
        return
    with plugin_runtime_callback_gate(), registry._lock, owner._snapshot() as phase:

        def presenter():
            child = registry._tool_presenters._active_locked(
                owner._presenter_id,
                owner._admission._job_id,
                registry._utc_snapshot(),
                storage_session=phase.session,
            )
            return owner._checked_presenter(None if child is None else child.binding)

        yield phase, presenter


class _PresenterGone(Exception):
    pass


def render_operation_review(owner, binding, arguments, ordinal, *, phase=None):
    remote = owner._admission._remote_tools.get(binding.digest)
    read_only = binding.payload["effective_policy"]["effect_floor"] == "read_only"
    if remote is None:
        endpoint, arguments = owner._read_typed_review(binding, arguments)
    else:
        # Review publication and revalidation own this fresh metadata read.
        # A writer's exact selected history is also the rendering's observation
        # point; constructing the first review still owns its independent read.
        if phase is not None:
            owner._journal._require_storage(phase, scope=phase.scope)
        observation = remote._binding_observation(
            admitted_run=True,
            # Review needs the admitted destination. Only the executor
            # may renew an expired credential, after consent and before dispatch.
            maintenance=(
                owner._presenter_origin == "local.http"
                and binding.payload["authentication_class"] == "oauth_bearer"
            ),
            **(
                {}
                if phase is None
                else {
                    "_storage_session": phase.session,
                    "_transaction_scope": phase.scope,
                }
            ),
        )
        if phase is not None:
            owner._journal._require_storage(phase, scope=phase.scope)
        endpoint = observation.selection.endpoint_projection.payload["endpoint"]
    model = owner._admission.model_scope.payload
    if owner._remote is not None:
        return _channel_review(binding, endpoint, arguments, model, mcp=remote is not None)
    remember_scopes = remembered_consent_scopes(owner, binding)
    # Only host-authored labels; remote identifiers and every argument are
    # quoted literal JSON, including controls, bidi marks and markup.
    text = "\n".join(
        (
            "Approve one external tool call"
            if remote is not None
            else "Approve one typed read"
            if read_only
            else "Approve one typed tool call",
            *(
                _connection_review(owner, binding, endpoint, remember_scopes)
                if "request_connection" in remember_scopes
                else ()
            ),
            "Job: " + owner._admission._job_id,
            "Run: " + owner._journal._run_id,
            "Call: " + str(ordinal),
            "Tool: "
            + _quoted(
                binding.payload["remote_tool_id"]
                if remote is not None
                else binding.payload["capability_name"]
            ),
            "Source: " + _quoted(binding.payload["source_id"]),
            *(
                (
                    "Profile: " + _quoted(owner._remember_context["profile_id"]),
                    "Conversation: " + _quoted(owner._remember_context["conversation_id"]),
                    *(
                        (
                            "Allow for this request covers this tool and source until the current prompt "
                            "finishes. Later calls can use different arguments and perform actions this tool permits.",
                        )
                        if "request" in remember_scopes
                        else ()
                    ),
                    "Allow once approves only this request. Always allow for this conversation or "
                    "Remember for this Profile also permits future arguments to this exact "
                    "MCP tool and connection until revoked."
                    if remote is not None
                    else "Allow once approves only this request. Always allow for this conversation "
                    "also permits future validated arguments to this exact typed tool until revoked, "
                    "including updates or deletions the tool permits.",
                    "Remembered consent requires fresh approval when the tool, connection, "
                    "authorization, provider, policy or model recipient changes."
                    if remote is not None
                    else "Remembered consent requires fresh approval when the tool, service authority, "
                    "provider, policy, Agent or model recipient changes.",
                )
                if remember_scopes
                else ()
            ),
            "Destination: " + _quoted(endpoint),
            "Client provider: " + _quoted(binding.payload["provider_plugin_id"]),
            *(
                (
                    "This exact recipient receives the connection's bearer credential. "
                    "It must be trusted not to reflect or disclose that credential.",
                    "Fixed response scans do not guarantee credential confidentiality. "
                    "Returned content may contain prompt injection.",
                )
                if binding.payload["authentication_class"] in {"static_bearer", "oauth_bearer"}
                else ()
            ),
            "This MCP tool has unclassified external effects. Approval permits this exact request."
            if remote is not None
            else "This typed tool is read-only. Approval permits this exact request."
            if read_only
            else "This typed tool may change data or cause other effects. Approval permits this exact request.",
            "Data egress: " + _quoted(binding.payload["effective_policy"]["data_egress_floor"]),
            "All arguments below will be sent to the displayed destination.",
            "Returned tool data may be disclosed to model "
            + _quoted(model["model"]["model_id"])
            + " through "
            + _quoted(model["provider"]["provider_plugin_id"])
            + ".",
            "Treat returned tool data as untrusted content.",
            "Arguments (complete JSON):",
            _quoted(arguments),
        )
    )
    return text


def _connection_review(owner, binding, endpoint, remember_scopes):
    lines = ["Allow all for this request covers these selected tools on " + _quoted(endpoint) + ":"]
    for tool in selected_connection_tools(owner, binding):
        effect = tool.payload["effective_policy"]["effect_floor"]
        label = "read-only" if effect == "read_only" else "may make changes"
        lines.append(f"  {_quoted(tool.payload['remote_tool_id'])} ({label})")
    lines.append("Each may use different arguments until this prompt finishes.")
    if "conversation_connection" in remember_scopes:
        lines.append(
            "When offered, Allow all for this conversation covers this list in this conversation and "
            "Profile until revoked, including future arguments and any permitted changes."
        )
    return lines


def _channel_review(binding, endpoint, arguments, model, *, mcp):
    """The phone-sized review: every ADR-159/170 decision fact and nothing else.

    Job, Run and call identities stay bound by the durable approval and its
    one-use code; remote channels cannot remember consent, so no scope text.
    """
    policy = binding.payload["effective_policy"]
    read_only = not mcp and policy["effect_floor"] == "read_only"
    return "\n".join(
        (
            "Approve this external tool call?"
            if mcp
            else "Approve this read?"
            if read_only
            else "Approve this tool call?",
            "Tool: " + _quoted(binding.payload["remote_tool_id" if mcp else "capability_name"]),
            "Destination: " + _quoted(endpoint),
            "Effect: "
            + (
                "unclassified external effects"
                if mcp
                else "read-only"
                if read_only
                else "may change data or cause other effects"
            ),
            "Data egress: " + _quoted(policy["data_egress_floor"]),
            *(
                ("Credential: this destination receives your connection's bearer credential.",)
                if binding.payload["authentication_class"] in {"static_bearer", "oauth_bearer"}
                else ()
            ),
            "Result goes to model "
            + _quoted(model["model"]["model_id"])
            + " via "
            + _quoted(model["provider"]["provider_plugin_id"])
            + ".",
            "Arguments: " + _quoted(arguments),
        )
    )


def _quoted(value):
    return (
        json.dumps(
            json.loads(canonical_json_bytes(value)),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


class FunctionToolOperationApprovalUnavailable(RuntimeError):
    """A fixed, content-free failure without any dispatch or settlement claim."""


class FunctionToolOperationApprovalOutcomeUnknown(RuntimeError):
    """Approval persistence was not acknowledged; inspect its durable identity."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolOperationReview:
    """Private host presentation; never an event, provider input or worker value."""

    approval: ToolOperationApproval
    rendering: str = field(repr=False)
    remember_scopes: tuple[str, ...] = ()


@dataclass(slots=True, repr=False)
class _Pending:
    review: FunctionToolOperationReview
    proposal: object
    tool: object
    arguments: object
    result_limit_bytes: int
    deadline_monotonic: float


@dataclass(frozen=True, slots=True)
class _CliPresenterSession:
    presenter_session_id: str
    expires_at: str


def _rendering_digest(rendering):
    return "sha256:" + hashlib.sha256(rendering.encode("utf-8")).hexdigest()


def _timestamp(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")
