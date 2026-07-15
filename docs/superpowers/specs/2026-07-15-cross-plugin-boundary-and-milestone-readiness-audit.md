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
3. Run `scripts/verify.py`; require all 65 tests to pass.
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

Proceed after F-01 through F-06 close in their owning repositories and the exact
Core pin is supplied. Its production surface is otherwise compatible with
current Core, as demonstrated by 64 non-pin tests and mixed-source activation.

### Memory

Remain parked. Its Phase 2 design accurately identifies two missing boundaries,
but neither passes the second-consumer gate. Do not allocate names, add a
generic fact-proposal SDK, expose a database handle, or create an ADR yet.

### Local computer resource

Remain parked at explicit `NO_GO`. The Darwin host cannot substitute for exact
bare Debian GNU/Linux 13.6 amd64 evidence. Do not activate a runner, infer a
trusted-host pass from fixture tests, or compose it into agent runs.

## Verification Performed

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

## Final Recommendation

Do not implement memory or computer-resource Core support next. First harden
the two production model adapters, repin agentic acceptance, and add the
production-to-production acceptance matrix. Then run the opt-in live milestone
with both model providers active and explicitly selected.

That sequence tests the architecture already accepted without expanding the
kernel to satisfy designs that are not yet production consumers.
