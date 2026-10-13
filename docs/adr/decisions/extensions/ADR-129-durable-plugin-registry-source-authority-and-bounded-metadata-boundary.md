# ADR-129: Durable Plugin Registry Source Authority And Bounded Metadata Boundary

Date: 2026-08-20

## Status

Accepted

Amended by ADR-176 on 2026-10-13 for separately consented TUF acquisition
trust, immutable signed packages, canonical observations and receipts. Source
revision also advances atomically with acquisition facts; v1 browse identity
and its inert metadata protocol remain unchanged.

Accepted on 2026-08-20 after the owner required the official Branespace
registry and operator-selected private registries to be first-class onboarding
and System configuration.

Amends: ADR-040

Normative companion: docs/adr/companions/2026-08-20-plugin-registry-source-authority-and-bounded-metadata-boundary.md

Builds on ADR-007, ADR-008, ADR-117, ADR-118, and ADR-126.

Amended by ADR-130 on 2026-08-21: the production recommendation remains the
exact official coordinate, while an explicit development process may present a
canonical loopback recommendation with a distinct non-official registry id.
The development override is composition only, performs no contact, and cannot
become durable truth or impersonate the official registry.

## Context

Plugins cannot be explored or acquired from a remote marketplace until the
local node knows which registry services its operator intends to contact.
Branespace must recommend `https://registry.branespace.ai`, while also allowing
an individual, home installation, or enterprise to use one or more registries
on a LAN or private network without silently falling back to the official
service.

A registry URL alone is not an authority identity. A service controls the
registry id and key claims returned by its discovery document. Silently
accepting those claims merely because contact succeeded would let the service
define the identity against which it is checked. Priority also cannot establish
identity: choosing the first result would hide a same-plugin, same-version,
different-bytes conflict.

The current registry prototype is useful as a discovery and storefront
contract, but its package manifests, archive layout, hashes, and placeholder
signatures are not compatible with the accepted Core source and runtime
contracts. ADR-007 admits only inert local filesystem source discovery;
ADR-008 installs one exact local source release; ADR-117 package digests do not
authenticate publishers; and ADR-118 activation staging is not a remote
archive verifier. Treating prototype marketplace data as installable source
would silently cross all four boundaries.

The architecture admission gate is met. Onboarding, System settings, CLI, and
the Web Shell are concrete consumers; registry selection is durable local
authority and a security-sensitive egress boundary; a single implicit official
URL, ordinary plugin settings, browser-owned configuration, and deferral have
materially different consequences; no current ADR owns remote registry-source
authority; and the application, HTTP, Shell, source-catalog, and lifecycle
owners are known.

## Decision

Branespace admits a durable, local, multi-registry **plugin registry source
authority**. It identifies a remote service that trusted local surfaces may
contact for bounded registry metadata. It is not a plugin source record,
publisher identity, package trust decision, permission grant, lifecycle fact,
provider route, or installation authority.

### Closed Durable Source State

One source record contains:

```text
source_id
kind: official | custom
registry_id
display_name
base_url
api_base_url
protocol_version
anonymous_access
allow_insecure_http
trusted_keys
identity_digest
enabled
priority
revision
status: active | deleted
created_at
updated_at
deleted_at?
```

`source_id` is a host-validated opaque identity and is never reused. The kind,
registry id, normalized endpoints, protocol version, anonymous-access mode,
insecure-transport choice, trusted-key set, and host-derived identity digest
are immutable for that source id. The display name, enabled flag, and display
priority are one complete mutable document replaced through optimistic
compare-and-swap. Deletion creates an irreversible tombstone. Changing any
immutable authority coordinate requires an explicit new source identity.

The protocol id is fixed by the `plugin.registry_source.v1` family rather than
stored as caller-selectable state. It still participates in the host-derived
identity digest with the stored protocol version.

Canonical facts append under one bounded source using:

```text
kernel.plugin_registry_source.created
kernel.plugin_registry_source.replaced
kernel.plugin_registry_source.deleted
```

The current source table is a transactional projection of those facts, not a
second canonical settings store. Browser storage, environment variables,
ordinary plugin settings, registry responses, and onboarding progress never
become competing truth.

Among non-deleted records, normalized `base_url` and claimed `registry_id` are
each independently unique. Disabling a source preserves its identity, reserved
coordinates, and history. Only its irreversible tombstone releases those
coordinates for a newly identified source.

### Local Authority Identity And Pinned Keys

The host derives `identity_digest` from the exact normalized protocol,
registry id, endpoints, anonymous-access mode, and ordered trusted-key
fingerprints fixed by the normative companion. The remote service's claimed
registry id is necessary but insufficient. Two endpoints claiming one registry
id conflict, and two key sets at one endpoint denote different local authority
identities.

Trusted keys enter through local configuration, an application-release
recommendation, or explicit operator confirmation of one exact pre-creation
probe. The latter is a visible trust-on-first-use ceremony: the UI must show the
normalized endpoint, claimed registry id, key ids, statuses, and fingerprints
and receive affirmative confirmation before creating the source. It is admitted
for custom sources and, when the application release carries no valid official
pin, for the exact host-curated official prototype coordinate as a browse-only
identity. That official confirmation is not an application-release pin,
publisher authentication, release authentication, or package trust. Merely
contacting or rendering a response never trusts it. Remote discovery may later
confirm or disagree with the local pins; it cannot silently add, replace,
retire, or activate one. Key rotation is therefore an explicit local authority
change. The official recommendation may instead carry an out-of-band pin in
the application release.

An `official` kind is a host-curated presentation fact. It does not bypass URL,
key, protocol, egress, HTTP-authority, or metadata-validation rules. Placeholder
or otherwise acquisition-ineligible key material may be shown so the audited
prototype remains inspectable, but it must report `acquisition_ready = false`
and can never authorize package bytes.

### Official Recommendation Is Not An Implicit Source

The host may expose the exact official recommendation for
`https://registry.branespace.ai` to onboarding and System settings. Rendering
that recommendation performs no network request and appends no durable fact.
The first onboarding step asks the local operator to accept it, decline it, or
configure a custom source. Only an explicit command creates the durable source.

There is no hidden official fallback. If the operator declines, disables, or
deletes the official source, a missing or unavailable custom source never
causes Branespace to contact the official service. An application build that
does not carry a valid out-of-band official pin must present that limitation and
require the same visible probe-and-confirm ceremony before persisting the exact
official prototype identity. Any confirmed placeholder is explicitly
browsing-only and must never be described or consumed as an official release
pin.

ADR-130 admits one explicit development-mode presentation override. It uses a
canonical loopback origin and distinct non-official registry identity, fails
closed outside development mode, and still requires the ordinary probe and
confirmation ceremony. Production source text is not rewritten by CI to
simulate this distinction.

### Explicit, Bounded Registry Egress

Rendering the recommendation, listing sources, and replacing, disabling, or
deleting an existing source perform no egress. Creation is an explicit
network-causing command: immediately before persistence, the application
re-probes the exact operator-selected endpoint and requires its claimed registry
id and identity digest to match the exact candidate the operator confirmed.
Pre-creation discovery probes occur only for an explicitly supplied endpoint,
and catalog browsing occurs only for an exact enabled source, after an explicit
trusted local operation. A successful past probe is not permission for
background refresh, startup contact, speculative prefetch, or fallback to
another source.

The application protocol agent, not the browser or a plugin, owns network
access. A dedicated pre-creation probe accepts only one candidate base origin
and its explicit insecure-HTTP choice; the agent normalizes that origin and
derives the fixed discovery URL. Catalog browsing accepts only one durable
source identity, from which the agent derives the fixed catalog URL. It enforces
the companion's byte, item, time, scheme, origin, and redirect limits and
projects only bounded inert data. The Shell receives typed results and cannot
supply a fetch path, catalog URL, redirect target, proxy, credential, transport
downgrade, or local bearer to the remote service.

HTTPS is required by default. Plain HTTP is admitted only when the exact
custom source records `allow_insecure_http = true` through an explicit local
command. It is intended for operator-controlled LAN and private-network
deployments and must remain visibly insecure. Discovery cannot downgrade an
HTTPS source or widen its origin.

The first protocol is anonymous read-only registry access. A discovery
document that requires authentication cannot be added as a usable source in
this milestone. Private registries may be network-private anonymous endpoints.
Credential, client-certificate, OIDC, and enterprise trust-store support
requires a later secret-reference and transport-authority contract; credentials
must never be accepted in registry URLs or ordinary source settings.

Remote discovery and catalog content remain untrusted metadata. Registry names,
descriptions, categories, publisher claims, URLs, compatibility claims, trust
labels, manifests, digests, key lists, and capabilities confer no local
authority and execute no code. Unknown or malformed remote data cannot mutate
the durable source authority.

### Priority And Cross-Registry Conflicts

Priority orders source and result presentation only. It does not select trust,
resolve an install source, choose a publisher, suppress an error, or make a
lower-priority registry a fallback.

When one explicit view contains the same plugin id and version from multiple
registries, different manifest or artifact digests are a visible conflict.
Branespace must not choose the higher-priority record, treat the bytes as an
update, or merge the claims. Missing or invalid digest data cannot establish
byte identity. Every future acquisition must name one exact local source
identity and exact release coordinate regardless of priority.

### CLI, HTTP, Onboarding, And System Surfaces

Transport-neutral application services expose bounded recommendation,
create, full mutable replace, delete, list, get, discovery-probe, and catalog
query operations. CLI and authority-verified HTTP call those same operations.
Onboarding and System settings use a typed Shell bridge; they do not receive a
database, event store, generic fetch primitive, vault, raw Core bearer, or
arbitrary registry client.

ADR-040 is amended only to admit this dedicated source-management and explicit
egress family. HTTP authority rejects before body parsing, home access, durable
mutation, or remote contact. Network-causing reads require authority just as
commands do, are `no-store`, and name an exact current source identity. The
generic capability invocation endpoint and the four existing plugin lifecycle
HTTP commands remain unchanged.

After an ambiguous create, replace, or delete response, clients refetch durable
state rather than blindly retry a changed compare-and-swap. After ambiguous
network failure, clients report the outcome as unavailable or indeterminate;
they do not create source facts, change pins, or query another registry.

### Remote Acquisition Remains Unadmitted

This decision intentionally does not download a package, accept a release
descriptor as authority, extract an archive, materialize a registry release
into the inert local source catalog, record acquisition provenance, or invoke
the plugin lifecycle install command. A registry result is never reported as
`source_discovered` or `installed`.

A later cross-ADR amendment must fix the exact signed release and snapshot
semantics, key rotation and rollback resistance, package/manifest agreement,
streaming digest and size checks, hostile-archive extraction rules,
content-addressed local materialization, immutable provenance receipt, and
conflict behavior before remote acquisition becomes eligible. The resulting
verified bytes must first become an inert local source governed by ADR-007;
the existing ADR-008 lifecycle request shape remains an exact local catalog
identity rather than accepting URLs or marketplace claims.

ADR-117 and ADR-118 are not amended. A capability-contract package digest is
not a registry signature, and activation artifact staging is not a downloaded
package verifier.

### Availability And Recovery

Registry availability is never a startup, local source discovery, installed
plugin, activation, runtime loading, or local operation dependency. This
milestone persists source authority but no remote catalog truth or fallback
cache. A timeout, malformed response, identity mismatch, disabled source, or
outage produces a bounded source-scoped result and leaves durable state
unchanged.

The host performs no automatic retry or cross-source substitution. Local
operators may explicitly retry the exact operation. Deleting or disabling a
source cannot erase, disable, or reinterpret any local plugin release.

## Alternatives Considered

- **One global registry URL setting.** Rejected because it cannot represent
  multiple private and official sources, exact trust roots, conflicts, or
  independent disablement.
- **Contact and persist the official registry automatically on first launch.**
  Rejected because it violates local-first egress and makes decline or private
  configuration ineffective.
- **Automatically trust the registry id and keys returned by discovery.**
  Rejected because the endpoint would bootstrap its own authority without the
  explicit operator confirmation ceremony.
- **Let the browser fetch registry services directly.** Rejected because it
  creates an arbitrary network/SSRF and credential boundary outside Core,
  fragments protocol enforcement, and prevents CLI/HTTP parity.
- **Use source priority as conflict resolution.** Rejected because it hides
  same-coordinate byte disagreement and conflates presentation with trust.
- **Implement remote installation against the prototype package format now.**
  Rejected because its manifests, archives, hashes, and signatures do not
  satisfy current local source or supply-chain boundaries.
- **Store registry sources as ordinary plugin settings.** Rejected because a
  plugin must not own or mutate the authority from which plugins are explored.

## Consequences

Onboarding can begin with an honest, persistent registry-source choice, and
the same controls are available later in System settings, CLI, and HTTP. Users
can select official, LAN, and private-network services without a Core provider
whitelist or hidden public fallback.

The extra identity, pinning, egress, and conflict rules make source management
more explicit than a URL textbox. That cost is intentional: it preserves local
operator authority and creates a safe seam for a later acquisition protocol
without misrepresenting prototype storefront data as executable plugin source.

The runtime preflights numeric destinations and every currently resolved DNS
address, admitting global, private, and loopback registries while rejecting
unspecified, link-local, multicast, and reserved address classes. This is a
bounded validation layer, not network containment. The first transport resolves
DNS again when connecting and does not bind the screened address to the socket,
so Branespace does not claim DNS pinning, DNS-rebinding resistance, or complete
SSRF prevention for this milestone.
