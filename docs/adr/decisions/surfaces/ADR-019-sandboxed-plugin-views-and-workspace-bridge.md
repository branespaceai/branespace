# ADR-019: Sandboxed Plugin Application Views and Host-Mediated Workspace Bridge

Date: 2026-12-09

## Status

Accepted

Consolidates inert `view_types` manifest declarations (`bridge_version` `1..7` across `workspace`,
`system.module`, and `contextual` placements), per-instance pre-execution release consent,
dual-verified content-addressed `runtime_artifacts` bundle delivery, opaque-origin `<iframe
sandbox="allow-scripts">` authority reduction, two-stage `MessagePort` transport, host-reviewed
record/operation/file bridges, contextual tool-result and file-version previews, and live-document
Workspace Applications (`app.describe` / `app.propose`). Cross-references refer to the consolidated
`ADR-001` through `ADR-020` decision corpus.

## Context

Plugins need rich custom views, contextual inspectors, 3D/media file previews, and interactive
document workspace applications inside the Web Shell (`ADR-017`). Loading installed plugin
JavaScript into the trusted Shell realm (`bundled-trusted`) would expose bearer tokens, WebCrypto
browser-binding keys, DOM state, and arbitrary `/api/v1/*` routes, while executing workspace view
code without per-instance human release consent or allowing iframes to commit unreviewed writes or
silent agent document mutations would bypass human consent and effect custody.

## Decision

### 1. Inert `view_types` Declarations (`v1..v7`) and Dual-Verified Bundle Custody

- **Closed manifest grammar (`view_types`):** Plugins declare up to `16` views under `view_types` in
  `plugin.json` (`<= 512` views and `<= 8 MiB` across the activated catalog; `ADR-006`), each
  requiring versioned `view_type_id` (`*.v[1-9][0-9]*`), NFC `title` (`1..128` bytes), `description`
  (`1..1,024` bytes), `script_path`, and `record_access` (`<= 8` items; `style_path` omitted rather
  than `null`; `subject_access` forbidden outside `v3` and `v7`, even as `[]`; immutable `(plugin_id,
  view_type_id) -> declaration_digest` history across releases; view-only plugins admit
  `entrypoints: {}`). Seven closed `bridge_version` tiers (`1..7`) map to three placements
  (`workspace`, `system.module`, `contextual`):
  1. **`v1` (`branespace.sandbox_view.bridge.v1`, `workspace`):** `record_access` (`query`, `read`,
     `present_create`, `present_update`, `present_delete`); omits `bridge_version`, `placement`,
     `subject_access`, and `operation_access` keys so `v1` digests stay immutable.
  2. **`v2` (`workspace | system.module`):** Adds `operation_access` (`<= 16` same-plugin
     `capabilities.provides` contracts with `provider_id` prefixed `f"{plugin_id}."`).
  3. **`v3` (`contextual`):** Bound domain-record inspector/editor (`subject_access` `1..8`
     `domain_record` types matching `record_access` `read` + optional `propose_update`, plus
     optional `operation_access`).
  4. **`v4` (`contextual`):** Completed tool-result renderer (`tool_result_access` naming one
     same-plugin `response_field`; empty `record_access` and `operation_access`, omitting
     `subject_access`).
  5. **`v5` (`workspace` application):** Retains `v2` access and adds `file_access` (subset of
     `open | save | export`), `worker_access` (`bool`), and `resources` (`0..32` `{resource_id,
     path, kind: "worker" | "data"}`).
  6. **`v6` (`workspace` live-document application):** Retains `v5` access and requires
     `agent_access: {describe, propose}` naming two distinct same-manifest contract packages.
  7. **`v7` (`contextual` file preview):** Exactly `1` `file_version` subject (`media_type`, `1..8`
     dotted `extensions`, printable-ASCII `magic` `1..64` bytes, `max_bytes <= 16 MiB`; empty
     `record_access` and `operation_access`).
- **Self-contained, dual-verified `runtime_artifacts`:** Installed plugins **never** enter the
  `bundled-trusted` Shell module loader. Assets stage no-follow under
  `<app_home>/runtime_artifacts/<sha256_hex>` (`<= 4 MiB` `script_path` on `v1..v4, v7`; `<= 16 MiB`
  `script_path` and `worker`/`data` resources on `v5, v6`; `<= 1 MiB` self-contained CSS
  `style_path` forbidding `@import` and non-`data:`/`#` `url(...)`; classic JS forbidding ES
  `import`/`export`, `importScripts`, `require`, and `sourceMappingURL`; `ADR-006`). Core
  re-verifies the staged tree before and after every `POST /api/v1/plugin-view-assets/read`
  (`Cache-Control: no-store`), and the Shell re-verifies exact byte length and WebCrypto `SHA-256`
  before installation.

### 2. Per-Instance Release Consent, Opaque-Origin `<iframe sandbox="allow-scripts">`, and `MessagePort`

- **Mandatory per-instance memory-only pre-execution release consent (`v1, v2, v5, v6`):** Every
  `workspace` and `system.module` view (`PluginWorkspaceViewPane`, `PluginModuleViewDialog`) starts
  in `state = "consent"`, displaying its declared data/operation/file access and installed release
  coordinates, and **fetches or evaluates zero plugin bytes until explicit human `"Authorize and
  open"` consent** for that exact mount and release (plugin installation, activation, picker
  selection, or prior mounts **never** imply consent, and authorization ends on close, page refresh,
  authority loss, or release drift).
- **Single-token sandbox, host HTML split, and honest non-containment boundary:** Every plugin frame
  mounts with exact `sandbox="allow-scripts"` and `referrerPolicy="no-referrer"` (**forbidding**
  `allow-same-origin`, `allow-top-navigation*`, `allow-popups*`, `allow-forms`, `allow-downloads`,
  and `allow-modals`) in a unique opaque `"null"` origin with `connect-src 'none'` (`worker-src
  blob:` only when `worker_access = true`). `/plugin-view-host.html` (`v1..v4, v7`) runs an inline
  bootstrap script (`worker-src 'none'`), whereas `/plugin-app-host.html` and
  `/plugin-worker-app-host.html` (`v5, v6`) load SRI-pinned `/plugin-app-bootstrap.js` and inject a
  tightening `<meta>` CSP retiring its initial script hash before evaluating plugin code. The iframe
  receives **zero** access to Shell DOM, `localStorage`, `indexedDB`, cookies, `/api/*` routes,
  bearer tokens, or ECDSA/presenter keys (`ADR-017`), but **is an authority-reduction boundary—never
  a confidentiality or availability boundary** once data is released to untrusted code (which could
  self-navigate to a data-encoding URL before second-`load` teardown or freeze its shared main
  thread).
- **Two-stage handshake and rate/size bounds:** Within a `5,000ms` handshake deadline (any second
  `load` or navigation tears down the frame immediately), `branespace.sandbox_view.host.v1` verifies
  a 24-byte CSPRNG `challenge` over `controlPort`, installs UTF-8 script/style bytes plus
  `applicationPort` (closing `controlPort`), and awaits `{kind: "ready", mount_nonce}`. Traffic
  enforces `<= 1 MiB` canonical JSON messages (`1,049,600` bytes on `plugin.operation` replies;
  structured-cloned `Blob`s on `v5..v7`), `<= 16` in-flight requests, `<= 64` requests per `10s`
  window, replay protection (`<= 1,024` seen IDs on `v1..v4, v7`; monotonic positive safe-integer
  sequences on `v5, v6`), `<= 256` issued cursors per `record_type_id`, `<= 3` active contextual
  frames (`<= 1` `v7` file preview), `30s` read timeouts, and `30m` human-review timeouts.

### 3. Host-Mediated Data Release, Human Review Dialogs, and Previews

- **Domain records (`ADR-008`):** `domain_records.query` (`limit` `1..50`) and `read` return public
  summaries/documents without `version_brane_id`, `content_object_id`, or `semantic_text`.
  `present_create`, `present_update`, and `present_delete` accept zero field values or confirmations
  from the iframe, opening trusted Shell `domain_record_presentations` dialogs (with explicit
  logical-removal notice on tombstone) and returning `completed | cancelled | conflict |
  unavailable | outcome_unknown`. On `v3` contextual views (gated by per-conversation `"Allow in
  this conversation"` consent and `expectedAuthority` pinning), `propose_update` (`<= 64 KiB`)
  re-reads the current record and renders a host-owned `Field | Current value | Proposed value` diff
  dialog before human `"Save changes"` mints `actionId`.
- **Same-plugin operations and Memory forget (`ADR-011`):** `plugin.operation` (`v2, v3, v5, v6`,
  request `<= 64 KiB`, response `<= 1 MiB`, `15s` post-confirm timeout; blocking `model.infer`)
  acquires the per-`PluginOperationHost` single-flight `#busy` lock and requires host-owned
  `confirmPluginOperation` (focus on `Cancel`, rendering host-formatted metadata/JSON rather than
  iframe copy) on **every** operation **except** `ai.branespace.core.memory`'s
  `memory.items.query.v1` (all plugin-defined operations, including read/query capabilities, require
  confirmation). On `memory.item.forget.v1` (`MemoryManagerService`), confirmation renders **only
  host-cached `target.text`**, and `<= 8` `outcome_unknown` `action_id`s **per view coordinate**
  persist in a host reconciliation banner. Declarative plugin settings and `ADR-005` credentials
  remain 100% host-rendered in `System -> Modules`.
- **Contextual `v4` tool-result and `v7` file-version previews:** `v4` reads immutable captured
  snapshots of one opt-in top-level string `response_field` (`<= 32 KiB`, non-empty) from
  proved-succeeded, secretless (`authentication_class = "none"`), zero-egress (`data_egress_class =
  "none"`) typed tools (`<= 3` per settlement/conversation; `ADR-014`), preserving continuity across
  updates **only** for `same_plugin_release_source` with zero intervening uninstall/install, strictly
  higher semver, and identical `declaration_digest`, plus optional pre-capture `core_local`
  `include_record_labels` (`<= 50` rows / `<= 8 KiB`) and negative-only `"Revoke automatic view"`
  opt-out. `v7` previews private non-archived turn-attached or acquired `core.artifact` versions
  (`<= 16 MiB`; `ADR-007`) matching extension, `media_type` in `(subject.media_type,
  "application/octet-stream")`, printable-ASCII `magic`, size bounds, and browser-verified
  `SHA-256`, offering a preview **only** when `len(matches) == 1` (single unambiguous renderer;
  archived conversations return empty). `host.appearance.subscribe` (`v1..v7`) streams selector-free
  theme tokens (`100ms` throttle).

### 4. Workspace Applications (`v5`/`v6`), Local Files, and `app.describe` / `app.propose`

- **User-activated browser file and asset custody (`v5, v6`):** `files.open` and unretained
  `files.save` require a fresh host confirmation dialog, live `navigator.userActivation.isActive`,
  and a native browser file picker; `files.save` to one of `<= 16` retained handles per mount
  requires the fresh host dialog, `navigator.userActivation.isActive`, and
  `target.requestPermission({ mode: "readwrite" })` without reopening a file picker (`files.export`
  and non-FS-Access browsers trigger `<a download>`); and `files.release` drops a retained handle
  after `isCurrent()` verification with **no** dialog, user activation, or picker—keeping raw
  paths/files in Shell memory off Core JSON routes. `assets.read` returns SHA-256-verified packaged
  `worker`/`data` `Blob`s (`<= 16 MiB`).
- **Window-dedicated conversations and preview-only Workspace Agent (`v6`):**
  `window.braneView.agent.openDocument` (`label` `1..128` chars without control/bidi overrides,
  monotonic `documentEpoch`) binds a private owned `core.conversation` (`POST
  /api/v1/workspace-documents/conversation`, appending `core.conversation.app_window.{opened,
  closed}.v1`; retired epochs never reopen [`409`]), while user-activated `openConversation()`
  shows/focuses the floating chat dock without exposing chat IDs or transcripts to the iframe and
  while preserving sticky `core.conversation.app_history.{protected,recipient_allowed}.v1` consent
  across every turn recipient (`120s` review TTL, `<= 64` reviews, `<= 32` active grants, surviving
  document close and Core restart; `ADR-010`). Unified function-tool Runs (`ADR-014`) expose
  `app.describe` and `app.propose` (`<= 64 KiB` JSON, `1` in flight, `15s` Core / `10s` Shell
  deadlines, `35s` poll lease, excluded from compacted context sources): **`propose` fails closed
  until `describe` establishes `revision`**, checks pre/post-handler `revision` and `replaces` CAS
  (`stale` on drift), and stages an unapplied editor preview (`{"status": "previewed"}`)—applying in
  the editor and saving via `files.save` remain separate human actions.

### 5. Substrate Truth, Failure/Restore Polarities, Digests, and Enterprise Cloud Seam

**Zero dedicated plugin-view or workspace-app SQL tables exist across the five SQL engines**
(`ADR-001`): views project over existing `events` (`plugin.view_result.captured.v1` under
`kernel.plugin_view_results`; `core.conversation.app_window.*`; `core.conversation.app_history.*`;
`core.agent.app_document.operation.v1`), `v4` brane `core.plugin_view_result.v1` + 4-participant
relation `core.plugin_view_result.provenance.v1` (`result`, `invocation`, `conversation`, `content`
`OBJECT`, inheriting `owns_resource.v1` privacy from its parent `core.conversation`), and
`structured_content_objects`. Post-dispatch iframe loss or timeout preserves `outcome_unknown`
(including `ToolInvocationOutcomeUnknown` on post-delivery `app.propose`) without retry, revoking
workers/`Blob` URLs/handles on teardown, and `kernel.storage.history_transitioned.v1` invalidates
pre-restore mounts while keeping restored `app_history` protections active. `view_type` and
`app_window`/`app_history` digests use `branespace.canonical_json.v1` (+ presenter `HMAC-SHA256` on
recipient reviews). Although `0.1.0` serves view/document routes (`/api/v1/plugin-view-*`,
`/api/v1/workspace-documents/conversation`, `/api/v1/agent-sessions/{id}/workspace-document/*`) on
loopback `local.http` only, origin-relative `<iframe sandbox="allow-scripts">` + `MessagePort`
isolation carries over unchanged to a future enterprise HTTPS Web Shell (`ADR-016`, `ADR-017`).

## Consequences

Installed plugins deliver rich views, contextual previews, and agent-assisted workspace apps inside
opaque-origin sandboxes with per-instance pre-execution release consent, zero credential exposure,
zero custom SQL tables, and mandatory human review on every durable write or document save,
collapsing `758` lines of chronological `v1..v7` patches into one structural specification.
