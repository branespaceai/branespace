# ADR-007: Plugin Source Catalog Is Inert

Date: 2026-06-12

## Status

Accepted

In-place amendment on 2026-11-11: a version 2 catalog sidecar may name one
optional static preview image inside the plugin directory. Inventory inspection
never opens, inspects or hashes it. A host-owned read bound to one inspected
source and descriptor validates it and serves it to trusted Shell code. Catalog
prose and preview declarations introduce no new executable identity or
authority; existing manifest, declared runtime-resource and signed-package
integrity rules continue to apply to all included bytes.

Amended by ADR-176 on 2026-10-13 to admit authenticated, privately custodied
registry packages as inert sources. Explicit discovery and lifecycle authority
remain unchanged; first-party sources may share an owner-maintained monorepo.

Clarification on 2026-09-24: optional source-owned catalog prose is inert
presentation metadata, separate from executable manifest and release identity.

In-place amendment on 2026-09-19: source catalogs may use one directory level
to group related plugins while retaining the same explicitly supplied root.
Flat catalogs remain valid; discovery is still inert and bounded.

Amended by ADR-165 on 2026-09-09 for plugin-declared skill resources and the
optional Run-bound skill-reading context. It adds no effect authority or generic
provider invoker; existing public execution packages retain their bytes.

Amended by ADR-130 on 2026-08-21: the Core repository's top-level
`plugins/` catalog contains only Core contract-steward manifests; concrete
first-party implementations use independent repositories, and conformance-only
plugins use an explicitly supplied test-fixture catalog.

Amended by ADR-160 on 2026-09-09: inert connection-authorization declarations
are bounded manifest data. Discovery does not publish their catalog records;
that requires host validation and successful exact activation.

## Context

A filesystem may contain plugin source without the local node trusting,
installing, enabling, activating, or executing it. Source presence must never
be mistaken for operational state.

## Decision

Top-level `plugins/` is a repo-local source catalog, not a Python package. It
must not contain `plugins/__init__.py`, and branespace source must not import
`plugins` or `plugins.*`.

ADR-130 governs repository membership. The Core catalog contains only inert
Core contract stewards. Concrete providers and integrations are independently
versioned sources, while test probes are fixtures outside the product catalog.
This custody rule does not make any discovered manifest trusted or active.

Discovery reads `root/*/plugin.json` strictly as data from explicitly supplied
roots. A regular, non-symlink child directory without a `plugin.json` entry may
also group plugins at `root/*/*/plugin.json`. Discovery stops at either depth
when a `plugin.json` entry is present, including an invalid manifest or broken
manifest symlink; it never descends inside a plugin or beyond that one grouping
level. A symlinked group must instead be supplied explicitly as a source root.
Every resolved manifest must remain inside its explicit root before it is read.
Roots and records are ordered deterministically; invalid manifests are bounded
errors, and duplicate canonical plugin IDs are conflicts rather than implicit
winners. Group names confer no identity, authority, or lifecycle state.

Discovery performs no installation, enablement, activation, migration,
runtime import, provider registration, setting validation, projection start,
stream opening, or permission mutation. `entrypoints: {}` is valid source data;
later lifecycle phases decide whether an admitted contract needs executable
entrypoints.

Manifest classification fields such as `type`, facets, or categories are
non-authoritative catalog hints. They confer no trust, authority, routing,
binding, lifecycle state, or invokability.

An already discovered source may supply optional bounded publisher prose in
`catalog.json` beside its manifest, or in its existing `registry` directory if
the root file is absent. A present root file takes precedence even when invalid.
Version 1 holds only the prose fields; version 2 may also name one optional
preview: alternative text and a canonical relative path inside the plugin
directory that contains the discovered manifest. Unknown top-level keys, or
duplicate keys at any depth, reject the whole sidecar. A malformed preview
descriptor, including unknown keys within that descriptor, invalidates only the
preview and does not hide otherwise valid prose. Application inspection and
explicit Registry development preparation may read only these exact sidecar
files as data; neither may follow a sidecar or registry directory symlink or
search other roots. Inventory inspection never opens, inspects or hashes a
preview file. A host-owned read for one already discovered source, bound to the
source and descriptor last inspected, may read the named preview without
following a symlink at any path component, opening a non-regular file or
reading past fixed bounds, and serves it only as a bounded static PNG, JPEG or
WebP image validated from its bytes. The Shell renders prose as text and a
preview only as an image, apart from authoritative lifecycle facts; a preview is
never executable and never a plugin view artifact. Missing or malformed prose
or previews do not invalidate an otherwise valid source. Catalog prose and
preview declarations introduce no new executable identity or authority, and
editing them alone changes no activation, settings binding or permission.
Existing manifest, declared runtime-resource and signed-package integrity rules
continue to apply to all included bytes: a `catalog.json` included in a signed
package remains covered by that package's integrity and immutable release
rules, and preview bytes within declared runtime resources or a signed package
remain covered by those resources' existing integrity and identity rules. This
amendment adds no standalone preview packaging and no remote registry preview
protocol. Plugin repositories own their explanations and images; Core contains
no implementation-specific description or image map.

Filesystem traversal belongs to application composition. The kernel may define
manifest values and validation rules, but it does not infer source roots or
scan directories.

## Consequences

Declared capabilities and other contract families can be inspected safely
before they are operational. Status surfaces report source records only for
the roots composition explicitly supplied and must not turn a read into plugin
execution or local-node mutation.
