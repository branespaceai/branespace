# ADR-152: Inert Plugin Domain-Record Presentation Boundary

Date: 2026-08-29

## Status

Accepted

Accepted on 2026-08-29 after the owner required plugins from unpredictable
domains to supply their own bounded CRUD interaction semantics without making
Core or the Shell know any domain vocabulary and without loading plugin-authored
frontend code.

Amended by ADR-153 on 2026-08-29. An installed plugin's separately declared
sandboxed view may request these same-manifest host presentations through a
closed bridge. The declaration and renderer here remain inert and host-owned;
the iframe supplies no values, action id, direct mutation, or tombstone
confirmation.

ADR-153's owner-approved 2026-09-25 v3 amendment separately permits bound-record
draft proposals followed by trusted host review. Its `propose_update` path does
not require this ADR's presentation declaration and does not change the inert
renderer, the existing `present_*` methods, or canonical CRUD semantics. Only
that new path may receive proposed values from a frame; target authority,
schema/revision validation, action identity and approval remain host-owned.

Amended in place on 2026-08-31 after ADR-150's bounded same-manifest record
references and one bounded integer field required the existing fixed host
renderer to represent those two generic schema shapes. The old rule admitted
six control kinds; the amended rule also admits `integer` and
`record_reference` under the exact schema and reference constraints below. It
adds no domain vocabulary, inferred field meaning, plugin code, private-store
access, or mutation authority.

Amends: ADR-064, ADR-149

Builds on ADR-004, ADR-006, ADR-013, ADR-016, ADR-023, ADR-040, ADR-117,
ADR-118, ADR-130, ADR-150, and ADR-151.

## Context

ADR-150 admits generic, plugin-authored domain-record declarations and one
host-owned canonical stable/version-brane substrate. ADR-151 admits bounded
semantic particles for those records while explicitly excluding interactive
record presentations. ADR-149 permits only audited, compile-time bundled
manager code and explicitly defers a public frontend manifest family.

Bundling one manager for every future domain would move domain names, fields,
validation, and release cadence into the Shell. Loading a plugin's JavaScript,
HTML, CSS, URL, or same-realm component would instead create an executable
supply-chain and browser-authority boundary that Branespace has not admitted.
A fixed host renderer over inert declarations is materially different from
both choices.

The architecture admission gate is met. A plugin-authored record source, the
activated Core catalog, the generic HTTP record commands, the trusted Shell
renderer, and the spatial surface are concrete consumers. The declaration
crosses lifecycle, schema, command, and browser trust boundaries. Executable
frontend code, compile-time domain modules, and inert host-rendered
presentations have materially different security and coupling consequences.
The generic form is required now to preserve the invariant that neither Core
nor the Shell learns the first plugin's domain vocabulary.

## Decision

Branespace admits one optional inert manifest family named
`domain_record_presentations`. A declaration describes how the trusted Shell
may render one ADR-150 record operation. It is source data, not executable UI,
authority, a route, or a provider handler.

Every declaration contains only:

- one plugin-local versioned declaration id;
- one exact `domain_record_types` id declared by the same manifest;
- exactly one operation from `create`, `read`, `update`, or `delete`;
- bounded plain-text title and description;
- for create, read, and update, an ordered bounded list of top-level record
  field names, bounded plain-text labels, and one control kind from `text`,
  `email`, `tel`, `multiline_text`, `select`, `tags`, `integer`, or
  `record_reference`; and
- for create, update, and delete, bounded plain-text action copy, with an
  additional bounded plain-text confirmation message for delete.

Version one admits only top-level fields. It contains no expression language,
template substitution, conditional visibility, computed value, arbitrary
validation rule, JSON Pointer traversal, formatter, icon URL, color, style,
layout coordinate, event handler, or extension payload.

Each manifest may declare at most 128 presentations. One record type may have
at most one declaration for each operation. Duplicate ids, duplicate
operation/type pairs, repeated fields, unknown members, unsupported controls,
or excessive text fail source validation.

### Activation And Catalog Validation

Activation resolves each presentation only against a record type in the same
exact manifest. Create and update fields must exist in the record schema and
must not contradict its required members or value shape. Read fields must also
exist. `select` is valid only for a bounded string enum; `tags` only for a
bounded array of bounded strings; `text`, `email`, `tel`, and
`multiline_text` only for bounded strings; and `integer` only for an integer
schema with explicit JavaScript-safe minimum and maximum bounds.
`record_reference` is valid only for a bounded string field named by one exact
ADR-150 `record_references` declaration, and every such declared reference
field rendered in a presentation must use that control. The renderer resolves
choices by an explicit bounded query of the declared same-manifest target type;
it neither infers a target from the field name nor performs an implicit join.
Control names are presentation hints, not extra validators: the ADR-150 closed
record schema and active-target validation remain authoritative.

An activated presentation is current only with the exact plugin id, record
type id, presentation id, manifest digest, and lifecycle generation that were
cross-validated together. Source discovery, installation, enablement, or a
declaration by itself registers no menu item, particle, dialog, command, route,
or permission.

Core exposes one bounded, no-store, read-only domain-record-type catalog. Each
item joins an exact current record type with its same-manifest current
presentations. The Shell never joins independently fetched record and
presentation catalogs. Missing, drifting, malformed, disabled, or superseded
declarations are omitted or make the exact catalog request unavailable; Core
does not guess a form from field names or serialize an unknown schema for the
browser to interpret.

### Host-Owned Rendering And Intents

The trusted Shell owns the renderer, DOM, design tokens, theme contrast,
accessibility semantics, focus and keyboard behavior, loading and error state,
dialog chrome, value collection, destructive confirmation, and safe-mode
unloading. It renders only the closed controls above and escapes every
plugin-authored string as text. Integer input is collected only as a safe whole
number inside the declaration's explicit range. A record-reference selector
contains only bounded current display projections from the exact declared
target type and submits the selected canonical record UUID; it exposes no
target document or cross-type result expansion.

The spatial surface may expose create as a generic domain-record affordance and
read, update, and delete from the inspector for an exact ADR-151 target. The
equivalent operations remain keyboard accessible. A missing declared operation
has no inferred button or fallback form.

Submitting a rendered component produces one typed host intent containing only
the exact catalog identity, operation, record identity and expected revision
when applicable, and schema-shaped values. The Shell calls the dedicated
ADR-150 application facade; the declaration never receives a bearer, generic
HTTP client, route string, capability invoker, plugin runtime object, database
handle, object handle, secret, connection, callback, or opaque payload.

Core re-resolves the exact current declaration and record type, verifies local
HTTP authority before state access, validates the closed command envelope and
record schema, and applies ADR-150's idempotency, revision, lifecycle, and
uncertain-outcome rules. A browser-rendered declaration is not mutation
authority. Delete means ADR-150 logical tombstone only; presentation copy may
not claim physical or forensic erasure.

### Explicit Exclusions

This decision admits no plugin-authored JavaScript, TypeScript, WebAssembly,
HTML, CSS, Markdown, iframe, remote URL, package, asset, custom element,
same-realm code, sandbox protocol, dynamic import, generic frontend registry,
or marketplace UI. It admits no arbitrary CRUD engine over tables or plugin
private databases, no opaque `plugin_id + payload` dispatcher, no cross-plugin
presentation reference, no model or Agent context, and no data egress.

ADR-149's compile-time `bundled-trusted` managers remain the only boundary for
manager-specific executable Shell code. A domain-record presentation is an
inert host-rendered description and cannot obtain that trust class.

## Alternatives Considered

- **Bundle a domain-specific Shell module.** Rejected because it makes the
  Shell know one plugin's fields and requires a Shell release for every domain.
- **Load frontend code from installed plugins.** Rejected because acquisition,
  integrity, isolation, CSP, messaging, permissions, compatibility, and
  lifecycle semantics are not defined.
- **Infer CRUD forms from arbitrary JSON Schema.** Rejected because it creates
  unpredictable interaction and validation semantics and encourages unsupported
  schemas to become executable browser behavior.
- **Give a component generic transport or capability access.** Rejected because
  it would bypass exact application commands and turn presentation into ambient
  authority.
- **Add the first domain's names to Core or the Shell.** Rejected because domain
  meaning belongs solely to the plugin declaration.

## Consequences

Any activated plugin can describe bounded CRUD interactions for its own
ADR-150 records without teaching Core or the Shell its domain. The first plugin
can therefore contribute four real spatial interactions while the host retains
canonical persistence, authority, accessibility, theme, and lifecycle control.

The cost is one new closed manifest family, strict same-manifest activation
cross-validation, one joined catalog projection, a small fixed control
vocabulary, and generic host forms. Nested fields, computed UI, custom layouts,
plugin-supplied visuals, executable extensions, private-database managers,
record-to-Agent context, and remote or sandboxed application surfaces remain
separate decisions.
