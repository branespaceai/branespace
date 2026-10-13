# ADR-130: First-Party Plugin Repository Ownership And Explicit Development Workspace

Date: 2026-08-21

## Status

Accepted

Amended by ADR-176 on 2026-10-13 to permit the official owner-maintained
plugin monorepo with independently versioned plugin subpaths and to admit
authenticated publication and acquisition beyond this local development mode.

Accepted on 2026-08-21 after the owner required concrete first-party plugins
to leave the Core repository and required CLI, HTTP, and Web onboarding to
share transport-neutral application behavior.

Amends: ADR-007, ADR-129

Builds on ADR-004, ADR-008, ADR-040, ADR-064, ADR-117, and ADR-118.

## Context

The Core repository's top-level `plugins/` catalog accumulated three different
kinds of source: stable Core contract stewards, concrete model and integration
providers, and conformance-only probes. That made a Core checkout appear to own
and ship implementations whose releases, tests, compatibility, and publication
lifecycles should evolve independently. It also made isolated Core tests and
release tooling depend on an accidental source layout.

The registry and first-run experience add a second pressure. Developers need a
repeatable local workspace containing Core, selected plugin repositories, the
Cloudflare Worker registry, local D1 state, HTTP, CLI, and the Web Shell. A
convenient implicit sibling-directory scan or automatic network fetch would,
however, make process startup contact remote services and make unpinned working
tree layout part of plugin authority.

Onboarding itself has a bootstrap cycle. It must be available before a registry
is selected and before any ordinary plugin is acquired, installed, enabled, or
activated. Treating it as an ordinary lifecycle plugin would require the user
to complete plugin lifecycle before the component that guides that lifecycle
can run.

The architecture admission gate is met. Core, official providers, test probes,
the registry development environment, CLI, HTTP, and the Web Shell are concrete
consumers. Repository ownership and startup source composition are durable
package and trust-boundary choices. Keeping every first-party source in Core,
using Git submodules, silently scanning a workspace, and using independently
versioned repositories have materially different consequences. No current ADR
assigns first-party source-repository custody.

## Decision

### Core Owns Stewards, Not Concrete Providers

The Core repository's top-level `plugins/` directory contains only inert
manifests for contracts that Core must steward so a blank node can name and
inspect its stable substrate vocabulary. A Core-steward manifest may define
shared contract meaning, but it contains no concrete external-service,
model-provider, channel, search, memory-strategy, agent-engine, computer,
device, or application implementation.

Concrete first-party plugins live in independently versioned source
repositories. This includes executable providers as well as manifest-only
provider candidates. Independent custody applies even when Branespace publishes
the plugin, recommends it during onboarding, or qualifies it in one release.
First-party status does not turn concrete behavior into Core.

One repository normally owns one independently released plugin. A coherent
platform family may share a repository only when it has one release process and
explicitly distinct manifests; a directory umbrella is not itself a release
coordinate. Each production release, registry listing, or compatibility lock
names an exact repository and immutable Git coordinate rather than relying on
the developer's sibling path.

### Conformance Sources Are Not Product Catalog Entries

Probe, caller, deliberately broken, and other test-only plugins live under an
explicit test-fixture catalog. Tests must supply that root deliberately. Those
fixtures are never part of the default product catalog, registry seed,
onboarding recommendation, or release bundle.

Core integration tests may retain bounded interoperability snapshots of an
external plugin release when isolation requires them. Such a snapshot is
clearly named as a test fixture, is not the plugin's source authority, and
cannot be published or bundled as the live plugin. Provider implementation and
provider-owned conformance tests belong in the provider repository.

### Onboarding Is Irreducible Host Behavior

The first-run onboarding contribution remains always-available host behavior:
a transport-neutral application service with CLI and authority-verified HTTP
consumers, presented by trusted Shell chrome. It is not an ordinary plugin
lifecycle record and does not need registry, source, install, enable,
activation, or runtime-loaded state in order to appear.

The application service owns curated provider-family meaning, plan validation,
required plugin coordinates, connection preparation, and independent inference
and embedding preset compilation. CLI and HTTP adapters supply their fixed
origins and presentation-specific secret input, but do not reimplement those
rules. The Web Shell remains a client of the HTTP adapter and cannot become a
second onboarding authority.

Onboarding may reconcile a sequence of existing exact application commands.
It does not claim cross-command atomicity. It reports completed steps, stops on
an uncertain outcome, refetches authoritative state, and never automatically
replays a command that may already have produced an effect.

### Development Workspace Is Explicit And Rebuildable

A developer composes one node from explicit plugin source roots. Core never
implicitly scans the parent of its checkout, a conventional sibling directory,
Git configuration, editor workspace state, or the registry's cache. Moving or
adding a sibling repository therefore cannot silently change plugin discovery.

The local registry development flow is an explicit command:

```text
exact development source manifest
-> explicit fetch or existing checkout at an exact Git coordinate
-> Core manifest validation
-> deterministic development listing/package projection
-> local D1/R2-compatible state
-> explicit Core source roots for lifecycle and onboarding
```

Running Core, the Web Shell, or the registry does not fetch plugin repositories
as a startup side effect. A seed command may fetch only entries selected in a
bounded development lock and must record the exact resolved coordinates. Its
cache and local D1 rows are disposable projections, not source or release
truth. An uncommitted working tree may be used only through an explicit
development-source option that labels the result non-publishable.

Wrangler's local D1 database and object storage are the supported registry
development substrates. Local migrations and seed state use a dedicated
persistent directory and never target production without an explicit remote
command. Manual SQL remains an emergency R&D operator path, not the mature
publication contract.

### Development Recommendation Does Not Impersonate Production

The application release retains `https://registry.branespace.ai` and
`ai.branespace.registry.official` as its production recommendation. CI does
not rewrite source text to change that identity.

An explicit development-mode setting may replace the presented recommendation
for one process with a canonical loopback registry origin and a distinct
non-official registry id. It is host composition, not durable source truth,
and performs no contact by itself. Supplying development settings outside
explicit development mode fails closed. A localhost service must not claim the
official production registry identity merely for convenience.

The operator still probes, confirms, and creates a durable registry source
under ADR-129. Development recommendation never bypasses URL normalization,
insecure-HTTP acknowledgement, key confirmation, or source creation.

### Publication Is A Separate Ceremony

The mature registry publication input is one immutable candidate containing an
exact source coordinate, exact Core `plugin.json`, registry listing metadata,
package bytes and size, manifest and package digests, compatibility claims,
and required signatures. Preparation validates locally and creates a reviewable
publication bundle. Promotion to visible/current release state is an
authenticated, audited compare-and-swap after validation and moderation; it is
not an unauthenticated SQL or browser form.

Local development may import an unsigned, explicitly non-publishable candidate
for browsing. Production publication, registry signing, key rotation,
quarantine, yank, rollback, and Core acquisition remain gated by the later
signed-package amendment required by ADR-129. This ADR does not reinterpret the
current prototype archives or placeholder signatures as install authority.

## Consequences

Core becomes smaller and its source catalog tells the truth about ownership.
Concrete plugins can release, test, and publish independently while Core keeps
stable contract stewardship and isolated conformance fixtures.

Developers gain a reproducible local Registry + D1 + Core + Shell workflow
without ambient network access or implicit filesystem discovery. The explicit
roots and development lock are more verbose than scanning siblings, but they
make every participating source inspectable.

Onboarding remains available on a blank node and gains CLI/Web parity through
one application boundary. Registry browsing and local-source onboarding can be
developed now; remote package acquisition remains closed until exact packages,
signatures, provenance, and hostile-archive materialization are admitted and
implemented end to end.
