# Sub-goal 3 Public Sequential Alpha Acceptance Audit

Date: 2026-08-06

Status: Complete Sub-goal 3 acceptance evidence; non-authoritative

Purpose: Record the exact clean repository coordinates, verification results,
and qualified-host live proof that close Sub-goal 3. This audit does not accept,
amend, or supersede architecture. ADR-123 and its exact normative companion,
together with ADR-122, remain authoritative on conflict.

Implementation plan:
`docs/superpowers/plans/2026-08-02-subgoal-3-public-sequential-alpha.md`.

## Determination

Sub-goal 3 is complete at the exact pins below. The public Core CLI and
authenticated local HTTP surfaces compose the external Agentic Engine, the
real Ollama model provider and model, and the real macOS current-user computer
provider through kernel-mediated capability contracts. The qualified-host live
proof completed independent computer -> model -> computer runs through both
surfaces, including controlling-terminal consent, durable lifecycle evidence,
fresh-process inspection, HTTP idempotent replay, SQLite integrity, and durable
content-absence checks.

This is a Sub-goal 3 claim only. It is not a claim that every production-grade
backend or Web Shell requirement is complete.

## Exact Release Coordinates

All three repositories were clean before and after the live proof.

| Repository | Exact commit | Relevant release evidence |
| --- | --- | --- |
| Core `branespace` | `b5ffd6b6108f4cc682cee9ca93335633c3fa1d5d` | Public sequential CLI/HTTP surfaces; Ollama provider `0.1.7` |
| External Agentic Engine | `822d06bed349c243a9a49bc7dcc99459b8fbc269` | `ai.branespace.core.agentic_engine` `0.3.0`; exact Core pin |
| macOS computer provider | `3126ee159bfcc04b722d6408a81f7b62c8244c28` | Exact Core pin and qualified native/integration evidence |

The later Core closeout commit records this audit, closes the plan, and
reconciles only the test-tier inventory metadata and its paired architecture
assertions to the 5,264 identities already present and executed at
`b5ffd6b6108f4cc682cee9ca93335633c3fa1d5d`. It changes no product, runtime, or
plugin source, so the external exact-Core pins, complete regression, and live
proof remain anchored to `b5ffd6b6108f4cc682cee9ca93335633c3fa1d5d`.

The Core timeout correction raised only the Ollama generation timeout from 30
to 180 seconds and rolled the provider from `0.1.6` to `0.1.7`. It retained one
attempt with no retry and left metadata, options-discovery, and embedding
timeouts unchanged. The live failure that motivated the correction was an
exact provider-side `TimeoutError` during the `/generate` response read, not a
kernel or Agentic Engine failure.

## Qualified Environment

| Item | Exact value |
| --- | --- |
| Host | macOS `26.5.2` build `25F84`, arm64 |
| Core Python | `3.14.5` |
| Ollama | `0.32.5` |
| Model | `qwen3.6:27b` |
| Model digest | `a50eda8ed977ab48a12431878896b27ffd5cef552c17af3317d9623b939a7f1e` |

## Live Acceptance Proof

The final external, content-safe verifier had SHA-256
`1ca4f2f6e21ea6c4fc516093512074061599260fc94b2493428cc827d7c05ff2`.
It passed at `2026-08-05T23:18:54Z` (`2026-08-06` local time) under the exact
Core virtual environment.

The proof used two separately initialized temporary homes and performed four
bounded Ollama generations: one calibration and one production inference for
each surface. The provider made one generation attempt per invocation. It also
performed four expressly authorized `/usr/bin/printf` effects: two per
production run.

| Evidence | CLI | HTTP |
| --- | --- | --- |
| Job / Run | `5be1c046-aa43-45cf-8fc9-cb0a4ee09db0` / `25723945-b505-407f-8596-3d353ab762d6` | `50e0c2ae-e026-436e-a94c-73932d9610ef` / `4df8d9e8-a575-4597-9040-1098b9c9e1c7` |
| Durable cardinality | 1 Job, 1 Run, 3 Moves | 1 Job, 1 Run, 3 Moves |
| Computer execution | 2 operations, 2 operation approvals | 2 operations, 0 operation approvals under exact Run delegation |
| Idempotency rows | 0 | 1 completed start record |
| Initial consent | In-process controlling TTY | Out-of-process public CLI controlling TTY |
| Inspection | Fresh-process, bounded, metadata-only | Authenticated HTTP plus fresh-process CLI |

The HTTP same-key replay returned the completed duplicate result without
redispatch and without any logical SQLite change. Each home passed
`PRAGMA integrity_check`, exact lifecycle/event/relation validation, and a
byte-level scan proving that the transient goal, model text, command
request/output, challenge/approval material, authority material, and their
base64 forms were absent from durable files. The two homes and all verifier-
owned processes were removed after the proof.

The durable evidence included exactly one outer `agent.run` capability trace
and one nested `model.infer` trace per Run. Both were metadata-only, successful,
and bound to their exact selected providers; neither persisted request or
response content.

## Verification Summary

At release/runtime Core `b5ffd6b6108f4cc682cee9ca93335633c3fa1d5d`, an exact
clean clone ran the complete 5,264-test regression in 9,495.073 seconds. In the
sandbox, 5,260 tests passed, three expected cases skipped, and the sole
loopback server setup errored because binding `127.0.0.1` was not permitted.
That exact loopback test then passed with the required local elevation in
1.738 seconds.

The timeout correction added one integration test without refreshing the
committed test-tier inventory, so `test-tiers.toml` at
`b5ffd6b6108f4cc682cee9ca93335633c3fa1d5d` declared 5,263 identities while
complete discovery attempted 5,264. The closeout-only reconciliation updated
the aggregate, integration, and extended counts/digests and paired architecture
assertions. At the closeout tree, `tools/test_tiers.py validate` validated all
5,264 identities across 512 explicit modules, and the affected repository
architecture policy test passed 1 of 1.

The following focused gates also passed at the release/runtime pin:

- 47 targeted provider/contract tests, with two expected sandbox skips;
- 94 provider tests, with two expected socket skips;
- 58 model-contract tests;
- 35 provider-options tests;
- 29 relevant architecture tests; and
- Ruff plus diff-integrity checks.

External exact-pin verification also passed:

- Agentic Engine: 107 tests in 287.573 seconds, including the exact
  computer -> model -> computer path;
- macOS provider source/boundary suite: 92 tests run, with 85 passed and seven
  historical Debian-only cases skipped;
- macOS qualified native suite: 24 of 24 passed; and
- macOS exact-Core integration suite: 2 of 2 passed.

The final verifier revision additionally passed compile, Ruff, direct-PTY
custody/settling probes, the elevated resource-selection probe, and independent
reviews of process custody, bounded diagnostics, canonical presenter rendering,
SQLite replay hashing, and capability-trace assertions.

## Verifier Adjudications

Several failed proof attempts identified verifier mismatches rather than
product defects. They were corrected without weakening the gate:

- plugin-settings setup now supplies the actor that the verifier requires;
- lifecycle validation accounts for both the outer agent trace and nested
  model trace;
- standalone approval byte comparison models the canonical packet's nested
  object order while retaining exact byte equality and content scans; and
- replay snapshots model SQLite `REAL` values exactly and distinctly from
  INTEGER, TEXT, BLOB, and NULL.

Each correction was independently audited against the current Core source.
No Core or external-plugin product change was warranted for those four items.

## Claim Boundary and Deferred Work

This acceptance does not include:

- a production Memory provider or a live Memory-bound four-role proof;
- browser-repository integration or live browser user activation of the Web
  presenter. The backend presenter bootstrap/session contract is proven, while
  the live HTTP run deliberately used the accepted out-of-process CLI initial
  approval path;
- Linux or Windows production computer providers;
- generic provider routing, generic agent runtimes, worker pools, schedulers,
  checkpoints, leases, or restart resumption;
- credentialed OpenAI live inference;
- distributed nodes, device mesh, marketplace, or cloud register; or
- a broader production-readiness, security-certification, or release-support
  claim beyond the exact Sub-goal 3 scope.

Those items remain candidates for later approved sub-goals. They do not block
the public sequential trusted-host alpha proven here.
