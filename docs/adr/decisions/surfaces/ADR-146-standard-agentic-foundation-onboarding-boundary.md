# ADR-146: Standard Agentic Foundation Onboarding Boundary

Date: 2026-08-27

## Status

Accepted

On 2026-12-02 the owner approved the explicit Windows Chat only choice and optional, individually reviewed PowerShell commands for Standard setup. On 2026-12-05 the owner requested full setup on the ordinary, non-elevated desktop login of an administrator under ADR-122.

Owner-approved in-place amendment, 2026-11-30, coordinated across ADR-081, ADR-133 and ADR-146.
The six additional eligible providers below may be selected independently
from the native starter inventory when their catalog or installation is present.

In-place amended with ADR-081/133 on 2026-10-26 at the owner's request: include
the exact vLLM local provider in the closed onboarding set, with independent
inference and embedding selection and no server-management authority.

In-place amended with ADR-133 on 2026-10-26 at the owner's request: first-party
context compaction is a standard installed foundation alongside the Agentic
Engine and is bound in managed Basic Inference and Agent Profiles. Previously
the closed runtime list omitted that foundation. Existing ADR-095/097/138
consent, summary custody and model-egress rules remain unchanged.

In-place amended with ADR-081/133 on 2026-10-25 with owner approval: admit the
exact Bedrock, Azure, Vertex and Cloudflare registration-only provider runtimes.
Ollama's separately reviewed setup capability does not require an Agent,
Profile, or computer-resource provider to bootstrap the first local model.
Foundation selection still grants no model, setup or computer effect authority.

In-place amended on 2026-09-30: the former macOS-only foundation becomes one
host-selected local computer plugin from the closed macOS, Windows, and Linux
mapping below. OS selection does not establish native readiness, conformance,
or effect authority. ADR-133's corresponding resource-bearing exception follows
this mapping; ADR-122 execution and ADR-163 exact selection remain unchanged.

Further amended on 2026-09-30 with owner approval and ADR-133 to add the exact
Gemini and Anthropic inference runtimes to the registration-only foundation
set. Ordinary text-contract Agent profiles may use their exact admitted models;
this neither adds function-tool compatibility nor bypasses native protocol state.

Amended by ADR-159 on 2026-09-11: current Agent profiles share a default whether
tools are selected or not. Explicitly adding tools to the same managed preset id
makes it user-customized; onboarding and startup must not recreate or reconcile it.

Accepted on 2026-08-27 after manual product testing showed that a completed
first-run wizard could leave the Agentic Engine without Memory or a computer
resource and therefore unable to perform ordinary complex work.

Amended by ADR-163 on 2026-09-05. Current managed onboarding creates family v5
with the same restart-stable computer selection used by every Profile, so an
ordinary restart no longer rewrites its resource field or revision. The
deterministic managed identity remains only an internal ownership proof for
bounded onboarding reconciliation, not a different product lifecycle. Its
historical resource-reference lineage contributes to the closed one-time v4
migration only together with fully revalidated canonical `kernel.job.created`
binding(s) for that same reference that yield one exact provider tuple, subject
to nonterminal-turn fencing. Neither fact authorizes sole-resource inference.
After the exact deterministic managed default reaches v5, a separate idempotent
compare-and-swap may modernize only `Standard agent — {same model}` to
`Agent — {same model}`. It may append one additional first-upgrade event; custom
names and profiles remain untouched, and ordinary restarts append no event.

Amends: ADR-133, ADR-135

Builds on ADR-016, ADR-040, ADR-042, ADR-118, ADR-121, ADR-122, ADR-123,
ADR-128, and ADR-130.

Amended by ADR-147 on 2026-08-27 so the ready standard sequential preset is
actually used by ordinary durable conversations. Onboarding still grants no
effect authority; each computer operation requires its exact runtime decision.

In-place amended on 2026-08-27 after restart testing exposed that ADR-122
computer resource references deliberately die with their mounted generation.
The old rule created the standard preset once from the onboarding generation.
The corrected rule eventfully rebinds only that exact standard default to the
new generation's sole ready local-computer resource before conversation workers
start. General and user-authored presets retain ADR-135's no-substitution rule.

Amended by ADR-148 on 2026-08-29 so standard onboarding may select exact
image-generation and Web-search roles when their contracts, runtime providers,
connections, credentials, and explicit compatibility are ready. Onboarding
still grants no model, context, image, search, or computer effect authority.

ADR-148's 2026-08-30 immutable-package correction keeps preset family v2 and
its v3 execution profiles as exact historical configuration. Newly created or
reconciled managed-standard presets use family
`agent.run.composition_preset.sequential_trusted_host.v4`, current text-v4,
and current contextual-v5 execution profiles. One deterministic managed default
may move from historical family v2 or v3 to family v4 only through canonical compare-and-swap
events after every exact bound provider is current and runtime-ready. No row is
silently reinterpreted, no custom preset is upgraded, and onboarding still
grants no effect.

ADR-148's 2026-08-29 independent-provider clarification removes the incidental
assumption that an optional tool provider must be owned by the selected model
provider plugin. Standard selection prefers one exact compatible same-plugin
route; when none is ready, it may select only one ready independent provider
with one exact provider-owned target. Multiple independent routes or targets
remain ambiguous and require deliberate profile configuration. Selection still
grants no authority.

In-place corrected on 2026-08-29 so a versioned deterministic preset id derived
by the onboarding host from the exact inference-default preset id is the sole
proof of a managed standard preset. Apply creates, reuses, or replaces only
that identity. Startup and post-credential reconciliation mutate it only while
it remains the sequential default. An equal-shaped or null-tool custom preset
is never adopted, replaced, or rebound; old random standard-looking identities
receive no compatibility migration.

ADR-148's 2026-08-29 readiness correction also applies here. An optional
connection-bound tool is selected only while its exact activated connection
type and exact usable default connection agree and every declared required
credential is present. An unconfigured optional provider is omitted so the
standard model/Memory/computer composition remains usable. After a proven
credential mutation, the host may synchronously reconcile a newly ready absent
role on only the managed default and reports the sanitized follow-up state
admitted by ADR-074; credential success is not rewritten if that follow-up
cannot complete.

ADR-133's 2026-08-29 in-place delta-closure correction also applies to this
resource-bearing branch. An unrelated registration-only runtime already mounted
by the host may remain only when its exact activated identity and normalized
non-callable contribution projection are unchanged. It cannot be newly loaded,
replaced, remounted, or replayed by standard-foundation onboarding.

In-place corrected on 2026-08-30 after an immutable Memory plugin upgrade left
an otherwise unchanged onboarding-managed settings document bound to the prior
release identity. Apply and readiness now require the settings snapshot's exact
activated plugin version and manifest digest, not merely equal setting values
or row existence. Before conversation workers start, the existing managed
standard reconciliation may compare-and-swap rebind that same complete document
to the current activated schema only after the deterministic managed default,
current inference and embedding defaults, and exact unchanged selector values
are all proved. Missing or different settings, custom defaults, ambiguity, or
inspection failure receives no mutation, fallback, authority, or model effect.

## Context

ADR-133 made model providers, the Agentic Engine and local spatial semantics usable at first run.
ADR-135 made model, Memory and computer selections durable. Users still had to configure Memory,
create a sequential Profile and restart Core. Computer mounting and cleanup require process-generation
ownership. A filtered Windows administrator can use model-only conversation without the computer.

## Decision

The standard local onboarding offering includes these additional foundations:

```text
ai.branespace.core.memory                         source contract
ai.branespace.core.computer_resources             source contract
ai.branespace.memory.local_vector                  mounted runtime
```

They join the existing Agentic Engine, selected model providers, local spatial
provider, and exactly one host-selected local computer runtime:

| Core host `sys.platform` | Plugin identity |
| --- | --- |
| `darwin` | `ai.branespace.provider.computer.local_macos` |
| `win32` | `ai.branespace.provider.computer.local_windows` |
| `linux` | `ai.branespace.provider.computer.local_linux` |

Each exact provider id is its plugin identity plus `.current_user`. Core derives
the target only from its own host OS, never browser facts, request data, registry
order, or whichever plugin is present. An unknown OS or absent exact source is
an explicit setup blocker; there is no macOS or other-provider fallback. An
official bundle must expose the sources for its supported host through declared
catalog roots; development source topology may remain explicit. Selection alone
does not prove a source exists or that native execution is supported or ready.

### Default Context Compaction

Fresh-instance onboarding installs, enables and activates
`ai.branespace.context.compaction` alongside the Agentic Engine, and binds its
exact `ai.branespace.context.compaction.default` provider in managed Basic
Inference and Agent Profiles. Official bundles include its source in the same
starter catalog. Missing source or runtime readiness blocks completion.

Selection and installation grant no source retention, summarization or model
egress authority. ADR-097's existing Profile review authorizes the exact
compactor release, source policy and summarizer destination. ADR-095/138 govern
summary custody and lineage; summaries use the selected instance database under
ADR-175. Automatic installation does not introduce a second store or an
additional consent flow.

### One Closed Monotonic Foundation Expansion

ADR-133's onboarding expansion may now construct and publish a complete
candidate containing the exact local Memory runtime and host-selected local
computer runtime. This is not generic hot reload. The closed foundation-addition
set contains the following common runtimes and exactly the one computer plugin
selected above:

```text
ai.branespace.core.agentic_engine
ai.branespace.context.compaction
ai.branespace.provider.openai
ai.branespace.provider.ollama
ai.branespace.provider.vllm
ai.branespace.provider.gemini
ai.branespace.provider.anthropic
ai.branespace.provider.bedrock
ai.branespace.provider.azure
ai.branespace.provider.vertex
ai.branespace.provider.cloudflare
ai.branespace.provider.deepseek
ai.branespace.provider.groq
ai.branespace.provider.lmstudio
ai.branespace.provider.mistral
ai.branespace.provider.openrouter
ai.branespace.provider.xai
ai.branespace.relevance.local_vector
ai.branespace.memory.local_vector
ai.branespace.scheduler.local
```

The scheduler entry reflects ADR-172's existing onboarding admission.

The two added model runtimes have no resource-bearing exception. Account model
availability alone proves no function-tool, contextual, structured, embedding,
image or search support; each separately claimed package and exact authority
remains required. No finite model-name list is introduced by this amendment.

The same host-selected subset governs readiness, Apply, runtime pre-import
include sets, and managed reconciliation. Other OS computer plugins cannot be
newly imported, activated, or mounted by this onboarding path. Unknown or
unavailable targets do not silently omit the computer foundation.

Exact unrelated registration-only runtimes already mounted by Core may coexist
under ADR-133's retained-identity and contribution-projection checks; they are
not members of this addition set.

The resource-bearing publication branch is selected whenever the candidate
introduces the exact computer facet into a generation with no computer facet or
mounted computer resource. The exact local Memory resolvers may already be
present and are retained without replay; their presence must not divert the new
computer facet through the registration-only publication path.

The resource-bearing branch is admissible only when:

- every existing ADR-133 identity and monotonicity check passes;
- the current mounted computer catalog contains no resource;
- no computer operation, preparation, worker, supervisor, quarantine, or
  lifecycle hook has been published from that empty catalog;
- the candidate contributes exactly the host-selected computer resolver and the
  local Memory active-generation resolvers admitted here;
- the candidate contributes no application lifecycle hook;
- Core constructs the replacement computer catalog under the existing host
  operation-scope registry before publication; and
- one generation-locked publication replaces the immutable runtime result and
  empty computer catalog together.

Failure before publication stops the unpublished candidate catalog and leaves
the current generation unchanged. After publication, Core stops the replaced
empty catalog. A cleanup acknowledgement that cannot be proven is an onboarding
failure and must not be reported as ready. Existing non-resource ADR-133
expansion retains its earlier path.

This mechanism cannot replace an already mounted resource, add a second
computer provider, change an activated loaded identity, replay lifecycle
signals, or expand an arbitrary Memory or computer plugin. Those cases still
require a separately governed generation transition or process restart.

### Complete Standard Configuration

After the complete candidate is mounted, onboarding:

1. stores local Memory's retention selector from the chosen inference target;
2. stores local Memory's embedding selector from the chosen embedding target;
3. derives the versioned host-managed sequential preset id from the exact
   inference-default preset id and creates, reuses, or compare-and-swap replaces
   only that ADR-135 identity in current family
   `agent.run.composition_preset.sequential_trusted_host.v4`, mapped to the
   text-v4 or contextual-v5 execution profile, with the Agentic Engine, chosen
   model, local Memory `default` scope, mounted local computer, and ready
   optional tools; and
4. makes that preset the default of the current sequential family.

Repeating Apply is idempotent for the same exact selections under the same exact
activated Memory release identity. Equal selector values bound to a prior
plugin version or manifest digest are compare-and-swap replaced through the
ordinary settings command against the current activated schema. A later
deliberate onboarding choice may replace the Memory selectors and create or
select the managed identity derived from its selected inference default. It
does not scan for, adopt, replace, or delete a user-created preset merely
because its document is equal. A deleted managed identity or an incompatible
document at that identity fails closed without a random fallback; explicit
reinitialization, not a compatibility heuristic, is required.

Standard onboarding readiness is `ready` only when every standard source and runtime is
current, the Memory settings snapshot matches the exact activated Memory
plugin version and manifest digest, and a sequential family default exists.
Saved inference and embedding defaults or a stale settings row alone are not
readiness.

### Optional PowerShell Selection on Windows

On ordinary Windows, Personal Standard setup may offer the inbox Windows PowerShell Desktop advertised by the selected ADR-122 Computer.
The user reviews its executable and fingerprint. Core records the preference for the stable ADR-163 selection and rechecks provider, resource, principal and executable for each Run.
The Agent requires a current selection before sending, including for previously saved profiles. Users may skip, decline, turn it off or review a changed selection.
Each proposed command requires separate ADR-122 approval of the executable, ordered arguments `-NoLogo -NoProfile -NonInteractive -Command`, the complete script argument and the working directory.

### Optional Chat-Only Setup on Windows

Personal Windows Core may offer **Chat only** after independently verifying the interactive user's non-elevated UAC limited token
and deny-only Administrators SID, and the sources and runtimes for the selected Basic Profile.
An existing Standard Computer refusal stays visible. An explicit choice saves the selected provider and model as the ADR-127 Basic Inference Profile and default, using the Agentic Engine, standard compactor and reviewed connection.
When the installed or bundled Windows Computer supports the current token, full setup is the default. Users with a saved Basic Profile can start full setup in the same workspace.
Opening the wizard preserves that profile and its permissions. Saving full setup selects a distinct inference default even when it uses the same model, and retains the saved Chat only Profile.
Computer execution and bindings, embedding and sequential Agent defaults, and Memory configuration are outside this operation. Sending requires the exact Profile review, model permission and applicable conversation-context disclosure grant.

Core reports chat configuration separately from Standard readiness. On reopen it verifies the current default revision and exact document
at the host-owned chat-only preset ID derived from the provider plugin, provider and model, and rechecks runtime and connection availability.
Unrelated, edited, stale or deleted presets cannot establish this choice. When the Standard foundations become available the user may select Standard setup.

### Generation-Local Standard Resource Rebinding

ADR-122's opaque computer resource reference is scoped to one mounted process
generation and cannot be reused after restart. A CLI-launched Core server
therefore performs one bounded standard-foundation reconciliation after its
mounted runtime starts and before durable conversation workers start.

Reconciliation is eligible only when the current inference-default pointer has
the exact current inference-preset revision and the sequential default points
to the versioned managed id derived from that inference-preset id. An already
current managed record must be active family v4 and retain the standard Agentic
Engine, exact inference provider/model, bound local Memory `default` scope,
closed optional-tool shape, and current text-v4/contextual-v5 execution-profile mapping. Document
shape is a consistency guard after identity proves ownership; it is never
ownership evidence. The active runtime must expose exactly one
`computer.execute` provider owned by the local computer plugin and exactly one
ready mounted resource. Core then performs a compare-and-swap replacement of
only the managed record's changed generation-local resource or newly ready
absent optional role and refreshes the default's exact revision through the
existing canonical preset events.

The host mapping does not substitute another provider into a saved stable
selection or custom Profile. Historical family-v4 macOS lineage retains its
original exact provider tuple; changing hosts does not convert that evidence
into a Windows or Linux selection. ADR-163 still requires fresh exact selection
and current per-Run authority without rewriting historical bindings.

That same eligible reconciliation first proves the embedding-default pointer's
exact current preset revision and derives the complete standard Memory settings
document from the exact current inference and embedding targets. If the stored
document has exactly those values but names a prior Memory plugin version or
manifest digest, Core may compare-and-swap replace those unchanged values under
the exact activated settings schema and current mounted runtime. A current
snapshot is a no-op. A missing snapshot, different selector value, stale or
missing default revision, unavailable schema, or settings conflict blocks the
whole managed reconciliation; no partial preset rebind or inferred setting is
performed.

A default at the deterministic managed identity may instead still be an exact
active historical family-v2 record mapped to v3 execution profiles. Core may
upgrade that record to family v4 only after it proves the current exact Agent
provider declares and is ready for the current profile package, the selected model, Memory,
and mounted computer providers are current and ready, and every non-null native
tool provider, contract, connection, credential, and target is current and
ready. The source revision and default revision must both match. The host then
appends the ordinary canonical preset-replaced and default-set events in one
compare-and-swap transition; it never edits or reinterprets the historical row
in place. Any missing, stale, ambiguous, or incompatible participant leaves
the v2 record exact and unavailable for new execution, reports repair-required
readiness, and performs no fallback or partial upgrade.

A custom default, including an equal-shaped or explicit null-tool custom
preset, a stale inference-default revision, a different provider or Memory
shape, a conflicting bound tool, no ready resource, multiple providers, or
multiple ready resources causes no mutation or fallback. A bound optional tool
whose credential later disappears is not removed; ADR-135 availability marks
that profile unavailable until the credential is restored or the user edits
the profile. Family v2 remains readable only as historical configuration and
cannot become a new default or execution selection. Rebinding performs no
model request, computer operation, authority grant, approval, or external
effect. A later Run still seals and revalidates the current generation and
requires every ADR-123 operation-local decision.

### Authority Is Unchanged

Installation, activation, mounting, settings, and preset selection grant no
model, Memory, computer, filesystem, network, physical-effect, or plugin
authority. Every Run requires its governing binding, policy, approval and provenance.

## Alternatives Considered

- **Manual restart and second Apply.** This makes first-run success depend on the operator
  understanding process generations and repeating configuration.
- **Activate standard plugins at startup before consent.** Source presence and first-party
  authorship confer no activation authority. This would bypass durable lifecycle intent.
- **Reuse the registration-only swap for Memory and computer.** Replacing only the loading
  result omits computer mount, supervisor, stop, and Memory resolver custody.
- **Generic runtime reload.** Replacement, unload, lifecycle replay, active effects,
  quarantine and arbitrary plugin cleanup exceed first-run needs.

## Consequences

Standard setup makes the complete composition available in one Core process through a
resource-bearing generation swap. Chat-only setup uses the existing registration-only path.
