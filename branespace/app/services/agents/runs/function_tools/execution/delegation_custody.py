"""Publish finite allowances only from the consumed private initial launch claim."""

from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation.launch_custody import (
    FunctionToolInitialLaunchCustody,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID,
    ToolDelegationAllowance,
)
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    ToolDelegationPublication,
)
from branespace.kernel.domain.tools.agent.authority.delegation_requests import (
    delegated_request_arguments,
    delegated_request_rendering_digest,
)


def publish_function_tool_delegations(custody, *, prepared, claim, storage):
    if (
        type(custody) is not FunctionToolInitialLaunchCustody
        or not custody._claimed
        or custody._closed
        or custody._prepared is not prepared
        or claim.binding != prepared.binding
    ):
        raise RuntimeError("tool_delegation_initial_custody_unavailable")
    plan = prepared.prepare_result.plan.payload
    entries = plan.get("function_tool_delegations", ())
    if not entries:
        return {}
    challenge = custody._token.challenge
    if challenge.payload["run_id"] != claim.run.id or challenge.payload["job_id"] != claim.job.id:
        raise RuntimeError("tool_delegation_initial_custody_unavailable")
    bindings = prepared.profile.record.document.function_tool_bindings
    by_id = {binding.payload["binding_id"]: binding for binding in bindings.bindings}
    store, published = storage.tool_approvals.delegations, {}
    with storage.transaction() as scope:
        storage.require_participants(scope)
        storage.history.require_current(claim._history, scope=scope)
        for entry in entries:
            binding = by_id[entry["binding_id"]]
            allowance = ToolDelegationAllowance(
                {
                    "schema_id": TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID,
                    "schema_version": 1,
                    "execution_profile": plan["execution_profile"],
                    "saved_profile_tool_binding_set_digest": bindings.digest,
                    "saved_profile_tool_binding_digest": binding.digest,
                    "destination_digest": binding.digest,
                    "effect_class": binding.payload["effective_policy"]["effect_floor"],
                    "data_egress_class": binding.payload["effective_policy"]["data_egress_floor"],
                    "request_commitments": [
                        binding.request_commitment(delegated_request_arguments(request))
                        for request in entry["requests"]
                    ],
                    "rendered_request_digests": [
                        delegated_request_rendering_digest(binding, entry["destination"], request)
                        for request in entry["requests"]
                    ],
                    "maximum_call_count": entry["maximum_call_count"],
                    "presenter_origin": plan["command_origin"],
                    "presenter_session_id": plan["presenter_session_id"] or plan["challenge_id"],
                    "presenter_decision_proof_digest": custody._initial_proof_digest,
                    "issued_at": plan["issued_at"],
                    "deadline": plan["function_tool_delegation_deadline"],
                    "nonce": str(uuid4()),
                }
            )
            allowance.require_binding(bindings, binding_id=entry["binding_id"])
            publication = ToolDelegationPublication(
                {
                    "schema_version": 1,
                    "allowance_id": allowance.payload["nonce"],
                    "initial_challenge_id": challenge.challenge_id,
                    "initial_plan_commitment": prepared.prepare_result.plan_commitment,
                    "job_id": claim.job.id,
                    "run_id": claim.run.id,
                    "agent_binding_digest": claim.binding.digest,
                    "allowance": allowance.payload,
                    "allowance_digest": allowance.digest,
                }
            )
            published[binding.digest] = store.publish(scope=scope, publication=publication)
        storage.history.require_current(claim._history, scope=scope)
    with storage.read_snapshot():
        storage.history.require_current(claim._history)
        for publication in published.values():
            if store.get(publication.payload["allowance_id"]) != publication:
                raise RuntimeError("tool_delegation_publication_unconfirmed")
    return published
