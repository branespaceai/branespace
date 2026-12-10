# ADR-002: Kernel Interaction Membrane, Contract Packages, and Runtime Binding

Date: 2026-12-09

## Status

Accepted

Consolidates the kernel-mediated plugin interaction membrane, closed `branespace.plugin_api`
import facade, inert contract vocabulary, versioned capability contract packages, process-local
runtime loading, deterministic operation binding plans, and closed provider-failure signaling.
Cross-references refer to the consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Branespace must allow first-party and third-party plugins—models, agent engines, tools, Memory
corpora, domain-record authorities, relevance providers, channels, and sandboxed views—to
complement, substitute, and compose with one another without turning the system into a mesh of
private integrations. Direct cross-plugin imports, load-order overrides, unvalidated JSON
payloads, or database-persisted runtime handles would introduce hidden authority, dependency
cycles, nondeterministic provider selection, and leaked internal exceptions that the kernel
cannot audit or govern.

## Decision

### 1. Kernel-Mediated Interaction Membrane and Non-Privileged Feature Composition

All inter-plugin interaction crosses the **Interaction Membrane**:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

The membrane consists solely of versioned, inspectable events, branes, typed relations,
capabilities, projections, policies, and mediated streams (`ADR-001`, `ADR-004`). Plugins must
never communicate through:

- direct imports or calls into another plugin's runtime modules;
- hidden globals, shared mutable implementation state, or private service locators;
- direct reads or writes of Core tables or another plugin's logical storage (`ADR-001`);
- provider-specific request fields or private routing hints when a capability contract suffices;
  or
- load-order overrides, monkey-patching, or unscoped supersession.

No user-facing feature has a privileged implementation owner in Core. Features emerge by
composing contract contributions over branes. Composite and agentic plugins (`ADR-009`,
`ADR-013`) obey the same membrane: planning loops, decomposition, and dynamic Move counts are
plugin behavior executed over finite, typed, operation-scoped role bindings. Plugins never
receive an unrestricted generic capability invoker; only `ADR-014`'s finite saved-Profile tool
broker is admitted for profile-bound callable dispatch.

### 2. Closed Versioned `branespace.plugin_api` Import Facade

External production plugin artifacts must never import `branespace.kernel.*`, `branespace.app.*`,
`branespace.bootstrap.*`, `branespace.data_layer.*`, or `branespace.surfaces.*`. They may import
only explicitly admitted `branespace.plugin_api.*` coordinates (versioned contract, runtime, and
infrastructure leaves plus closed pure helpers such as `branespace.plugin_api.model_context`)
established by accepted architecture decisions.

Canonical Core contract types and constants exported by `branespace.plugin_api` leaves are exact
object references (`is` identity) to their private Core definitions—never duplicated copies or
subclasses—alongside closed `Protocol` definitions and narrow host-admitted service wrappers,
with a closed `__all__` on public modules and empty `__all__ = ()` on root aggregator packages
(`branespace.plugin_api`, `branespace.plugin_api.contracts`, and `branespace.plugin_api.runtime`).
Dependency flow is strictly one-way: Core production code outside `branespace.plugin_api` must
never import `branespace.plugin_api` or any descendant.

`branespace.plugin_api` is a narrow membrane facade, not a general SDK: it exposes no generic
`RiskClass`, capability registry, runtime loader, generic Core storage port (distinguishing
`ADR-001` startup storage-adapter infrastructure ports and narrow operation-scoped corpus or
projection contexts), policy broker, authority sealer, generic invoker, or service locator.
Import availability proves coordinate presence only—never source trust, activation, contract
compatibility, provider registration, routing, or execution authority.

### 3. Inert Contract Vocabulary and Schema Stewardship Without Monopoly

Source manifests (`plugin.json`), settings schemas, capability contract packages, compatibility
references, and runtime contract sidecars (`ADR-006`) are inert, inspectable data. By themselves
they never import code, infer activation, register active providers, create database objects,
select bindings, mutate settings or secrets, or grant permissions.

Manifest parsing is closed and fails closed on unknown fields; there is no generic
`extension_contracts` escape hatch. Eight general vocabulary families establish shared substrate
declarations: `capabilities` (`provides`, `requires`, `contracts`, `contract_requirements`),
`brane_types`, `relation_types`, `event_types`, `projections` (rebuildable views, never canonical
truth), `streams` (mediated transient flows, never hidden durable truth), `settings_schema`
(closed non-secret plugin configuration, optionally carrying `plugin.settings.capability_model_options.v1`
as an inert UI options filter), and `settings_actions` (inert `plugin.settings.action.v1`
affordances referencing one exact operation contract without scripts, URLs, or authority).
Specialized manifest families (`connection_types`, `connection_authorization_declarations`,
`domain_record_types`, `domain_record_presentations`, `domain_record_authority`,
`metadata_facet_schemas`, `semantic_facets`, `relevance_routes`, `view_types`,
`runtime_artifacts`, `provider_runtime_artifacts`, and `skills`) obey the same inert-source law
under their governing decisions (`ADR-005`, `ADR-006`, `ADR-008`, `ADR-012`, `ADR-019`).

Plugin IDs, plugin package `x.y.z` versions, and contract identities (`lowercase.dotted.vN`)
evolve independently. Contract ownership is **schema stewardship**—defining meaning, closed
schemas, and compatibility evolution—never runtime monopoly: stewards gain no exclusive
provision, UI, storage, load-order priority, or right to reject compatible third-party
implementations. Pure Core contract stewards under `plugins/` remain source-only manifests with
zero Python modules (`ADR-006`).

### 4. Versioned Capability Contract Packages, Closed Schemas, and Canonical Digests

Capability contracts are declared as inert packages and compatibility references:

- **Steward contract packages (`capabilities.contracts`):** bind host-derived steward `plugin_id`
  (taken from the containing manifest, never self-authored), unversioned `capability_name`,
  versioned `contract_id`, a non-executable UTF-8 Markdown semantic profile
  (`profile_id`, `text/markdown;charset=utf-8`, `document`), `request_schema`, and
  `response_schema`. Providerless host permission gates (such as `agent.run.tool_use` under
  `ADR-014`) cannot declare contract packages, active requirements, or provider descriptors.
- **Provider compatibility claims (`capabilities.provides[].contract_references`) and consumer
  requirements (`capabilities.contract_requirements`):** reference `(steward_plugin_id,
  contract_id, contract_digest)`. Provider references bound runtime sidecars (`ADR-006`) without
  proving runtime conformance; consumer `accepts` lists declare acceptable contracts without
  selecting concrete providers (supplemented for tool-enabled agent runs by host-derived leaf
  requirements after Run sealing under `ADR-014`).

Versioned contract, profile, and schema identifiers use lowercase dotted names (`<= 255` UTF-8
bytes) ending in `.vN`, prefixed respectively by `<capability>.`, `<capability>.semantics.`,
`<capability>.request.`, and `<capability>.response.` with distinct request and response schema
IDs—admitting only the closed `agent.run` provider-membrane exceptions
`agent.run.provider_result.v1` and `agent.run.artifact_provider_result.v1` (`ADR-007`, `ADR-013`)
in the `response` role without opening a general `.provider_result.*` namespace.

Schemas use the deterministic **`branespace.closed_json_schema.v1`** subset (`object` requiring
`additionalProperties: false`, `array`, `string` over Unicode scalar counts with optional
`unpadded: true`, `integer` with signed 64-bit bounds and boolean exclusion, `boolean`, and
`null`), rejecting floating-point `number` types, `$ref`, conditionals, regex, `format`,
defaults, coercion, callbacks, and network access. Every runtime instance check enforces an
explicit finite `CapabilityContractInstanceValidationBudget` (`max_nodes`, `max_depth`,
`max_string_utf8_bytes`, `max_array_items`, `max_integer_bits`), distinguishing budget exhaustion
from schema-shape invalidity.

Digests use **`branespace.canonical_json.v1`** (strict Unicode scalar strings without UTF-16
surrogates or Unicode normalization, UTF-8 lexicographical key sort, 2-byte escapes solely for
`\"` and `\\` with all control code points `U+0000..U+001F` emitted as 6-byte lowercase `\u00xx`
and short escapes `\b\f\n\r\t` forbidden, signed 64-bit base-10 integers, no floats, sorted
`required`/`enum` sets) to compute four domain-separated `sha256:<64-hex>` digests
(`branespace.capability_semantic_profile_digest.v1`, request and response
`branespace.capability_contract_schema_digest.v1`, and `branespace.capability_contract_digest.v1`).
Bounded `plugin.json` reads (`<= 262,144` bytes) enforce `O_NOFOLLOW` regular-file checks,
pre/post-read inode fingerprint stability, duplicate-key rejection, and pre-conversion rejection
of `NaN`/`Infinity` and numeric tokens exceeding `128` ASCII bytes, projecting into a bounded
whole-catalog contract view (`<= 4,096` records, failing closed rather than truncating, with
diagnostic-only summary flags that never authorize or globally block unrelated work). Within a
supported major release line from `0.1.0` onward, published contract meanings and digests are
immutable; incompatible changes allocate new `.vN` contract IDs alongside existing ones, and
changing contract declarations on a plugin requires explicit release replacement and reactivation
(`ADR-006`).

### 5. Process-Local Runtime Loading, Sealed Descriptors, and Startup Hooks

Plugin execution follows strict phase separation (`ADR-006`):

```text
source discovery -> install -> enable -> activate -> runtime load -> mount -> start -> operate
```

The first four phases govern inert sources, administrative state, and durable contract admission
in the selected Core database (`ADR-001`, `ADR-006`); **`runtime load`, `mount`, and `start` are
strictly process-local**. No database table across any of the five SQL engines persists live
runtime availability or callable handles. Startup Core storage adapters use `ADR-001`'s
independent pre-Core infrastructure admission; ordinary plugins load only when currently
`enabled` and matching their activated manifest digest and `ADR-006` `runtime_artifact_revision`.

The kernel owns pure descriptor types, registries, and policies without `importlib` or filesystem
I/O; transport-neutral `app` composition owns runtime loading; HTTP and CLI surfaces never import
plugin code. In-process Python loading is a trusted-code mechanism on the Core host (personal
device or managed cloud VM), not a security sandbox; isolated worker processes (`ADR-013`) and
local or remote sandboxed `computer.execute` providers (`ADR-015`) enforce their own process or
remote execution boundaries.

Verified `ADR-006` artifact snapshots compile into release-private module namespaces so
concurrent callbacks never race on global `sys.modules`, and every registered callable must
originate from snapshot-compiled code provenance (excluding worker-only modules from parent
import). Out-of-band disk edits never mutate a mounted generation; executable updates take effect
only on normal Core process startup/restart, closed onboarding expansion, or supervisor-owned
generation rollover (`ADR-018`).

Every activated manifest contributes an `ActivePluginDescriptor(plugin_id, required_capabilities)`,
supporting declarative callers (such as `ai.branespace.core.remote_tool_catalog_caller` requiring
`mcp.catalog.read` with zero entrypoints) without allowing declarative manifests to register
providers or hooks. Registered providers publish exact four-field
`ActiveCapabilityProviderDescriptor(provider_id, provider_plugin_id, capability_name, risk_class)`
records (`provider_id` unique and disjoint from all active `plugin_id`s; `risk_class` equal to
the activated declaration and never downgraded; descriptors may exist without a runtime handler,
surfacing `handler_missing` at invocation, and neither loading nor preflight ever calls handlers)
into an atomically sealed `ActiveCapabilityRegistry`. Any import, entrypoint, or sidecar
validation failure drops that plugin's entire `RuntimeContribution` while preserving unrelated
valid plugins, and callable handler references remain confined to mounted `app` invocation
services.

Optional `app.lifecycle.ready` hooks deliver at most once per mounted generation on `start()` in
deterministic `(hook_plugin_id, hook_id)` order under cooperative `async` per-hook and aggregate
timeouts without aborting Core startup on hook failure. Their callback context exposes only
host-attributed `record_observation` (`kernel.plugin.runtime.observation.recorded`) and, for
artifact-pinned releases, `ADR-003`'s callback-scoped `publish_notification`, revoked immediately
when hook delivery exits.

### 6. Multiplicity, Binding Profiles, and Deterministic Operation Binding Plans

Core separates three distinct composition concepts:

1. **Installed and enabled multiplicity:** overlapping providers, models, engines, and tools may
   coexist without activation conflict; presence never selects, orders, injects behavior, or
   grants authority.
2. **Binding profiles:** contract-family-specific durable configuration (such as Saved Agent
   Profiles under `ADR-013` or pre-execution routing targets under `ADR-020`) expressing intended
   participant selection or predicate-bounded composition without holding runtime handles,
   universal profile tables, or permission grants.
3. **Operation binding plans:** exact deterministic participant tuples resolved by host policy
   against one sealed runtime generation before authoritative or external side effects begin,
   intersecting steward package, consumer requirement, provider reference, `ADR-006` runtime
   sidecar, active generation, and `ADR-004` policy/grants.

Plans authorize only the current operation. Unresolved or ambiguous required roles fail closed or
await explicit choice without side effects: **load order, catalog order, activation timestamp, or
being the sole installed candidate is never implicit selection policy**. Open middleware ("all
compatible enabled participants") is admitted only when the governing contract defines explicit
eligibility predicates plus a deterministic total order across the nine recognized composition
modes (`singleton`, `routed`, `pipeline`, `fan_in`, `fan_out`, `ensemble`, `observer`, `sidecar`,
`exclusive`), orthogonal to participant authority (`contributory`, `observational`, `advisory`,
`authoritative`, `exclusive`). Enabled plugins never perform ambient prompt, tool-list, memory,
or policy injection. Role-binding changes require fresh consent review, whereas bounded
operational tuning parameters bind prepared-request currentness without re-prompting unchanged
scopes.

### 7. Closed Provider Failure Signal (`capability.provider_failure.v1`)

Providers report structured execution failures exclusively by returning an exact immutable
`CapabilityProviderFailure(code)` (`branespace.plugin_api.runtime.provider_failure_v1`) carrying
one of nine closed `CapabilityProviderFailureCode` values: `authentication_failed`,
`access_denied`, `request_rejected`, `resource_unavailable`, `rate_or_quota_limited`,
`provider_unavailable`, `timeout`, `transport_failed`, or `provider_failed`.

Provider adapters translate private HTTP, SDK, subprocess, or remote compute errors into one
closed code and discard raw wire bodies, status codes, headers, URLs, credentials, prompts, and
retry-after hints. `CapabilityProviderFailure` subclasses ignore attributes and collapse strictly
to `provider_failed` (never `outcome_unknown`); duck-typed non-contract return values fail as
`response_invalid`; and raised exceptions (or rejected live activity; `ADR-004`) ignore exception
prose and tracebacks, collapsing to `provider_failed` or escalating to `outcome_unknown` when
external dispatch may already have occurred (`ADR-001`, `ADR-004`). Generic trace and model
terminal failure codes for one invocation must agree (`response_invalid` remains distinct),
conversation turns project `provider_failure_code` solely from linked child-model terminal
provenance (HTTP and Shell surfaces must never infer failure codes from exception text, toasts,
timing, names, activity frames, or HTTP bodies), and failure codes never trigger automatic retry,
fallback routing, provider disablement, or permission changes.

## Consequences

Plugins compose cleanly across a narrow, deterministic kernel membrane without cross-plugin
imports, global `sys.modules` races, floating-point schema ambiguity, implicit single-candidate
fallbacks, or exception-prose leaks. Consequently, every new cross-plugin contract or manifest
family requires explicit steward schemas, canonical digests, and versioned `branespace.plugin_api`
aliases rather than ad-hoc Python imports or untyped dictionaries.
