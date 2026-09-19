# ADR-007: Plugin Source Catalog Is Inert

Date: 2026-06-12

## Status

Accepted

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
roots. Roots and records are ordered deterministically; invalid manifests are
bounded errors, and duplicate canonical plugin IDs are conflicts rather than
implicit winners.

Discovery performs no installation, enablement, activation, migration,
runtime import, provider registration, setting validation, projection start,
stream opening, or permission mutation. `entrypoints: {}` is valid source data;
later lifecycle phases decide whether an admitted contract needs executable
entrypoints.

Manifest classification fields such as `type`, facets, or categories are
non-authoritative catalog hints. They confer no trust, authority, routing,
binding, lifecycle state, or invokability.

Filesystem traversal belongs to application composition. The kernel may define
manifest values and validation rules, but it does not infer source roots or
scan directories.

## Consequences

Declared capabilities and other contract families can be inspected safely
before they are operational. Status surfaces report source records only for
the roots composition explicitly supplied and must not turn a read into plugin
execution or local-node mutation.
