# ADR-008: Plugin Domain Records, Dataset Authority Modes, and Host Presentations

Date: 2026-12-09

## Status

Accepted

Consolidates inert plugin-authored `domain_record_types` declarations, `core_local` canonical brane
CRUD and native relational field projections, dataset authority modes (`core_local`,
`external_provider`, `plugin_local_provider`), authority-watermarked semantic record ranking, and
inert host-rendered CRUD presentations. Cross-references refer to the consolidated `ADR-001`
through `ADR-020` decision corpus.

## Context

Plugins from arbitrary domains—CRM, research, issue tracking, inventory, or personal knowledge—need
durable structured records that participate in graph provenance, optimistic concurrency, spatial
semantic neighborhoods (`ADR-012`), agent tools (`ADR-014`), and sandboxed views (`ADR-019`)
without adding domain-specific schemas to Core or giving plugin code raw database mutation handles.
Some domains keep canonical records in the local instance database, whereas others wrap an
authoritative external system where mirroring remote datasets locally would violate data-custody
and synchronization guarantees. Plugins also need basic host-rendered CRUD forms without injecting
executable frontend code into the trusted Shell (`ADR-017`).

## Decision

### 1. Inert `domain_record_types` Manifest Declarations and Identity History

Plugins declare structured record types as inert JSON data under `domain_record_types` in
`plugin.json` using `branespace.closed_json_schema.v1` (`ADR-002`, `ADR-006`). Discovery and
activation execute no plugin Python. Across the activated catalog, Core admits at most `32` record
types and at most `1,048,576` UTF-8 bytes (`1 MiB`) of canonical declaration catalog. Each
`record_schema` (`<= 65,536` UTF-8 bytes) obeys closed contract-schema bounds (`depth <= 16`,
`<= 512` schema nodes, `<= 128` properties per object, rejecting secret-shaped property names;
`ADR-005`), and validated canonical envelopes `{"record_schema_id": ..., "value": document}` are
bounded to `65,536` UTF-8 bytes (`64 KiB`, instance depth `<= 16`, `<= 65,536` value nodes, Unicode
scalar strings without lone surrogates, and signed 64-bit integers without floats).

Every declared `record_type_id`, `record_schema_id`, `stable_brane_type`, `version_brane_type`,
`has_version_relation_type`, `version_content_relation_type`, `record_references[*].relation_type`,
`created_event_type`, `replaced_event_type`, and `tombstoned_event_type` must use valid lowercase
dotted identifiers, co-declare its graph and event types in the same `plugin.json`, remain unique
across all simultaneously activated plugins, and preserve immutable declaration-identity-to-digest
history across releases (`activation_declaration_identity_drift` fails closed).

### 2. `core_local` Canonical Graph Truth, Native Projections, and Explicit Preparation

When a record type operates in `core_local` authority mode (the implicit default when
`domain_record_authority` is omitted), canonical truth resides in the selected Core database
(`ADR-001`):

- **Lifecycle and optimistic CAS:** `create` mints one stable record brane (`stable_brane_type`,
  `revision = 1`) and one immutable version brane (`version_brane_type`), storing
  `canonical_json_bytes({"record_schema_id": ..., "value": document})` in
  `structured_content_objects` (keyed by unprefixed 64-hex SHA-256 `object_id`) and
  `structured_content_references`, with `24h` `command_idempotency` protection. `replace` requires
  exact `expected_revision`, mints a new immutable version brane (`revision + 1`), and advances
  `plugin_domain_record_current`. `tombstone` requires exact `expected_revision`, transitions
  `lifecycle_state` from `active` to `tombstoned` while **preserving `revision ==
  expected_revision` and retaining non-null `current_version_brane_id` and `content_object_id`**
  alongside historical version branes/objects for provenance, and forbids reactivation or
  `record_id` reuse. Every mutation checks `expected_authority` fail-closed (`409` on dataset
  drift).
- **Typed relations:** Each version commits 2-participant `has_version_relation_type` (`record` ->
  `version`) and `version_content_relation_type` (`version` -> `content` `OBJECT`). Same-plugin
  `record_references` (`<= 16`, never crossing authority modes) support (a) active stable targets
  (`version` -> `target_record`, requiring an active target under the same activated release) and
  (b) nested exact historical versions (`version` or 0-based `version[i]...` path of length `1..16`
  with `maxItems` -> `target_version`, valid even after target tombstoning). Every stable record
  brane commits a 3-participant `kernel.identity.owns_resource.v1` relation (`resource`, `owner`,
  `space`) projected in `resource_ownerships` (`ADR-004`).
- **Content-free events and corpus revision:** Lifecycle events under `source =
  "kernel.domain_records"` record only the closed 9-field identity envelope (zero record, display,
  or semantic prose) and advance `plugin_domain_record_corpus_revision` and
  `plugin_domain_record_corpus_events`.
- **Activation-time native field projections:** Scalar, nested-object, and bounded-array fields
  compile deterministically via `branespace.native_record_fields.v1` into adapter-managed native
  relational tables (`MAX_LAYOUT_TABLES = 128`, with foreign keys to Core's graph and explicit
  array position keys, inferring zero unique business keys) tracked by `plugin_record_field_layouts`,
  `plugin_record_field_objects`, `plugin_record_preparation_layouts`, and
  `plugin_record_schema_preparations` (plus `plugin_record_field_steps` on MySQL and Oracle; event
  source `kernel.storage.plugin_record_schema`). Native DDL runs exclusively during activation or
  supervised pre-activation maintenance (`ADR-001`, `ADR-006`, `ADR-018`); missing or corrupt native
  field projections fail closed with **zero raw-JSON fallback**.

### 3. Dataset Authority Modes, Zero-Mirror External Custody, and 1-to-1 `relevance_routes`

`domain_record_authority` (`selector_setting`, `default_mode`, `modes` `<= 8`; admitting at most one
local mode, requiring a local `default_mode`, and forbidding a settings-schema `default` on
`selector_setting`) admits three closed dataset authority modes stewarded by inert
`ai.branespace.core.domain_records`:

1. **`core_local`:** Local canonical graph custody (§2), fixing `settings_revision = null` in
   `branespace.domain_record_authority_coordinate.v1` so ordinary setting edits do not perturb
   local dataset identity.
2. **`external_provider`:** Capability `domain.records.external_authority`
   (`domain.records.external_authority.v1`, fixed `HIGH` risk, `data_egress.class =
   "user_owned_remote"`, scope `domain.records.external_authority_scope.v1`) over the closed
   7-operation surface `create`, `replace`, `tombstone`, `read`, `query` (`limit` `1..50`, raw
   cursor `<= 4,096` bytes HMAC-sealed by Core), `semantic_snapshot` (`1..257` items), and
   `inspect_action` (`{schema_version, operation, action_id, request_digest}`). Responses are
   scanned against revealed connection secrets (`ADR-005`). Selecting `external_provider` **never**
   mirrors remote records into Core tables or `command_idempotency` and **never** uploads or deletes
   inactive `core_local` data. Uncertain remote writes return HTTP `503` with stateless recovery
   coordinates, perform zero local revision synthesis or automatic retry, and reconcile solely via
   `inspect_action` (`completed | failed | missing | pending`).
3. **`plugin_local_provider`:** Capability `domain.records.plugin_local_authority`
   (`domain.records.plugin_local_authority.v1`, fixed `HIGH` risk, `provider_class =
   "local_runtime"`, `data_egress.class = "local_process"`, `connection_type_id = null`, scope
   `domain.records.plugin_local_authority_scope.v1`) for same-host logical-isolation datasets inside
   the single selected database (`ADR-001`, no separate plugin SQLite file). In `0.1.0`, manifest
   declarations, contract/scope digests, and `relevance_routes` validation are active, while runtime
   handler registration and dataset selection fail closed.

Switching active authority mode, bound connection, or coordinate settings requires an explicit
operator dataset-switch consent ceremony (`ADR-004`, `ADR-005`), and cross-release upgrades altering
record/authority declarations require explicit settings release review (`settings_release_matches`).

Declared `relevance_routes` must map **every declared authority mode exactly once** to a single
`RelevanceRouteKind` (`not_participating | host_local_projection | authority_local_provider`;
`ADR-012`): `core_local` admits `{not_participating, host_local_projection}`;
`plugin_local_provider` admits all three (connectionless, with distinct relevance `provider_id`);
and **`external_provider` admits `{not_participating, authority_local_provider}` only
(`host_local_projection` is strictly forbidden, preserving zero local mirror)**.

### 4. Same-Plugin Runtime Service Facade (`domain.records.service.v1`)

Activated plugin tool handlers (`ADR-014`) may opt into host-mediated same-plugin record access via
`DomainRecordServiceV1` (`domain.records.service.v1`), scoped strictly to the calling plugin's own
`declaring_plugin_id` over six operations (`describe`, `query`, `read`, `create`, `replace`,
`tombstone`; `70 KiB` request, `4 MiB` response, `1,024`-byte cursor; `semantic_snapshot` and
`inspect_action` excluded). Mutating tools require `non_idempotent_write` effect floor and `HIGH`
risk floor; tools over `external_provider` datasets require `HIGH` risk and matching egress floor;
and mutating calls use deterministic invocation-derived idempotency (`invocation_id` for the first
mutation and `uuid5(UUID(invocation_id), f"domain.records.service.v1:{n}")` for `n >= 2`),
preserving `outcome_unknown` without retry.

### 5. Bounded Semantic Projection, Composite Watermarks, and Inert Host Presentations

- **Semantic and display selectors:** Required `semantic_fields` (`0..16` unique top-level or RFC
  6901 JSON Pointer string selectors) extract normalized lines (replacing ordinary line breaks and
  tabs with ASCII spaces in summary/semantic projections while keeping labels strict) into
  internal-only `semantic_text` (never returned publicly, **rejecting** records whose projected
  `semantic_text` exceeds `2,048` UTF-8 bytes rather than truncating). `display` (`label_field`,
  `summary_fields` of `0..8` selectors) bounds `label + summary <= 4,096` UTF-8 bytes and truncates
  public neighborhood responses to `160` and `512` Unicode scalar values.
- **Authority-watermarked ranking:** `spatial.semantic_record_neighborhood.rank` (`.v1`
  `max_neighbors` `1..24`, default `12`; paged `.v2` `max_results` `1..256`, `page_size` `1..24`;
  steward `ai.branespace.core.spatial_semantics`, `LOW` risk) ranks `<= 256` candidates (`<= 512
  KiB`) against `focus_items` (`1..16`, `<= 64 KiB`; free-form `query_text` and 3D coordinates are
  absent from the contract, and spatial proximity never injects records into model/agent context),
  returning integer `score_micros` in `0..1_000_000`. Mixed-authority snapshots succeed
  all-or-nothing and commit `branespace.domain_record_corpus_watermark.v1` over sorted
  `{authority_coordinate_digest, corpus_revision}` pairs (encoding `core_local` store revision `+ 1`
  as a positive integer) so mid-read drift fails closed (`ADR-012`).
- **Inert host presentations:** Optional `domain_record_presentations` (`<= 128` per manifest,
  `<= 32` fields per form) admit four closed operations (`create`, `read`, `update`, `delete`) and
  eight closed top-level controls (`text`, `email`, `tel`, `multiline_text`, `select`, `tags`,
  `integer` within `[-(2**53)+1, 2**53-1]`, and `record_reference` coupled to a declared reference),
  enforcing required-field completeness on `create`/`update`, carrying zero scripts/HTML/URLs/links,
  and submitting solely through trusted Shell host commands (`ADR-017`, `ADR-019`).

### 6. Digest Canonicalizers and `0.1.0` Multi-Tenant Scope vs. Enterprise Cloud Seams

- **Digest split:** `structured_content_objects` `object_id` (unprefixed 64-hex) and declaration,
  authority-coordinate, and corpus-watermark digests (`sha256:<64hex>`) hash
  `branespace.canonical_json.v1` bytes (`ADR-002`), whereas
  `domain.records.external_authority_scope.v1` and `domain.records.plugin_local_authority_scope.v1`
  use `scoped_authority_scope_digest` (sorted ASCII `json.dumps` with `sha256:`; `ADR-004`).
- **`0.1.0` deployment scope and future cloud seams:** Although `core_local` record branes write
  `owns_resource.v1` and storage adapters filter reads, writes, and references by `PrincipalScope`,
  live `0.1.0` domain-record CRUD and authority-switch ceremonies are **`local.http`-only** bound to
  `local.node.operator` (zero `local.cli`, `managed.http`, or `remote.channel` CRUD/authority
  surfaces), while `plugin_domain_record_corpus_revision`, plugin settings, connections, grants,
  schema preparations, and `external_provider` datasets are instance-global. Extending domain
  records to multi-user managed cloud deployments requires per-principal surface admission, corpus
  watermarks, and connection scoping over the existing `owns_resource.v1` seam.

## Consequences

Plugins author revisioned domain schemas, zero-mirror remote dataset adapters, spatial record
neighborhoods, and native host CRUD forms without domain branches in Core or untrusted frontend
code in the Shell, preserving 5-engine schema preparation and fail-closed authority boundaries.
