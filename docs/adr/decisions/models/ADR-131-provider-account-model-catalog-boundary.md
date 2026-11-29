# ADR-131: Provider Account Model Catalog Boundary

Date: 2026-08-21

## Status

Accepted

Owner-approved amendment, 2026-11-30, coordinated across ADR-131, ADR-148 and ADR-159.

Account-model and adapter-option catalogs continue to describe candidate availability. A person can review an exact model, package, and connection in the Profile editor and authorize the synthetic inference check described by ADR-148 and ADR-159. Listing or refreshing candidates neither runs that check nor establishes tool compatibility.

Owner-requested in-place clarification, 2026-10-25, coordinated with ADR-081/148:
an exact model/deployment target explicitly configured for a provider-native
protocol may appear as `adapter_supported`, never `account_available` without
account evidence. This admits discoverable native-image candidates for services
without account enumeration. It proves no image compatibility: v2 candidates
remain unverified and use the existing explicit check before binding. Connection
settings and their canonical revisions remain part of the check fingerprint.

Owner-approved in-place amendment, 2026-10-25: shared model-aware compaction;
see the dated amendment below and coordinated ADR-071/095 ownership.

Amended in place on 2026-09-29, with ADR-148 and ADR-159, to admit
provider-declared catalog links for native tools and exact observed compatibility.
Bounded process-local metadata caches may coalesce reads for an unchanged
connection and runtime. They do not cache authorization or become durable catalogs.

Accepted on 2026-08-21 after the owner required provider-backed model discovery
and frequent per-operation model selection for the initial Web Shell.

Amends: ADR-074, ADR-081

Builds on ADR-040, ADR-071, ADR-079, ADR-117, ADR-118, and ADR-127.

Amended by ADR-148 on 2026-08-29 to keep image-generation and Web-search
compatibility explicitly provider-owned and capability-specific. An account
catalog record, model-family name, or successful text invocation proves
neither new tool contract and cannot make a tool role bindable.

ADR-148's 2026-08-29 in-place correction applies the same rule to current
`image.generate.v2`: v1 compatibility does not imply v2 compatibility, and a
provider must declare the exact capability/model pair independently.

Amended by ADR-159 on 2026-09-06: new model/Agent tools options require exact per-model contract compatibility and explicit saved selection; catalog presence, name heuristics and sole availability cannot create support or authority.

## Context

The existing `model.provider_options.v1` contribution answers whether a
provider adapter recognizes a model target. It is deliberately secretless and
may use only validated non-secret connection settings. That contract is enough
for static recommendations and local runtimes, but it cannot enumerate the
models visible to an authenticated cloud-provider account.

Cloud providers expose account-scoped catalog operations. Calling one uses an
exact configured connection and credential, performs an external network read,
and may reveal account-specific availability. Giving the existing options
resolver a generic vault or making a surface call a provider directly would
collapse compatibility inspection, connection authority, and provider protocol
ownership.

The architecture admission gate is met. The Web Shell and CLI are concrete
consumers; the change establishes a new secret-capable cross-plugin operation
and external-effect boundary; static lists, a generic secret-capable options
query, direct surface access, and deferral are materially different choices;
ADR-074 explicitly leaves generic pre-authority secret access unadmitted; the
choice is provider-independent; and the provider plugin, app service,
connection, vault, command, and surface owners are known.

## Decision

Branespace admits one distinct transient provider-account catalog operation:

```text
query identity     model.provider_account_catalog.query.v1
result identity    model.provider_account_catalog.v1
```

It is not `model.provider_options.v1`, model invocation, a saved preset,
authority to run a model, or a persistent global catalog.

### Exact Provider-Owned Facet

An active model provider may register one optional catalog resolver for its
exact provider id, provider plugin id, and model capability. The resolver must
originate from the mounted provider runtime artifact and is published only
when those identities, activation evidence, authority descriptor, handler,
and provider contract sidecar are coherent.

Provider endpoints, request formats, authentication headers, pagination, and
provider response translation stay in the provider plugin. Core and inbound
surfaces do not know a provider URL, credential format, SDK object, or raw
provider response.

### Dedicated Operation-Scoped Connection Context

After trusted command admission and exact resolver selection, the app service
may create one `ProviderAccountCatalogContext` bound to:

```text
selected provider id
selected provider plugin id
the provider authority's exact connection type
one operation lifetime
```

The context resolves only the current usable default connection for that exact
provider-owned type and exposes only its validated settings plus declared
requirement-name secret access. It provides no arbitrary connection selector,
secret ref reader, vault, database, source root, authority token, provider
override, or model invocation callback. The host invalidates the context and
all derived callbacks when the resolver returns or fails.

This is not `ProviderInvocationContext`. It cannot invoke inference or
embedding and is unavailable during source discovery, installation,
activation, inspection, static options queries, or preset reads.

### Bounded Content-Free Network Read

The operation carries only the exact provider identity and bounded result
limit. It carries no prompt, file, image, Memory content, model input, output,
or arbitrary provider request data. A resolver may perform only the bounded
provider-native metadata read needed to enumerate models for the selected
account. It must not run a model, upload content, mutate provider state,
install or delete a model, change a connection, persist a selection, or grant
authority.

The first contract permits at most 256 normalized model records, one provider
request sequence, a ten-second provider timeout, a four-mebibyte response
ceiling, and no automatic retry. Provider errors and malformed results become
one fixed sanitized unavailable outcome. Results and failures must not expose
credentials, refs, connection values, headers, raw bodies, URLs containing
userinfo, provider diagnostics, or local paths.

### Availability Is Not Compatibility

An optional native-tool options v2 resolver may name one account-catalog provider
from its own plugin and exact connection type. Core follows that declared link;
it does not infer a relationship from provider names. V2 adds `unverified` to
the existing `available`/`unavailable` observations. Only v2 declarations receive
the v2 query; v1 remains exact. Account-visible unverified candidates remain
visible in the selector but cannot be bound until the explicit ADR-148 check
succeeds. An explicit provider rejection cannot be overridden by old evidence.
The catalog itself still proves no tool compatibility and performs no inference.

Catalog and local capability metadata may use bounded, process-local caches and
coalesce concurrent identical reads. Cache identity includes the exact endpoint,
connection configuration and credential binding where applicable; local metadata
also includes the live model digest. Errors are not successful empty catalogs.
No background refresh, per-turn account scan or catalog-wide paid probing is
admitted. Discovery cache expiry does not expire grants or saved selections.

Each result record has an exact model id and one closed classification:

```text
recommended         adapter-maintained recommendation and account-visible
adapter_supported   adapter-maintained compatible target, not account-confirmed
account_available   account-visible, endpoint compatibility not asserted
```

A provider account listing proves only that the provider returned an id for
that account. It does not by itself prove compatibility with
`model.infer.v1`, multimodal support, tools, price, context length, safety,
locality, or availability for a later call. The Shell must present that
distinction honestly. `model.provider_options.v1` remains the model
target-resolution contract. Native-tool binding additionally admits the exact
ADR-148 check receipt; this does not widen inference or function-tool contracts.

Catalog results are transient projections. They are not events, Branes,
settings, presets, grants, bindings, defaults, or database rows. The accepted
slice performs no background refresh and does not silently substitute a model.

### Surfaces And Per-Operation Selection

CLI and authenticated trusted local HTTP/Web Shell are consumers of the same
transport-neutral app service. HTTP uses an explicit command-style request,
local command authority, bounded input, and `Cache-Control: no-store`; there
is no unauthenticated provider proxy or generic HTTP catalog bus.

After the user selects a configured provider, the trusted Shell may trigger
the bounded catalog operation while rendering that provider's model selector.
It falls back to the static provider options when the account catalog is
unavailable and labels the source/classification. A selected model applies to
one operation unless the user explicitly saves it into a preset. ADR-127's
saved default remains unchanged, and Core revalidates exact provider/model
authority for every override before execution.

## Alternatives Considered

- **Put credentials into `model.provider_options.v1`.** Rejected because it
  would turn a secretless compatibility facet into ambient pre-authority vault
  access and blur trusted binding evidence with account metadata.
- **Call providers from the browser or HTTP surface.** Rejected because it
  would expose credentials and duplicate provider protocol, connection, and
  error policy outside the provider plugin.
- **Persist a global provider catalog.** Rejected because account availability
  is transient, may be large or stale, and is not canonical user state.
- **Keep only plugin-maintained lists.** Rejected because they cannot honestly
  represent the models available to a configured account.

## Consequences

Users can discover account-visible models automatically and choose a different
model for one run without rewriting their saved profile. The cost is one
separate runtime facet, app-service operation, tightly bound secret context,
and explicit external metadata read. Provider options and exact ADR-148 native
check receipts establish compatibility; account catalogs never become authority.

File/image inputs, provider file uploads, multimodal request blocks, pricing,
background synchronization, pagination beyond the bounded first result, and
persistent account-catalog caches remain separate decisions. Exact native-tool
check receipts are durable facts under ADR-148, not account-catalog persistence.

### Context metadata (2026-10-25)

Under ADR-071's owner-approved context-budget amendment, catalog/options evidence
may carry typed provider-reported context/input/output limits and evidence revision.
Metadata observation is not model disclosure authority or proof of a current runtime
allocation. Request counting sends content and remains outside this catalog boundary.
