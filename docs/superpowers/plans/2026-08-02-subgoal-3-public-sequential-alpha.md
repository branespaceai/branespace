# Sub-goal 3: Public Sequential Trusted-Host Alpha

**Status:** Complete
**Date:** 2026-08-02
**Completed:** 2026-08-06
**Evidence:** `docs/superpowers/specs/2026-08-03-subgoal-3-public-sequential-alpha-acceptance-audit.md`
**Authority:** ADR-123 and its exact normative companion; ADR-122 for computer execution

## Outcome

Expose the accepted `agent.run.sequential.trusted_host.v1` profile through
production CLI and authenticated local HTTP surfaces, graduate the external
Agentic Engine candidate, and migrate the existing macOS current-user computer
provider to the exact resulting Core. The public surfaces must compose the same
transport-neutral application service and preserve the private coordinator's
critical-authority, no-containment, non-resumption, and plugin-boundary rules.

## Included

1. A profile-specific production composition service that resolves and seals
   one exact agent, one exact leaf model, optional correlated Memory roles, and
   one exact mounted computer resource without fallback or provider imports.
2. The accepted CLI commands:
   `agent-runs sequential-invoke`, `agent-runs sequential-approve`, and
   sequential-profile dispatch from `agent-runs inspect <job_id>`.
3. Foreground CLI initial and per-operation controlling-terminal consent, plus
   live-process `SIGINT` cancellation only. There is no standalone CLI cancel.
4. The accepted authenticated HTTP routes for composition options, challenge
   preparation, proof-bound initial approval, start, pending-operation query
   and decision, cancellation, and inspection.
5. A separate one-use Web Shell presenter handoff and generation-bound,
   memory-only presenter session. Command bearer authority never becomes
   approval authority.
6. Start and cancellation idempotency in separate namespaces, with
   metadata-only duplicate responses and no redispatch.
7. Migration, exact Core repin, verification, and merge of
   `ai.branespace.provider.computer.local_macos`.
8. Exact release evidence and final Core repin for
   `ai.branespace.core.agentic_engine` `0.3.0`.
9. A production-to-production Memory-disabled proof using the external Agentic
   Engine, a real leaf model provider/model, and the real macOS computer
   provider on the qualified host.

## Explicitly Deferred

- A production Memory provider and its product acceptance proof.
- Linux and Windows production computer providers.
- Browser-shell repository integration; this repository supplies and proves
  the host-owned HTTP/presenter contract that the separate shell consumes.
- Generic provider routing, generic agent runtimes, worker pools, schedulers,
  checkpoints, leases, or restart resumption.
- Credentialed OpenAI live inference unless separately opted in.

## Implementation Order

1. Build and test the transport-neutral profile composition/preparation
   service, first proving Memory-disabled and then preserving the accepted
   bound-Memory selector grammar.
2. Publish the CLI foreground workflow and sequential inspection dispatch.
3. Migrate the macOS provider against the exact Core facade and run its native
   and Core-mounted verification.
4. Add the in-memory Web presenter bootstrap/session/proof boundary and extend
   the trusted server launch fragment without changing ADR-042 command-handoff
   semantics.
5. Publish the HTTP routes over the same application service, including live
   owner custody, operation approvals, cancellation, and idempotency.
6. Run the real model + Agentic Engine + macOS computer proof, pin exact clean
   commits, and complete cross-repository verification and audits.

## Acceptance Gates

- Existing ADR-115/116/121/122 behavior and tests remain compatible.
- All request/response objects are closed, bounded, and revalidated at surface
  boundaries; every sensitive response is `Cache-Control: no-store`.
- Raw `approved`, `confirmed`, equivalent Boolean fields, bearer-only approval,
  presenter replay, and stale generation all fail before an effect. Presenter
  bootstrap and both approval-decision POSTs reject missing or mismatched
  Origin. Only the authenticated, read-only operation-approval GET admits an
  absent Origin for same-origin proxy browser requests; if supplied, Origin
  must still exactly match the trusted Shell Origin.
- The presenter handoff, session key, proof, challenge token, goal, model text,
  command request/output, provider exception, and worker handles do not become
  Core-managed durable content or logs.
- Different-key start races launch at most one worker. Same-key duplicates
  never replay output or call any role/provider.
- Per-operation approval creates no Move, allowance reservation, intent, lock,
  or provider effect before its exact approval is atomically consumed at T1.
- Cancellation and callback admission share the delegation-revision fence;
  uncertain effects retain quarantine and are never retried.
- Fresh-process inspection is bounded and metadata-only. It never mounts,
  invokes, approves, resumes, reconciles, or synthesizes a stale Run.
- Core does not import either external plugin, and the Agentic Engine does not
  import Core or the computer provider.
- The macOS provider advertises `trusted_host` and `containment=none`, remains a
  critical `computer.execute` provider, and passes its qualified native suite.
- Focused CLI/HTTP parity, authorization, proof, idempotency, cancellation,
  restart, race, non-persistence, architecture, and cross-repository suites
  pass before any release claim.

## Release Claim Rule

Passing private fixtures or exact-source tests alone is not public eligibility.
Sub-goal 3 is complete only when the public Core path, external engine, real
leaf model, and real macOS provider operate together on exact clean pins and
all scoped acceptance gates pass. Any unrun external or platform gate is
reported explicitly rather than inferred.
