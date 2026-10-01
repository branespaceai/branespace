# Channel receive failure recovery

Date: 2026-09-27
Status: R&D implementation evidence; non-authoritative.
Authority: [ADR-167](../../adr/decisions/substrate/ADR-167-kernel-owned-operational-failures-and-capability-mediated-recovery.md)
and [ADR-170](../../adr/decisions/channels/ADR-170-remote-channel-conversation-and-approval-authority.md).

## Behavior and ownership

Receive availability is reported by the shared channel contract owner. The
operational kernel and status presentation contain no native-provider recovery
rules. This applies to every provider implementing the receive contract.

Before listening, the owner captures the existing issue revision for the exact
route configuration, conversation, Profile/authority, provider release, registered
contract and receive grant. Pause/re-enable and process-generation changes do not
change the continuing availability key; both remain admission-time fences.
Failures retain their invocation and route event references. Operational records
contain only opaque references and a scope digest, never message text or native
account addresses.

A fresh validated message must be durably admitted by the original turn,
control or approval owner. Its receipt and conditional resolution share the same
transaction. Queueing, thread liveness, pairing enabled and status refresh are
insufficient. Reception proves receive availability only, not task completion,
reply delivery or execution of an approved action. An unexpected listener exit
while custody remains active is still an availability failure.

The captured revision is immutable. A newer failure cannot be cleared by a late
receipt. Grant replacement, changed conversation/configuration or a different
release supplies no proof for the old scope. Rollback preserves both the failure
and the opportunity for a later valid admission to resolve it. Failed publication
rolls back the source receipt and resolution together and marks reporting
incomplete; it does not admit task execution from a partial receipt.

The generic invocation boundary accepts a private host-owned normalized-result
reporter, so the channel owner does not duplicate the generic fallback report.
Reporter errors cannot replace the original provider outcome. Plugins acquire
no status-writing API or recovery authority.

## Historical evidence limitation

Older generic receive observations were keyed by individual invocation and did
not record route, release or grant scope. Re-enable events and adjacent timestamps
cannot reconstruct that missing correlation. Those records remain active unless
accepted original evidence can establish the relationship. New reception never
silently clears a legacy record by plugin identity, nor does it settle an unknown
send or other uncertain effect. No dismissal or retirement action was added.

## Focused verification

The disposable runtime rehearsal exercises a real installed fixture provider,
its scoped receive context, canonical pairing, incoming-message queue, original
control admission and shared failure projection. It first fails reception,
re-enables the same pairing, then receives successfully. The issue resolves only
at durable admission while the provider is still listening. No Apple Messages,
remote model, live user home or external message delivery is used.

Passing focused checks:

- The combined runtime, original submission, phone tool/computer approval,
  generic reporter and ADR run covered 41 tests. Seven tool tests initially
  could not bind their disposable loopback server under the sandbox; all seven
  passed when rerun with loopback access. The other 34 passed in the initial run.
- `tests.integration.substrate.operational_failures.test_channel_receive`: 15
  tests, including ordinary/control/approval receipts, history replay, privacy,
  rollback, publication failure, revision races, scope changes and unknown/legacy
  preservation.
- `unittest discover -s tests/unit/app/channels -q`: 43 tests.
- The real provider recovery rehearsal and throwing-reporter regression: 2 tests.
- `tests.architecture.repository.test_accepted_operational_failure_adr`: 3 tests.
- Ruff checks, affected source/package limits and scoped whitespace checks.
- Public docs TypeScript validation with the build-info output in a disposable
  temporary path.

The main groups cover 99 distinct tests (41 affected-path checks, 15 new recovery
regressions and 43 channel unit tests). Targeted reruns are not additional tests.

Commands from the Core repository root:

```sh
.venv/bin/python -B -m unittest tests.integration.governance.channels.test_runtime tests.integration.governance.channels.test_submission tests.integration.governance.channels.test_tool_decision tests.integration.governance.channels.test_computer_decision tests.integration.substrate.status.test_operational_fallback tests.architecture.repository.test_accepted_operational_failure_adr -q
.venv/bin/python -B -m unittest tests.integration.governance.channels.test_tool_decision -v
.venv/bin/python -B -m unittest tests.integration.substrate.operational_failures.test_channel_receive -q
.venv/bin/python -B -m unittest discover -s tests/unit/app/channels -q
.venv/bin/python -B -m unittest tests.architecture.repository.test_accepted_operational_failure_adr -q
```

Public documentation typecheck, from the public monorepo root:

```sh
node node_modules/typescript/bin/tsc -p apps/docs/tsconfig.app.json --tsBuildInfoFile /private/tmp/branespace-docs-operational.tsbuildinfo --pretty false
```

The broader documentation metadata check exposed unrelated pre-existing limits:
ADR-157 exceeds its 300-line check, and Pillow differs from frozen release
requirements. Those files and release pins were left unchanged.

No release qualification, plugin rebuild, deployment or live recovery ran.
Core must restart to load the implementation. Existing legacy warnings are not
claimed repaired by that restart.
