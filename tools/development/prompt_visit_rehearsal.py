"""One disposable hosted prompt with a stand-in provider and permanent visit counts.

Run: python -m tools.development.prompt_visit_rehearsal
Fixture setup/grants are excluded. No live home or real model endpoint is used.
Separate snapshots report the acknowledged model claim and provider entry.
"""

import argparse
import base64
import hmac
import json
from contextlib import ExitStack, contextmanager
from threading import Lock
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.execution import model
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.data_layer.common.transactions.connections import (
    ConnectionOwner,
    StorageVisitCounter,
)
from tests.integration.agents.function_tool_preparation.submissions.test_submission import (
    run_fixture,
)


def approve_tool(fixture, current, *, before_decision=None):
    """Approve only this generated fixture's local metadata tool proposal."""
    from branespace.app.services.agents.tools.authority.operation_approval import (
        FunctionToolOperationReview,
    )
    from branespace.app.services.governance.local_access.web_shell_presenter import (
        WebShellPresenterSession,
    )
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
    from branespace.kernel.domain.substrate.json_values import to_json_compatible
    from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval

    job = current["job_id"]
    metadata = fixture.endpoint.tool_session(**fixture.surface, job_id=job)["session"]
    parent = base64.urlsafe_b64decode(fixture.f.session.presenter_session_key + "=")
    key = hmac.digest(
        parent,
        b"agent.run.web_shell_tool_operation_session_key.v1\0"
        + canonical_json_bytes(metadata)
        + b"\x01",
        "sha256",
    )
    session = WebShellPresenterSession(
        presenter_session_key=base64.urlsafe_b64encode(key).rstrip(b"=").decode(),
        **{
            name: metadata[name]
            for name in (
                "presenter_session_id",
                "shell_origin",
                "actor_id",
                "authority_scope",
                "issued_at",
                "expires_at",
            )
        },
    )
    surface = dict(
        **fixture.surface, job_id=job, tool_presenter_session_id=session.presenter_session_id
    )
    pending = fixture.endpoint.tool_approval(**surface, after_revision=0, wait_ms=30_000)
    if pending["state"] != "pending":
        return False
    if before_decision is not None:
        before_decision()
    review = FunctionToolOperationReview(
        ToolOperationApproval(pending["approval"]), pending["rendering"]
    )
    signer = run_fixture.approval_fixture.RemoteToolOperationReviewTests()
    signer.session = session
    result = fixture.endpoint.decide_tool(
        **surface,
        run_id=review.approval.payload["run_id"],
        worker_generation=review.approval.payload["worker_generation"],
        approval_id=pending["approval_id"],
        approval_revision=pending["approval_revision"],
        decision="approve",
        presenter_proof=to_json_compatible(signer.proof(review).payload),
        idempotency_key=str(uuid4()),
        wait_ms=30_000,
    )
    if result["state"] != "approved":
        raise RuntimeError("The disposable tool request was not approved.")
    return True


def run(*, memory=False, without_tools=False, mcp=False, routed=False, samples=1):
    from tests.integration.agents.function_tool_preparation.submissions.test_web_controls import (
        FunctionToolWebHttpWorkerTests,
    )

    fixture = FunctionToolWebHttpWorkerTests()
    counter = StorageVisitCounter()
    first, claimed, lock = [], [], Lock()
    started, claim_elapsed = 0.0, []
    lease, invoke = ConnectionOwner.lease, model._invoke_provider_handler_membrane
    acknowledge = FunctionToolModelMoves._acknowledge_start
    responses = []
    original_model = run_fixture.FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

    def model_response(host, **values):
        fixture.h.set_response(responses.pop(0))
        return original_model(host, **values)

    @contextmanager
    def captured(owner, *args, **kwargs):
        # Attach the same observer to direct and background-thread acquisitions.
        # The production counter owns counting; this fixture changes no result.
        with counter.capture(), lease(owner, *args, **kwargs) as value:
            yield value

    def provider_entry(*args, **kwargs):
        with lock:
            if not first:
                first.append(counter.snapshot())
        return invoke(*args, **kwargs)

    def model_claim(owner, *args, **kwargs):
        result = acknowledge(owner, *args, **kwargs)
        with lock:
            if not claimed:
                claimed.append(counter.snapshot())
                claim_elapsed.append((perf_counter() - started) * 1000)
        return result

    try:
        if memory or routed:
            from tests.integration.agents.function_tool_preparation.profiles.test_preparation import (
                FunctionToolProfilePreparationTests,
            )

            harness = FunctionToolProfilePreparationTests.harness

            def configured(owner, **values):
                result = harness(owner, **(values | {"native": memory}))
                if routed:
                    from tools.development.prompt_visit_routing import install_router

                    install_router(result)
                return result

            with patch.object(FunctionToolProfilePreparationTests, "harness", configured):
                fixture.setUp(
                    with_memory=memory,
                    tool_names=() if without_tools else ("first", "second", "third"),
                )
        else:
            fixture.setUp(tool_names=() if without_tools else ("first", "second"))
        submit = fixture.submit
        if routed:
            from tools.development.prompt_visit_routing import routing_submitter

            submit = routing_submitter(fixture)
        fixture.h.set_response(run_fixture.worker_fixture.FINAL)
        results = []
        with (
            ExitStack() as stack,
            patch.object(ConnectionOwner, "lease", captured),
            patch.object(model, "_invoke_provider_handler_membrane", provider_entry),
            patch.object(FunctionToolModelMoves, "_acknowledge_start", model_claim),
        ):
            if mcp:
                binding = next(
                    item
                    for item in fixture.f.roles.profile.record.document.function_tool_bindings.bindings
                    if item.payload["source_class"] == "remote_mcp"
                )
                alias = binding.definition.payload["tool_alias"]
                stack.enter_context(
                    patch.object(
                        run_fixture.FunctionToolWorkerHostSession,
                        "invoke_bound_tool_model_inference",
                        model_response,
                    )
                )
                seen = stack.enter_context(
                    run_fixture.fault_server(
                        fixture.f.f.f.http,
                        lambda body, _: run_fixture.reply(
                            body,
                            {"content": [{"type": "text", "text": "disposable metadata result"}]},
                        ),
                    )
                )
            for ordinal in range(samples):
                counter = StorageVisitCounter()
                first.clear()
                claimed.clear()
                claim_elapsed.clear()
                approved = False
                if mcp:
                    responses[:] = [
                        {
                            "schema_version": 1,
                            "response_kind": "tool_proposal",
                            "proposal": {
                                "tool_alias": alias,
                                "arguments_json": '{"message":"metadata test"}',
                            },
                        },
                        run_fixture.worker_fixture.FINAL,
                    ]
                    before_calls = len(seen)
                started = perf_counter()
                submitted = submit(text_blocks=("Reply READY.",), idempotency_key=str(uuid4()))
                current = fixture.initial(submitted.turn)
                for _ in range(30):
                    if current["state"] not in ("preparing", "running"):
                        break
                    if mcp and current.get("tool_presenter_ready") and not approved:
                        approved = approve_tool(fixture, current)
                    current = fixture.initial(submitted.turn, current["revision"])
                if not first or not claimed or current["state"] != "finished":
                    raise RuntimeError("Disposable prompt did not reach a settled model call.")
                if mcp and (not approved or len(seen) != before_calls + 1 or responses):
                    raise RuntimeError("Disposable MCP call did not settle exactly once.")
                results.append(
                    dict(
                        sample=ordinal,
                        memory=memory,
                        without_tools=without_tools,
                        mcp=mcp,
                        routed=routed,
                        claim_ms=round(claim_elapsed[0], 3),
                        through_model_claim=claimed[0],
                        through_first_model=first[0],
                        complete_turn=counter.snapshot(),
                    )
                )
        return results[0] if samples == 1 else {"warmup": results[0], "samples": results[1:]}
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--memory", action="store_true", help="Use Web, bound Memory and three MCP tools."
    )
    parser.add_argument("--without-tools", action="store_true", help="Prepare no MCP bindings.")
    parser.add_argument("--mcp", action="store_true", help="Execute one disposable MCP tool call.")
    parser.add_argument(
        "--routed",
        action="store_true",
        help="Use the real router and classifier before Agent acceptance.",
    )
    parser.add_argument(
        "--matrix", action="store_true", help="Run one warm-up and three consecutive samples."
    )
    args = parser.parse_args()
    if args.mcp and args.without_tools:
        parser.error("--mcp requires tool bindings")
    print(
        json.dumps(
            run(
                memory=args.memory,
                without_tools=args.without_tools,
                mcp=args.mcp,
                routed=args.routed,
                samples=4 if args.matrix else 1,
            ),
            indent=2,
            sort_keys=True,
        )
    )
