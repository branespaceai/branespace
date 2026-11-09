"""Complete host-authored tool review; transport presenters may not summarize it."""

import json

from branespace.app.services.agents.tools.authority.remembered_consent import (
    remembered_consent_scopes,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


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
            **({} if phase is None else {
                "_storage_session": phase.session, "_transaction_scope": phase.scope,
            }),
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
