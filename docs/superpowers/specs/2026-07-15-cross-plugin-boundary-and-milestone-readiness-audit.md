# Cross-Plugin Boundary And Milestone Readiness Audit

Date: 2026-07-15

Status: Non-authoritative audit report

## Scope

This audit answers two related questions:

1. Do the parked agentic-engine, memory, and local computer-resource designs
   justify a new shared Core abstraction or an ADR change?
2. Is the currently implemented Core + agentic-engine + OpenAI/Ollama stack
   ready for one exact activated-plugin milestone test through CLI and HTTP?

The audit is read-only architecture and release evidence. It creates no
contract, identity, authority, implementation approval, or production claim.

## Exact Baselines

| Repository | Commit | State | Production surface |
| --- | --- | --- | --- |
| Core | `70afaa51b1c61060aae5be770c3adf88325ee661` | clean | Core substrate, OpenAI and Ollama provider plugins, CLI, typed HTTP agent-run route |
| Agentic engine | `62fb0a8a1356e9c0bf649a0a2ffc7844d3c521e6` | tracked files clean; untracked `.idea/` | active composite `model.infer` and bounded `agent.run` providers |
| Memory | `724ffd2d458db0437aeb7248e560ab2d51f7d4e2` | clean | design only; no manifest, handler, public capability, or production activation |
| Local computer resource | `100ca0b1dc0a910e1248cd9a294c36f3c5d835f2` | clean | fixture/conformance evidence only; no manifest, handler, public capability, or production activation |

The agentic-engine acceptance pin still names Core
`ec13156926164922ad0b42b2cdce408e085ce6c8`. Its verifier therefore rejects the
current Core checkout before running tests. Running the 65 tests directly
against current Core produced 64 passes and one failure: the exact stale-pin
assertion.

## Executive Decision

No new reusable Core abstraction and no new ADR are justified by the three
plugin records at these baselines.

The existing architecture remains coherent:

- ADR-004 requires kernel-mediated, typed inter-plugin composition without a
  generic invoker.
- ADR-097 permits multiple available providers while requiring an exact
  operation plan.
- ADR-116 owns authority, binding, durable lifecycle, provenance, and
  revocation while leaving dynamic agent strategy to the engine plugin.
- Memory and computer resources remain independently bound future roles, not
  fields to add to the current proof profile.
- Concrete object, brane, relation, event, transaction, idempotency, scoped
  grant, and runtime-generation primitives are already reusable internally.
  Reusing those primitives does not justify exposing a generic plugin fact
  writer, database handle, service locator, callback bus, or capability
  invoker.

The current release stack is close but is **not milestone-ready**. Provider
transport hardening, exact terminal translation, the agentic Core repin, and
production-to-production integration acceptance must close first.

## Findings

### F-01 - P1 - OpenAI redirects can forward the bearer credential

`plugins/provider.openai/openai_provider.py` uses the default
`urllib.request.urlopen` redirect behavior for a request carrying
`Authorization: Bearer ...`.

In the Python runtime used by this repository, a 301/302/303 response to this
POST creates a redirected request and copies the Authorization header. A local
proof redirected the request from `api.openai.com` to a different host and the
new request retained `Bearer secret`.

This violates the secret boundary even though the initial URL is fixed. The
OpenAI adapter must reject redirects before milestone acceptance. The fix
belongs in the provider plugin, not Core, and should mirror the tested
fail-closed redirect policy already used by the Ollama adapter.

Required verification:

- same-host and cross-host 301, 302, 303, 307, and 308 responses fail closed;
- the redirect response is closed;
- no second request is issued;
- no secret appears in result, trace, event, exception, or log data.

### F-02 - P1 - Both model adapters read unbounded provider bodies

The OpenAI and Ollama adapters call `response.read()` without a maximum. A
remote provider, compromised local daemon, faulty proxy, or malformed test
server can exhaust the shared Branespace process before JSON or contract
validation runs.

Each provider must define and enforce a finite response-byte limit by reading at
most `limit + 1`, rejecting overflow with a fixed sanitized error, and closing
normal and HTTP-error responses. This is provider transport policy; it does not
require changing `model.infer.v1` or adding a kernel-wide byte-limit contract.

Tests must cover exact-limit success, limit-plus-one rejection, lying or absent
`Content-Length`, chunked delivery, and repeated HTTP failures without response
or descriptor leakage.

### F-03 - P1 - The agentic acceptance baseline is stale

`agentic_engine/acceptance/adr116-core-baseline.json` pins `ec131569...` while
current clean Core is `70afaa51...`. The repository's own verifier exits 1.

The direct suite shows that the Core SQLite integrity change did not otherwise
break agentic behavior: 64 of 65 tests pass, with only the pin assertion
failing. This is still a hard release gate. Repin and rerun the canonical
verifier from a clean checkout; do not bypass or weaken exact-pin enforcement.

### F-04 - P1 - No acceptance test composes the real agentic plugin with a real first-party model adapter

Coverage is strong but split:

- Core tests exercise the real OpenAI and Ollama runtime adapters with fake
  transports and the source-only local model caller.
- Agentic-engine tests exercise the real external agentic runtime with a
  deterministic fixture model provider through CLI, HTTP, lifecycle,
  restart, provenance, and content-policy paths.

No test activates the actual external agentic plugin together with the actual
OpenAI or Ollama plugin and then invokes the composition. Provider and consumer
can therefore pass independently while their release identities, connection
resolution, authority grants, or response translation drift.

The audit did prove the pre-effect half against current code: one temporary
home discovered both source roots without error, activated all three plugins,
loaded all four providers, and derived distinct exact `agent.run` bindings for
OpenAI and Ollama. The provider-effect path remains unproved as a real
production-to-production composition.

### F-05 - P2 - Provider terminal states are under-validated

The OpenAI adapter maps every non-`completed` response containing output text
to a successful `provider_stopped` response. The provider API distinguishes
completed, failed, cancelled, queued/in-progress, and incomplete states; failed
or nonterminal responses must not become successful model results. Incomplete
responses also need an exact bounded mapping, including max-token termination
where supported.

<https://platform.openai.com/docs/api-reference/responses/object>

The Ollama adapter accepts any mapping with a non-empty `response` and always
synthesizes `stop_reason: complete`. The official non-streaming generate
response includes `done` and `done_reason`; the adapter must require a terminal
response and map its reason without claiming completion for a partial or
malformed object:

<https://docs.ollama.com/api/generate>

This is provider-local protocol translation under ADR-081. It does not require
changing the public text-only contract.

### F-06 - P2 - OpenAI connection settings are accepted but silently ignored

The OpenAI connection manifest accepts `organization_id` and `base_url`, while
the runtime reads only `api_key` and always calls the fixed public Responses
URL. The original implementation record deliberately deferred custom base-URL
behavior, but the active schema still presents both fields as valid operator
configuration.

Before a product milestone, the active contract must be truthful:

- remove deferred settings from the current connection schema; or
- implement each setting with explicit tests and provider-owned security
  semantics.

Do not casually implement custom `base_url`: endpoint ownership, redirect
behavior, credential destination, SSRF, and egress classification require an
explicit provider-identity decision. `organization_id` may be implemented or
removed independently.

### F-07 - P2 - Live evidence is incomplete for the intended milestone stack

The repository records a successful live Ollama smoke on 2026-07-05 through
the source-only model caller. It does not cover the current Core commit or the
external agentic provider. No equivalent recorded live OpenAI smoke was found.

Live evidence should remain opt-in and must not enter required unit tests, but
the milestone cannot claim real-time operation until one exact release record
covers the activated agentic + OpenAI + Ollama set, explicit bindings, both
trusted surfaces, and fresh-process inspection.

### F-08 - P3 - Agentic repository release hygiene is not fully clean

The agentic repository has untracked `.idea/` content. It is outside the staged
runtime artifact set and does not affect runtime identity, but a release pin
should come from a fully clean repository. Ignore the editor directory in a
deliberate commit or remove it outside the product commit; do not broaden the
runtime artifact set.

## Cross-Plugin Boundary Comparison

| Pressure | Existing reusable substrate | Missing concrete boundary | Shared abstraction decision |
| --- | --- | --- | --- |
| Current bounded agent run | Exact typed binding, scoped grants, revocable callback, Job/Run/Move lifecycle, events, relation, strict inspection | None for accepted v1 | Keep the dedicated ADR-116 service/context |
| Dynamic agent loop | Same patterns plus future budgets, multiple Moves, process termination/recovery | Future profile-specific operation contract | Do not reinterpret v1 or add move-count ladders |
| Memory creation | Command admission, selected handler pattern, objects, branes, relations, events, transactions | Plugin-owned proposal semantics, host generic validation/commit, lawful post-commit continuation | One consumer; remain parked |
| Memory projection/search | Ordinary exact provider invocation and scoped grants | Provider-specific contracts and runtime access to the same plugin's ADR-013 database | One private-database consumer; remain parked |
| Trusted/isolated computer execution | Binding, grants, idempotency, intent/terminal patterns, runtime artifact identity | Computer-specific authority, consent/delegation, cancellation, provider lifecycle, OS conformance | Dedicated typed service, not generic invocation |
| Execution artifact materialization | Object store, artifact/version branes, generic graph transaction | Exact source capture, one-use handoff, materialization authority and causal relation | Dedicated materialization service; no plugin fact writer |

### Why the second-consumer gate does not pass

The overlaps are patterns, not identical public powers:

- Agent run needs a host-mediated downstream model call during one handler.
- Memory needs plugin-authored semantic proposal data, host commit, and later
  plugin-owned coordination.
- Computer execution needs host-to-provider cancellation and OS/process
  lifecycle authority.
- Artifact materialization needs a host-owned exact-byte source and graph
  commit, not plugin-authored topology or post-commit plugin continuation.

Turning those into one context would expose a broad service locator whose
authority is the union of unrelated operations. Internal helpers may be reused
when implementation exists, but each public facet must remain typed and
operation-specific.

Private runtime database access also has only one concrete consumer: memory.
The computer design explicitly says v1 needs no provider-private database, and
agentic v1 retains no provider state. Security does not force premature
generalization because same-process Python is trusted and mediation would be
least-authority hygiene, not containment.

## Exact Milestone Gate

The milestone should use one fresh local home with **both** OpenAI and Ollama
active simultaneously. Explicit provider IDs make coexistence safe and prove
ADR-097 multiplicity; activation order or sole-candidate fallback must never
select a provider.

### Gate 1 - Provider hardening

1. Reject OpenAI redirects without a second request or secret forwarding.
2. Bound and close provider responses for OpenAI and Ollama.
3. Validate and translate exact provider terminal states.
4. Make the OpenAI connection schema truthful.
5. Run focused provider tests and the full Core suite.

### Gate 2 - Agentic release convergence

1. Repin the exact clean Core commit.
2. Resolve `.idea/` release hygiene without changing production artifacts.
3. Run `scripts/verify.py`; require every test in the pinned suite to pass.
4. Record exact Core and agentic commits and fully clean status.

### Gate 3 - Deterministic production-composition acceptance

Use actual production manifests and runtime modules from both repositories.
Fake only the external HTTP transports; do not replace either provider with a
fixture implementation.

The matrix must cover:

- discovery, install, enable, activation, runtime loading, and runtime artifact
  identities for agentic engine, OpenAI, and Ollama;
- both model providers active in one runtime generation;
- real connection onboarding/default resolution for each connection type;
- exact `model.infer` grants from the agentic plugin to each leaf provider and
  model;
- direct CLI and authenticated/idempotent HTTP `agent.run` with each leaf
  provider;
- the agentic plugin's composite `model.infer` provider against each real leaf
  adapter through its existing explicit downstream-binding app-service path;
- no self-route, hidden default, fallback to the other healthy provider, or
  request-supplied route override;
- provider denial, transport failure, invalid response, revocation, and
  retained-context failure;
- exact Job/Run/Move lifecycle, child model facts, relation, outer trace, and
  fresh-process inspection;
- no prompt, goal, model output, provider body, connection value, or secret in
  SQLite, events, traces, logs, or diagnostics; and
- HTTP duplicate suppression without transient-output replay.

Memory and computer-resource repositories must not be installed or represented
as active participants. Their absence is the truthful expected result.

### Gate 4 - Opt-in live smoke

After deterministic acceptance passes:

1. Use a fresh milestone home and the exact pinned source roots.
2. Activate agentic engine, OpenAI, and Ollama before starting the server so one
   sealed runtime generation contains all providers.
3. Onboard separate default connections for the two exact connection types.
4. Grant the agentic plugin exact authority for one selected OpenAI model and
   one installed Ollama model.
5. Invoke agent run through CLI with each provider.
6. Invoke the typed HTTP agent-run route with each provider using fresh
   idempotency keys, then repeat one key to prove no provider replay.
7. Restart and inspect every Job through a fresh process.
8. Scan durable facts for content/secret non-persistence and verify exact
   provider/model provenance.

OpenAI execution is cost-bearing and requires an explicit test credential.
Ollama execution requires a running local daemon and an already installed
model. Neither prerequisite should become an automatic test dependency.

### Gate 5 - Milestone record

Record exact commits, plugin manifest/runtime revisions, provider/model IDs,
commands, HTTP request classes, test counts, deliberate skips, live environment
facts, and sanitized outcomes. The record is release evidence, not an ADR.

## Plugin Disposition

### Agentic engine

The bounded model-only production profile passed the live gate recorded below.
Dynamic loops, computer-resource use, memory use, artifact production,
checkpoints, and continuation recovery remain separately gated; the live result
must not be generalized to those profiles.

### Memory

Remain parked. Its Phase 2 design accurately identifies two missing boundaries,
but neither passes the second-consumer gate. Do not allocate names, add a
generic fact-proposal SDK, expose a database handle, or create an ADR yet.

### Local computer resource

Remain parked at explicit `NO_GO`. The Darwin host cannot substitute for exact
bare Debian GNU/Linux 13.6 amd64 evidence. Do not activate a runner, infer a
trusted-host pass from fixture tests, or compose it into agent runs.

## Initial Audit Verification

- Core status: clean at `70afaa51...`.
- Core provider tests: 32 passed, with one loopback-socket test skipped by the
  current sandbox.
- Core agent-run tests: 156 passed.
- Agentic tests against current Core: 64 passed; one exact baseline-pin test
  failed.
- Mixed source discovery: 0 errors and 0 conflicts.
- Temporary mixed activation: OpenAI, Ollama, and agentic engine all activated
  and runtime-loaded; three `model.infer` providers and one `agent.run`
  provider were present.
- Exact direct-agent bindings derived independently for OpenAI and Ollama.
- Memory and computer-resource repositories remained untouched and inactive.

## Initial Recommendation

This recommendation was executed and is superseded by the live milestone
result below.

Do not implement memory or computer-resource Core support next. First harden
the two production model adapters, repin agentic acceptance, and add the
production-to-production acceptance matrix. Then run the opt-in live milestone
with both model providers active and explicitly selected.

That sequence tests the architecture already accepted without expanding the
kernel to satisfy designs that are not yet production consumers.

## Live Model-Only Milestone Result

Date: 2026-07-15

Result: **PASS for the bounded model-only `agent.run` profile.** This is not a
claim that dynamic agent loops, memory integration, computer-resource
execution, durable artifacts, or restart-resilient continuation are ready.

### Exact baselines

- Core: `d54340fc74375eedc4519c0e302ebbc55dbfbd6e`.
- External agentic engine: `cb87a6bae87b5e277cb180cb29d16b1cb3633777`.
- External deterministic verification: 66 of 66 tests passed against that
  exact clean Core baseline.
- The resulting Core suite ran 2,338 tests: 2,337 passed and the existing
  loopback-socket transport test was deliberately skipped in the restricted
  sandbox. Repository-wide Ruff lint and format checks also passed.
- Live home: a fresh temporary home with a five-manifest source catalog.
  Memory and computer-resource sources were absent and inactive.

The four activated production plugins had these durable identities:

| Plugin | Version | Manifest digest | Runtime artifact revision |
| --- | --- | --- | --- |
| `ai.branespace.core.agentic_engine` | `0.1.2` | `sha256:ea625cfbd8eb622ff122413a2e57a60843b9128bc621ffdfae073cc928fe9642` | `sha256:fca47fff493267a50d4c50d46f50ffa7e37d0955f5871d25e1af140dd25dc55e` |
| `ai.branespace.core.local_model_caller` | `0.1.0` | `sha256:375bad32c9169d4b997f62844c9834070469414366673c41b5fd9d22a4494715` | none |
| `ai.branespace.provider.ollama` | `0.1.4` | `sha256:e6df3588c936c7f8a4dd0ac3d0c3bcba279893051aaaead05025c5797c135be0` | `sha256:3a7612353f2546a06fb83bf7aa7e2ee2a137f7cb90ed4e6745ee17eb32684a9b` |
| `ai.branespace.provider.openai` | `0.1.3` | `sha256:daefe4fbc7c1a3a0d4fd81e4c8a28ebcf0b6cd41661306ee76a82c03e87178c6` | `sha256:4433a5886b7e14579118a0f0075d2f017209e8248812056577327474594f6dd5` |

One sealed runtime generation exposed exactly one `agent.run` provider and
three `model.infer` providers: the agentic composite plus the OpenAI and Ollama
leaves. Discovery and runtime loading reported no invalid manifests,
conflicts, import failures, entrypoint failures, or provider-validation errors.

### Exact bindings and surfaces

The selected agent provider was
`ai.branespace.core.agentic_engine.agent_run`. The exact leaf bindings were:

- `ai.branespace.provider.ollama.local` with `gemma4:latest`;
- `ai.branespace.provider.openai.default` with `gpt-5.4-nano`.

Each provider had its own default connection and exact scoped authority from
the agentic plugin. The OpenAI API key was entered through the secret-onboarding
path and persisted only as the opaque Keychain reference
`os:conn_69addc01ad4d4a658d60f0dd510e1653.api_key`; no secret value entered a
connection setting, SQLite row, event, trace, log, diagnostic, or audit output.

The live commands exercised the production CLI shape
`branespace agent-runs invoke` with explicit agent provider, leaf model
provider, model, home, and source catalog. The production HTTP shape was an
authenticated `POST /api/v1/agent-runs` carrying the same explicit identities
and an `Idempotency-Key`. No generic plugin endpoint or request-supplied
provider override was used.

### Durable outcomes

Four live requests completed with canonical Job/Run/Move and child model
facts:

| Provider and surface | Job | Run | Move | Child invocation |
| --- | --- | --- | --- | --- |
| Ollama CLI | `acc994fb-40f6-4619-a29e-87a2560a34e2` | `e90ee902-234a-4dc7-9f01-98930090bb90` | `18c5fc26-a968-4633-97fd-5d9d6a1e449c` | `16f776be-5e99-443b-bac9-21ccb675fc56` |
| Ollama HTTP | `673e4f01-e24a-48e7-bc37-c3ae223b4a66` | `b51df49b-91fc-4bb2-87ce-a79f787a4c50` | `f57ce56e-a4d2-4dea-bb6a-5070811cab88` | `06930a54-0206-43f0-a090-c2ffd04e1916` |
| OpenAI CLI | `b3fba31f-de77-43e2-bf8c-50e7d993d94d` | `0b5e1452-9cc4-44f6-a0ad-34ba290f1f81` | `123c8ba3-0672-413d-9564-7ff04bbeb96e` | `a3c0ca19-3d23-4db3-96f5-ca9e5f19c276` |
| OpenAI HTTP | `7ddc7e25-9e0b-4257-a1f8-2e90b515e077` | `f090d127-e93d-4807-95ca-70bd2d611956` | `d2ccabb8-c28c-468c-bab3-dcb4d86f5173` | `eec250c6-53b6-4cb6-a999-38fc69e092cd` |

Repeating each HTTP idempotency key returned `duplicate_completed` without a
new Job or provider response. An ungranted OpenAI selection was denied before
lifecycle creation. A nonexistent Ollama model and the initial OpenAI TLS
trust failure each produced one canonical failed Job/Run/Move, one child fact,
one provenance relation, one outer trace, and one sanitized failure closure.
No attempt fell back to the other active provider.

Fresh-process inspection found the exact `local.cli` or `local.http` origin,
provider, model, caller, runtime artifact, five-role provenance relation, and
zero validation errors for all six created Jobs. The final durable counts were
four completed and two failed Jobs, Runs, and Moves, plus two completed HTTP
idempotency records.

### Environment and leakage checks

The first OpenAI request exposed a local Python 3.14 installation defect: its
default SSL context had no CA certificates. The same Keychain credential
received HTTP 200 from the OpenAI Models API when the operating-system CA file
was selected, isolating the failure from credentials, account access, model
selection, and network reachability. Python's expected certificate path was
then restored to its installed `certifi` bundle. A default SSL context loaded
118 CA certificates, the status-only OpenAI check returned HTTP 200 without an
environment override, and both OpenAI production invocations completed. TLS
verification was never disabled and no provider-specific trust fallback was
added.

All seven unique live input sentinels and the exact OpenAI key were absent from
every file under the milestone home. SQLite reported `integrity_check = ok`
and `journal_mode = delete`. Provider outputs remained transient and were not
recorded in this report.

### Milestone boundary

The bounded production composition is now proven through real CLI and typed
HTTP initiation with both a local and a cloud model provider active at once.
The next valid product phase is still separately gated dynamic agent execution
and its explicitly bound memory, computer-resource, artifact, checkpoint, and
recovery roles. This result supplies evidence for those future consumers; it
does not authorize their behavior in Core.

## Test-Only Dynamic Proof Admission Addendum

Date: 2026-07-16

Status: supporting Milestone 2 readiness evidence only. This addendum is not an
ADR, does not allocate a public identity, and grants no production authority.

### Exact reviewed baselines

- Core: `ce5a21ccd6ccfbb6d30686ee3d4d60af5a965b99`.
- External agentic engine: `24fc44e83c1fa4a08e4862993d7d15c95c0412a3`.
- Memory design repository: `724ffd2d458db0437aeb7248e560ab2d51f7d4e2`.
- Local computer-resource fixture repository:
  `100ca0b1dc0a910e1248cd9a294c36f3c5d835f2`.

The Memory and Computer repositories remain pinned to the historical
design-evidence Core baseline
`70afaa51b1c61060aae5be770c3adf88325ee661`. They were not repinned because the
new Core commit is a test-only proof and does not advance either repository's
production compatibility or conformance claim.

### Verification evidence

- The focused Core dynamic-proof and v1 regression command passed 151 of 151
  tests.
- The external Agentic verifier passed 82 of 82 tests against the exact clean
  Core baseline. Its production manifest and runtime remain byte-frozen at the
  bounded `agent.run.single_move.model_only.v1` surface.
- The Computer fixture repository's 37-test local suite completed with 30
  passes and seven exact-Debian-only skips. Both executable status probes
  returned exit 2 and `overall=NO_GO` on `unsupported_platform:darwin:arm64`.
- The Memory repository contains design records and its historical Core pin
  only; it has no manifest, runtime package, provider handler, or executable
  test surface.
- All four worktrees were clean before this addendum was written.

### Admission result

Result: **PASS for feasibility; NO-GO for production promotion or an
all-plugin execution smoke.**

The proof demonstrates that one explicitly test-composed agent handler can use
an operation-scoped, multi-use bound-model callback while Core creates and
proves a contiguous sequence of host-owned Moves. It also demonstrates zero,
one, two, seventeen, and one thousand callback uses without a Core-owned Move
limit. The agent fixture privately owns continuation and its optional
`max_moves=None` policy.

The proof changes no `branespace/**`, `plugins/**`, `shell/**`, package
configuration, migration, manifest, runtime entrypoint, public command, or HTTP
route. Its implementation remains under `tests/**`, is excluded from built
packages, and is unreachable through normal registration. Passing therefore
does not create a production dynamic profile, callback API, generic invoker,
service locator, or reusable plugin continuation mechanism.

The proof also does not close the parked plugin boundaries:

- Memory still requires one typed selected-handler to closed-proposal to
  independent host-commit boundary, a freshly authorized same-plugin
  post-commit continuation, and operation-scoped access by a selected provider
  to only its own ADR-013 private database.
- Computer execution still requires separate trusted-host and
  containment-guaranteed contracts, exact consent or finite delegation,
  operation-affine cancellation, exact target-host conformance, and a separate
  exact-byte artifact-materialization contract.
- Dynamic production promotion remains separately blocked on a killable,
  isolated agent-plugin process/runtime boundary consistent with ADR-016.

These are different powers. Combining them behind the model callback or a
generic host facade would create a union-of-authority service locator and fail
the second-consumer and least-authority gates.

### Honest installability state

| Requested family | Install and activate now | Execute now |
| --- | --- | --- |
| `model.infer` | Yes, through a concrete production provider such as Ollama or OpenAI | Yes, with an exact connection, binding, model, and grant |
| Agentic Engine | Yes | Yes, only through the admitted single-Move model-only production profile |
| Memory | No production manifest | No; explicit production `NO-GO` |
| Computer Resource | No production manifest | No; fixture-only and explicit `NO_GO` |

`model.infer` is a capability rather than an installable plugin identity. The
Core Models source manifest stewards its contract, the Local Model Caller is a
non-runtime caller/grant identity, and concrete providers supply executable
inference. Source discovery cannot turn the manifest-less Memory or Computer
repositories into installed plugins; silently ignoring those directories
would make an "all plugins installed" result false.

### Step 2 disposition

Do not add placeholder manifests, repin the parked repositories, promote test
helpers, allocate another ADR, or add a generic Core abstraction from this
evidence. The smallest lawful follow-ons remain independent:

1. keep Memory in a narrow design-only review of its two exact Gate-A
   boundaries;
2. obtain an exact disposable bare Debian GNU/Linux 13.6 amd64 host and run the
   already-defined Computer fixture evidence there; and
3. review ADR-016-compatible killable agent-plugin isolation before considering
   any production dynamic profile, ADR-117/118 package, CLI/HTTP surface, or
   runtime promotion.

## Memory Gate-A Current-Core Delta Review

Date: 2026-07-16

Status: supporting cross-plugin review only. This section allocates no public
identity, schema, runtime facet, ADR, implementation authority, or production
eligibility. The Memory repository and its historical `CORE_BASELINE` remain
unchanged.

### Exact delta and verification

The review compared Memory's evidence baseline
`70afaa51b1c61060aae5be770c3adf88325ee661` with current Core
`ce5a21ccd6ccfbb6d30686ee3d4d60af5a965b99`.

Only 12 production files changed across that range: TLS trust-store reporting,
OpenAI and Ollama transport hardening and release metadata, plus formatting of
existing agent-run code. The production modules governing plugin runtime
registration, capability invocation, operation-scoped provider context,
post-commit event publication, plugin activation/migrations and private-
database custody, and generic object/brane/relation/event transactions have an
empty exact diff.

The current focused regression set passed 69 of 69 tests covering generic
capability invocation, runtime connection scoping and revocation, post-commit
event ordering, and ADR-013 plugin-owned migration storage. The new dynamic
agent callback remains package-excluded under `tests/**`; it supplies no
production Memory surface.

### Boundary result

Result: **NO-GO remains unchanged for Memory Gate A.**

| Gate-A phase | Reusable current substrate | Still missing |
| --- | --- | --- |
| Select and invoke | Host-authored envelopes, exact provider/plugin/capability handler matching, sealed runtime snapshots, scoped grants, execution-time revalidation, immutable binding context, and return-time revocation | One typed Memory-operation selection/execution boundary in which the direct surface is only initiator and the selected Memory plugin owns semantics |
| Closed proposal | Frozen bounded JSON-compatible envelopes | The closed decline-or-fact-proposal membrane, local-reference closure, exact source/scope/text fidelity, bounds, and rejection of plugin-authored durable IDs, routes, grants, or authority |
| Independent commit | Content-addressed object writes, host-owned brane/relation IDs, event-backed transaction services, confirmed rollback, and explicit transaction outcome uncertainty | A host proposal validator/composer, generic graph readback and reconciliation, and exact operation provenance that never teaches Core Memory topology semantics |
| Fresh continuation | Exact downstream provider invocation and revocable operation-context patterns | Fresh re-entry of the same selected plugin/runtime/operation with host-authored commit evidence and only its sealed projection/search requirements |
| Provider-private storage | One host-custodied ADR-013 database path and migration ledger per canonical plugin | Operation-scoped runtime access by the selected provider to only its own already-activated database, with no caller/provider-supplied identity or path |

The required control flow is materially different from the Agentic proof:

```text
selected Memory proposal handler
-> handler returns and all phase-one authority is revoked
-> host freezes and revalidates the proposal
-> host validates generic invariants, commits, and strictly reads back
-> host creates fresh immutable commit evidence
-> same exact plugin/runtime receives a fresh post-commit continuation
-> continuation may request only pre-bound projection/search roles
-> exact provider acknowledgement is followed by host receipt readback
```

Agentic callback control instead stays inside one active handler while a narrow
host callback completes one model/Move operation and returns. Reusing that
shape for Memory would retain authority across canonical commit and violate the
phase boundary.

The in-memory event bus is not a substitute. It publishes after commit, but
subscribes only by event type and carries no exact selected plugin/runtime,
binding, permission, idempotency, durable delivery, receipt, or restart
semantics. An event-handler failure occurs after canonical commit with no
durable continuation state. The `app.lifecycle.ready` hook is similarly a
startup broadcast, not operation-specific re-entry.

### Failure and least-authority stop lines

- A crash before proposal return creates no canonical success.
- An object written before graph commit may remain orphaned, but it is not
  canonical Memory truth and cannot be projected or revealed.
- Unknown canonical commit or readback yields `outcome_unknown`; Phase 1 is not
  redispatched and projection does not begin until exact durable facts are
  reconstructed.
- A confirmed canonical commit followed by failed continuation remains
  materialized with indexing pending; it is not rolled back or called fully
  indexed.
- Provider commit with a lost or invalid acknowledgement creates no positive
  host receipt. Any retry needs fresh gates and the exact stable delivery key;
  a matching exact replay may acknowledge `already_committed`.
- Phase-two output must either be uniquely reproducible from immutable committed
  facts or use one stable logical delivery key with the payload digest as a
  conflict discriminator. Changed payload must not silently create a second
  effect.
- Confirmed suppression must win across restart, rebuild, rebind, retry, and
  late acknowledgement. Unknown cleanup remains pending.
- Origin, policy, permission, exact plugin/runtime/binding, trust, suppression,
  and object integrity are rechecked before Phase 1, canonical graph commit,
  Phase 2, provider effect, and provider-private database commit.
- Persisted literal content may exist only in the intended canonical object and
  selected provider database. Events, receipts, lifecycle rows, traces,
  diagnostics, errors, and logs remain metadata-only.
- Runtime private-database authority must be host-derived from the exact
  selected canonical plugin identity, confined to one already-migrated database
  and one operation, and revoked on return, failure, cancellation, drift, or
  trust loss. No app-home value, path, raw SQLite connection, cursor, migration
  handle, `ATTACH`, extension loading, ledger mutation, journal-mode change, or
  service locator may cross the boundary. Same-process mediation is least-
  authority hygiene, not containment.

### Admission disposition

Do not add a generic fact writer, continuation context, capability invoker,
event listener/outbox, runtime SQL handle, reusable Core abstraction, numbered
ADR, manifest, public identity, CLI/HTTP command, or production code from this
delta. Memory is still the only concrete consumer of both missing powers, and
the Agentic callback, computer execution, and artifact materialization have
different authority shapes.

A package-excluded proof becomes worth considering only after a separate review
selects one exact Memory-specific two-phase operation shape and one exact own-
plugin database-access shape. That proof must use a real external fixture and
prove fresh-process reconstruction without direct imports, ambient paths,
retained context, provider-authored routing, or a generic invoker. Until then,
implementing a proof would merely invent and validate its own provisional API.

## Memory Gate-A Exact Shape Selection

Date: 2026-07-16

Status: supporting cross-plugin design evidence only. This section selects the
smallest shapes precise enough for a package-excluded proof. It does not amend
ADR-013, allocate a public operation, facet, capability, schema, event,
relation, database API, or lifecycle state, and does not authorize a manifest,
runtime, CLI/HTTP surface, production implementation, or Gate-A release. Names
used below are descriptive proof labels only. The Memory repository and its
historical `CORE_BASELINE` remain unchanged.

### Selection result

Result: **GO for one exact package-excluded proof; production and an all-plugin
execution smoke remain NO-GO.**

The two selected shapes are:

1. one preselected Memory operation handler identity, invoked twice through
   wholly fresh closed calls separated by handler return, authority revocation,
   independent host commit, and strict durable readback; and
2. one proof-local, one-use transaction membrane available only to the already-
   selected projection provider for that provider's own existing, activated,
   migrated ADR-013 database, with host-fixed read mode for a content-free
   readiness call and write mode for the projection call.

The review deliberately does not request a general fact writer, continuation
SDK, runtime SQL service, new provider-context member, or other reusable Core
abstraction. Memory is still the only real consumer of the combined powers, so
the second-consumer gate remains open.

| Question | Selected proof shape | Rejected expansion |
| --- | --- | --- |
| Memory feature owner | The same exact test-owned plugin label, external artifact digest, operation binding, and handler selector receive two disjoint phase envelopes | Two independently routed semantic handlers, a Core-owned Memory service, or shell orchestration |
| Canonical commit | Phase 1 returns closed data and ends; the host alone validates, allocates identities, commits, and reads back | Commit callback, coroutine/generator, returned callable, writer, transaction, or retained context |
| Post-commit ownership | A fresh Phase-2 invocation reconstructs from durable facts and returns projection data only | Ambient event/lifecycle listener, outbox, provider callback, registry, or generic invoker |
| Projection route | Consumer and provider artifacts, contract intersection, logical store/generation, and caller attribution are host-sealed before content disclosure | Plugin-returned provider, capability, route, grant, database owner, path, or delivery identity |
| Provider storage | One selected provider, one host-derived existing database, and one host-fixed transaction per readiness/projection invocation | Raw path/connection/cursor, migration handle, provider-selected mode/database, long-lived session, or generic SQL service |

One handler with two host-selected discriminated inputs is smaller than two
runtime facets and preserves the existing "single create handler" decision.
The second call is nevertheless a new invocation: it cannot reuse the first
call's stack, closure, context, mutable result, or process-local Phase-1 state.
For this proof, each call starts a new subprocess from the same independently
supplied artifact after its digest and fixed handler selector are rechecked. No
activated manifest, ADR-016 mounted generation, or ADR-118 runtime-artifact
claim is made. Those production identities remain a later gate. A changed
fixture artifact or newly selected default provider cannot silently resume the
operation.

### Exact two-phase composition

Before literal content crosses a plugin boundary, the host admits the trusted
initiator and origin and seals the semantic fixture artifact/handler selector,
both phase shapes, scope and source anchors, projection consumer/provider
fixture binding, exact test contract intersection, permission, policy,
locality, and trust prerequisites. The proof harness also supplies and seals
the logical store/generation before Phase 1 from its test-owned provider
binding declaration; the later content-free readiness call must confirm
matching pre-existing private inventory. Neither handler may author or change
the labels during the operation. The surface remains only the initiator. The
selected Memory fixture is the real downstream projection consumer.

The selected control flow is:

```text
admit and seal the complete operation and downstream binding
-> fresh Phase 1 call with explicit-create input
-> decline or closed fact proposal returned
-> Phase 1 ends and every phase object loses authority
-> host freezes, revalidates, validates generic invariants, and writes object
-> host revalidates, atomically commits graph/event facts, and strictly reads back
-> fresh process reconstructs immutable commit evidence from durable truth
-> fresh Phase 2 call to the same sealed handler identity
-> closed projection body returned and Phase 2 ends
-> content-free exact provider readiness call with one-use own-database read
-> host revalidates and invokes only the presealed projection provider
-> provider commits through its one-use own-database write transaction
-> exact acknowledgement, metadata-only receipt commit, and receipt readback
```

The Phase-1 request contains only one host-owned operation correlation outside
plugin authority, the exact immutable literal envelope and byte count, one
accepted scope anchor, and bounded accepted source anchors. The handler
receives no provider identity, context, callback, registry, store, database,
path, policy object, grant, route, transaction, or durable writer.

Its exact result family is closed:

- decline with at most a fixed non-content reason code; or
- a bounded fact proposal containing the unchanged literal envelope, one or
  more proposal-local object/brane/relation/event intents, proposal-local
  references, and only the admitted scope/source anchors as external
  references.

The proposal may use fixture-local type tokens sealed before dispatch, but it
cannot contain host-owned durable identities, timestamps, actors, receipts,
authority observations, provider choices, routes, grants, lifecycle claims,
arbitrary existing references, callables, or extra fields. The proof fixes
finite depth, byte, count, and local-reference bounds in test code. The host
validates JSON compatibility, exact text/scope/source fidelity, closed local
references, type stewardship, target existence, generic graph integrity,
content identity, and transaction rules; it does not judge Memory topology or
construct the projection payload.

After return, the host freezes the proposal, rechecks every gate, performs the
content-addressed object put, rechecks immediately before canonical commit,
allocates all durable identities, and atomically writes the generic graph plus
metadata-only operation provenance. Success exists only after strict readback
reconstructs the complete event, object, branes, relations, local-to-durable
mapping, request/proposal digests, and exact selected artifact/binding facts.

The Phase-2 input is freshly built from that readback. It contains the
operation/request/proposal evidence, canonical item/object/materialization and
relation identities, exact scope/source anchors, integrity-checked canonical
content, and only the sealed contract-profile information needed to shape the
projection body. It contains no Phase-1 object, retained context, writer,
permission handle, provider route, database identity, path, registry, or host
service. The same evidence must produce byte-identical canonical projection
data in separate fresh processes.

The Phase-2 result contains only canonical references and the contract-shaped
projection body derived solely from commit evidence. The handler owns that
derivation; the host validates canonical-reference and content fidelity. The
result cannot choose or echo routing
authority, a provider/capability/plugin identity, contract selection,
store/generation, delivery key, payload digest, grant, path, or database. After
the call ends, the host proves exact fidelity, recomputes the payload digest,
enriches the fixed provider envelope, and dispatches only the binding sealed
before Phase 1, attributed to the selected Memory fixture.

### Exact own-plugin database membrane

Only the selected projection-provider handler receives the proof-local
database facet. The semantic Memory handler never receives it, and the current
production `ProviderInvocationContext` is not changed. The provider may call
one host-bound operation, descriptively `with_own_database(work)`, exactly once
and non-reentrantly during each admitted provider invocation. The host fixes
read mode for the content-free readiness invocation and write mode for the
projection invocation, and derives database custody exclusively from the
selected provider's canonical plugin identity; neither Memory output nor
provider code supplies a plugin ID, database ID, path, mode, connection, or
transaction.

Before the projection body is disclosed, the host invokes the exact same
selected provider artifact with a closed metadata-only readiness request for
the presealed logical store/generation. That call receives no Memory literal,
object bytes, projection body, query, or canonical preview. It may consume one
host-fixed read-only `with_own_database` transaction and use `fetch_one` to
check its provider-owned roster/inventory. The provider returns a bounded
content-free attestation only of its private inventory result for the requested
store/generation. It cannot see or attest the host-custodied path, file identity,
activation, or managed migration ledger. The host accepts the attestation only
when a matching read transaction is known and binds it to the separately host-
verified database identity and activation/migration evidence. This keeps
provider table and FTS semantics out of the host while giving the private
inventory a lawful database-access path. Missing or drifted database, ledger,
roster, inventory, or attestation denies before content disclosure.

Each provider invocation then opens that canonical database in its host-fixed
existing-only mode and repeats the generic identity and readiness checks.
Missing files are not created; runtime code never migrates. Pre/open/post file
identity, activation and migration-ledger match, SQLite structural integrity,
foreign-key configuration, busy policy, and exact rollback-journal `DELETE`
mode are checked before the inner facade is exposed. Provider-specific schema
and FTS conformance remain provider-owned and are not host-interpreted.

For readiness, the host opens an existing-only read connection, begins a
deferred `BEGIN` read transaction, and exposes only bounded single-statement
`fetch_one`. For projection, it opens existing-only read/write, owns one
`BEGIN IMMEDIATE` transaction, and exposes a same-thread, one-use facade with
exactly two proof needs:

- bounded single-statement `fetch_one` over SQLite-scalar parameters, returning
  either no row or one deeply copied immutable scalar row; and
- bounded single-statement `execute` over SQLite-scalar parameters, returning
  deeply copied immutable mutation metadata.

Inside the projection transaction, provider work must use `fetch_one` to
revalidate the same presealed store/generation inventory before any projection
mutation. Its returned inert outcome binds that matching inventory observation
to the delivery key, payload digest, and generation. The host carries that
binding into the sticky known-write outcome. This closes the readiness-to-write
gap without teaching the host provider schema.

Finite aggregate limits across the whole transaction cover statement count,
SQL and parameter bytes, rows, cells and result bytes, affected rows, SQLite
virtual-machine work, elapsed time, and database growth. They are fixture
constants, not public API.

The provider still owns its SQL, schema, tables, FTS behavior, deduplication,
and logical-generation inventory. The host authorizer admits only bounded
queries/DML against `main` and rejects transaction/savepoint control, DDL,
managed-ledger access, `ATTACH`/`DETACH`, explicit temporary-database access,
`PRAGMA` including table-valued pragma paths, extension/UDF loading,
`executescript`, backup, serialization, and writes outside the host-fixed mode.

When `work` returns, the host first invalidates the inner facade. It then
accepts only recursively exact built-in scalar/container types using checks
that invoke no user protocol, property, iterator, mapping, subclass, callback,
or lazy value; only that inert value is copied and frozen. The host rechecks
cancellation/deadline, provider/plugin, exact test artifact and binding,
activation, trust, database identity, ledger, structural integrity, and roster/
inventory evidence. Readiness then ends its read transaction and records
`known_read` before returning the copied inventory result. Projection alone
begins and strictly checks a write commit; only a known write outcome records
`known_committed` or `known_replay` and returns the copied result, allowing the
provider to construct a truthful acknowledgement.

The outer invocation owns a non-plugin-mutable sticky facet state:

```text
unused
-> in_flight
-> known_read(database, inventory, generation)
 | known_committed(key, digest, generation, inventory)
 | known_replay(key, digest, generation, inventory)
 | failed
 | outcome_unknown
```

A provider acknowledgement is accepted only when it exactly matches the host-
recorded known outcome. Catching a sanitized database exception and returning
`committed` cannot override `failed`, `outcome_unknown`, an unused facet, or a
mismatch. Any exception, invalid or escaping value, recursive/repeated/cross-
thread/retained use, sticky database failure, drift, revocation, or failed
revalidation before commit triggers a confirmed rollback where possible and
closes. Once commit begins, any commit exception poisons and closes the
connection as `outcome_unknown`; it does not claim rollback. Deadline checks
and SQLite progress interruption cover cooperative and SQLite-interruptible
work only. A provider looping in ordinary same-process Python cannot be hard-
cancelled or forced to release the transaction and remains unresolved.

This narrowly callback-shaped transaction is allowed because it begins and
ends inside one selected provider call and cannot mutate canonical Memory
facts. It does not weaken the prohibition on a callback spanning Phase 1 and
the independent canonical commit. It also makes no containment, hard-
cancellation, or malicious-code isolation claim for trusted same-process
Python. The admitted read is only the content-free readiness check; general
Memory search remains deliberately left to later concrete pressure.

### Replay, lifecycle, and receipt invariants

Materialization and projection remain separate tracks reconstructed from
durable facts rather than a new status table:

```text
no complete canonical facts
-> no materialized success

complete canonical readback, no exact receipt
-> materialized / projection pending-or-unknown

complete canonical readback plus exact receipt
-> receipt-qualified projection
```

Suppression is a dominant overlay checked before Phase 2, provider admission,
retry, receipt qualification, search, preview, and reveal. Effective, malformed,
or unreadable suppression blocks new dispatch. A late acknowledgement remains
historical evidence only and cannot reactivate the item.

The host, not either plugin, derives one stable logical delivery key from the
canonical item/object/materialization evidence, exact semantic-consumer test
artifact/handler selector, exact projection-provider test artifact/contract
binding, and the presealed logical store/generation. **The payload digest is
deliberately excluded from that key and stored beside it as a conflict
discriminator:**

- absent key: perform the first projection mutation and store key plus digest
  in the same private transaction;
- same key and same digest: perform no second effect and acknowledge exact
  replay as `already_committed`; and
- same key and different digest: fail closed as conflict and perform no
  mutation.

This is a deliberate safety refinement over the current Memory design record,
which includes the payload digest in the delivery key and therefore permits a
changed payload to obtain another key. With no durable pre-dispatch exposure
intent, that construction could silently create a second effect after a
provider commit followed by acknowledgement or receipt loss. This supporting
review does not amend the Memory record, but any admitted proof must use the
stable-key-plus-conflict-digest rule above.

The only positive provider results are matching `committed` and exact-replay
`already_committed` acknowledgements echoing the stable key, payload digest,
and logical generation. The host creates a metadata-only receipt only after a
known provider commit and matching acknowledgement, then strictly reads it
back. No receipt exists for an unknown provider outcome. Receipt uncertainty
is reconciled before another provider call; a confirmed absent receipt retries
only the same sealed binding, key, and digest after fresh gates.

Crash handling is correspondingly strict:

- a failure before proposal return has no canonical success;
- an object left before failed graph commit is an orphan, never canonical
  Memory and never projected or revealed;
- unknown canonical commit/readback blocks Phase-1 redispatch and Phase 2 until
  whole-fact reconciliation proves exactly one complete matching graph or a
  confirmed rollback;
- confirmed canonical commit followed by Phase-2 failure remains materialized
  with projection pending;
- Phase 2 may retry only as a fresh same-artifact invocation reconstructed from
  durable truth;
- provider commit or acknowledgement loss retries only the same stable key and
  digest, whose dedupe row is atomic with the provider mutation; and
- contradictory, partial, duplicate, corrupt, or unreadable canonical or
  receipt evidence fails blocked/unknown rather than guessing compensation or
  success.

No lifecycle hook, ambient event subscription, outbox, background worker, or
mutable in-flight enumeration is introduced. Restart recovery is an explicit,
freshly authorized operation using a host-owned operation correlation and
strict durable readback.

### Proof admission and stop gate

The exact admissible proof slice is:

```text
explicit create
-> proposal return and revocation
-> independent host commit/readback
-> fresh-process same-handler continuation
-> content-free selected-provider readiness call and own-database read
-> one prebound projection-provider call
-> selected provider's one-use own-database write transaction
-> acknowledgement and host receipt readback
```

It must use a real Core-free external Memory fixture invoked twice without a
shell through bounded canonical JSON, with its test-owned artifact digest and
fixed handler/phase selectors sealed before Phase 1 and rechecked before Phase
2. A Core restart between phases must reconstruct solely from durable Core
facts plus the independently supplied exact fixture artifact. No mutable
module-global or other process-local state may carry Phase-1 data into Phase 2.
The external path is test input, not persisted authority. This proves a test
artifact seam, not ADR-016/118 runtime activation. Subprocess use is a fresh-
state seam, not a containment claim.

Minimum evidence includes:

- decline, valid proposal, closed-schema/bounds/reference validation, and
  rejection of content/scope/source mutation, extra authority fields, and
  plugin-authored durable IDs or routes;
- object-orphan, graph rollback, canonical commit/readback uncertainty, exact
  restart reconstruction, wrong-artifact/binding/gate denial, and no Phase-1
  redispatch after an unknown commit;
- existing/migrated own-database success plus missing, drifted, symlink/path-
  injection, cross-plugin, mode/authorizer, retained/repeated/reentrant/cross-
  thread facade, rollback, cancellation, and commit-unknown negatives, with an
  unselected plugin database byte-unchanged;
- first delivery, exact replay, changed-payload conflict, provider commit plus
  acknowledgement loss, and receipt commit/readback fault injection;
- literal sentinel persistence only in the intended canonical object and
  selected provider database, never in events, receipts, lifecycle metadata,
  SQL diagnostics, exceptions, traces, logs, or broadly readable inspection;
  and
- static and built-wheel/catalog proof that no production import, dormant
  helper, manifest, public identity, migration, runtime facet, CLI/HTTP route,
  event subscriber, generic invoker, service locator, or packaged test surface
  was introduced.

Stop and delete the proof if it needs any `branespace/**` or production package
change, direct plugin import, shell orchestration, ambient path, retained
control across canonical commit, raw SQLite object, Core-owned Memory topology
or provider schema, generic fact/SQL service, provider-authored routing,
different-key retry, guessed compensation, or a claim of containment. If the
proof later passes, it remains feasibility evidence only; production runtime
database access would still require a separately admitted architectural
decision, and the Memory, Agentic, Computer, CLI, and HTTP execution milestones
would remain independently gated.

## Memory Gate-A Test-Only Proof Result

Date: 2026-07-16

Status: supporting feasibility and package-exclusion evidence only. This
section records the result of the exact proof admitted above. It is not an ADR,
does not amend an accepted decision, and grants no production authority.

### Exact evidence baselines

- Core proof commit:
  `8d3da16277bc595baae9c535e0501c480723e4dd`.
- External Memory acceptance commit:
  `20156d461baf4eed1ee206d5c0fcd5f352ef8d97`.
- Memory's historical design `CORE_BASELINE` remains exactly
  `70afaa51b1c61060aae5be770c3adf88325ee661`.
- Memory records the test-only Core proof separately in
  `PROOF_CORE_BASELINE`; it does not repin or broaden the historical production
  compatibility claim.

The earlier exact-baseline tables in this audit remain the historical inputs
to their respective reviews. This result advances only the selected
package-excluded feasibility question. It does not change the installability
or production-readiness rows for Memory.

### Result

Result: **PASS for the exact package-excluded feasibility proof; production
Gate A and an all-plugin CLI/HTTP execution smoke remain NO-GO.**

The proof demonstrates the selected end-to-end shape:

```text
real external Core-free Memory artifact
-> closed Phase-1 proposal and authority revocation
-> host-owned object/graph commit and strict durable readback
-> fresh same-artifact Phase-2 process from committed evidence
-> content-free readiness for one presealed projection provider
-> that provider's one-use own-database transaction
-> exact acknowledgement and metadata-only receipt readback
```

The external Memory repository owns the real semantic fixture and invokes it
only as a sealed artifact through Core's test harness. The fixture imports no
Core or Core-test module. Direct execution under `python -I -S -B` and both
semantic phases pass. The restart acceptance performs Phase 1 in a fresh child
Python process running the Core proof harness, lets that process exit, and
resumes Phase 2 in the parent from durable facts plus the independently
supplied exact fixture artifact. This establishes fresh-state continuation; it
is not a claim that a composed production Core server was restarted.

The selected provider proves content-free private inventory readiness before
disclosure, then performs projection mutation and logical delivery-key dedupe
atomically in only its host-derived existing private database. The proof uses
one stable logical delivery key with payload digest as a conflict discriminator:
first delivery commits once, exact replay makes no second effect, and changed
payload conflicts. A receipt is created only after a known provider outcome
and exact acknowledgement.

### Verification evidence

- The focused Core Memory proof suite passed 54 of 54 tests.
- The complete Core suite ran 2,433 tests and completed successfully, with one
  intentional skip.
- Ruff lint and format checks and `git diff --check` passed.
- The external Memory acceptance passed four of four tests in its real
  repository, including direct Core-free execution, both phases through Core,
  child-process Phase 1 followed by durable resume, and baseline/source
  integrity.
- The external acceptance validates the Core proof commit's ancestry, the
  unchanged historical Memory baseline, all eight live proof sources against
  the accepted tree, the external fixture's repository path, a strict standard-
  library import allowlist, and each directly imported Core harness module's
  origin before using the harness. A deliberately dirty proof source was
  rejected before Core proof import.
- Two independent final reviews returned GO for this narrow feasibility scope
  with no remaining architecture or security blocker.
- A clean source copy built
  `branespace-0.0.0-py3-none-any.whl` with 390 members and size 537,905 bytes.
  Its SHA-256 is
  `2259478d3d286b653803557cd35a98102c900aa1261fe72b409b1a5bf43b8ee1`.
  Wheel inspection found only the `branespace/` package and distribution
  metadata: no proof/test marker, repo-local plugin source, external fixture,
  unexpected catalog member, or test-only Memory surface was packaged.

The proof matrix covers closed semantic shape and bounds, exact Unicode byte
limits, scope/source/content fidelity, plugin-authored authority rejection,
object-orphan and canonical transaction uncertainty, lifecycle and artifact
drift, suppression and staged gate revocation, private-database identity and
migration seals, path/symlink/cross-plugin/authorizer denial, retained and
misused facade denial, read/write/rollback/commit uncertainty, stable-key
replay and conflict, receipt uncertainty, and sentinel non-disclosure across
metadata, diagnostics, exceptions, traces, and logging.

### Package and authority boundary

The Core proof changes only `tests/**` plus this supporting audit. It changes no
`branespace/**`, `plugins/**`, `shell/**`, package configuration, manifest,
migration, public identity, runtime registration, service, CLI command, HTTP
route, or ADR. The external Memory acceptance adds no production manifest or
runtime module. Its executable fixture and verifier remain test-owned.

The proof therefore closes only the uncertainty that the exact two-phase and
own-database shapes can be made coherent using existing substrate. It does not
authorize copying the harness into production, expose a reusable fact writer,
continuation context, generic invoker, SQL service, database handle, or claim
same-process containment or hard cancellation.

Production Memory work still requires a separately admitted architecture and
implementation decision for public contracts and identities, runtime artifact
custody, policy and trust integration, retrieval, preview, suppression,
forgetting, recovery, observability, packaging, and CLI/HTTP behavior. Computer
Resource and dynamic Agentic production gates also remain independent. An
"all plugins installed" claim is still false until those real production
surfaces exist and pass their own acceptance.
