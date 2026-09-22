# ADR-153: Installed-Plugin Sandboxed View Application Boundary

Date: 2026-08-29

## Status

Accepted

Amended in place on 2026-09-21 with owner approval, coordinated with ADR-149/159:
remove the remaining compiled Agentic Engine settings exception. Every plugin's
configuration uses its declarations or verified custom view; generic contract
policy and response-construction controls remain separate Shell surfaces.

Accepted on 2026-08-29 after the owner required installed plugins to declare
their own application view types and have those views appear in the Shell's
`+ View` picker without making plugin-authored code part of the trusted Shell.

Amended in place on 2026-08-30 after the first disposable integrated rehearsal
proved that applying the ordinary thirty-second record-read deadline to a
host-owned human CRUD form could expire while the user was still reviewing it.
The amendment distinguishes short record requests from bounded interactive
presentations without changing their authority or result contract.

Amended by ADR-154 on 2026-08-31 to route the unchanged closed domain-record
bridge through the host-selected current local or external record authority.
The iframe still receives no provider, connection, secret, cursor interior,
grant, direct mutation, or network authority, and its exact-view data-release
consent remains separate from remote-record authority.

Amended in place on 2026-09-19 with owner approval: plugin-owned module views
may use an additive v2 bridge for finitely declared same-plugin capability
operations. The v1 record bridge and its declaration digests remain unchanged.
Declarative settings and credential forms remain host-rendered.

Amends: ADR-006, ADR-064, ADR-117, ADR-118, ADR-126, ADR-149, ADR-152

Builds on ADR-004, ADR-005, ADR-007, ADR-008, ADR-012, ADR-013, ADR-016,
ADR-040, ADR-042, ADR-118, ADR-130, ADR-134, ADR-150, and ADR-151.

## Context

Before this amendment, ADR-149 admitted only audited, compile-time
`bundled-trusted` System Modules.
ADR-152 lets any activated domain-record plugin contribute inert CRUD
presentations rendered entirely by the host, but expressly excludes executable
plugin UI. Those boundaries cannot provide an independently released
application layout, navigation model, or coordinated list/detail experience.

Loading installed JavaScript into the Shell realm would give it the Shell's
origin authority, transport clients, DOM, and other modules. Letting a plugin
choose iframe HTML, URLs, sandbox tokens, or a generic bridge would move the
same authority behind a visual boundary without constraining it. A sandboxed
iframe with a closed host bridge is a separate trust class.

The admission gate is met. Independently released application plugins, the
activated plugin catalog, the Shell view picker and view manager, the verified
runtime-artifact store, and the domain-record facade are concrete consumers.
The choice crosses supply-chain, browser execution, data-release, lifecycle,
and mutation-authority boundaries. Same-realm modules, inert host rendering,
opaque-origin frames, and remote web apps have materially different tradeoffs,
and the existing ADRs intentionally defer this choice.

## Decision

Branespace admits one optional inert manifest family named `view_types`. An
activated declaration may place one installed-plugin application type in the
trusted Shell's `+ View` picker. The declaration is catalog data, not frontend
authority; only separately verified local bytes run, and only inside the fixed
host-owned sandbox and bridge below.

### Closed Declaration And Artifact

Each manifest may declare at most sixteen view types. A declaration contains
only `view_type_id`, `title`, `description`, `script_path`, optional
`style_path`, and `record_access[]`; each access item contains only
`record_type_id` and `operations[]`.

`view_type_id` is a plugin-local versioned lowercase dotted identity. Title
and description are bounded plain text. Each access entry names one
`domain_record_types` identity in the same exact manifest and a non-empty
subset of exactly `query`, `read`, `present_create`, `present_update`, and
`present_delete`.

One view may name at most eight record types. Duplicate ids or entries, unknown
members or operations, cross-manifest references, and excessive text fail
source validation. Changing the declaration's meaning or access scope requires
a new `view_type_id`; a later release cannot reinterpret an existing identity
under a different normalized declaration digest.

`script_path` names exactly one self-contained UTF-8 classic-JavaScript bundle in the
same release's ADR-118 `runtime_artifacts`; `style_path`, when present, names
exactly one UTF-8 CSS file there. The bundle is at most 4 MiB, the stylesheet at
most 1 MiB, and neither may import or refer to another plugin file or remote
resource. The declaration contains no HTML, `srcdoc`, URL, route, sandbox or
CSP token, inline code, module specifier, icon resource, permission, bearer,
callback, or extension payload.

Activation validates declaration closure, same-manifest record ownership,
artifact paths, UTF-8 and byte bounds, and exact file identities. Its current
catalog coordinate contains the plugin id and release, `view_type_id`,
normalized declaration digest, manifest digest, activation lifecycle revision,
ADR-118 runtime-artifact revision, and each selected asset's path, size, and
SHA-256 digest. Discovery, installation, enablement, or unverified files do not
create a launchable view.

### Current Catalog, Picker, And Instance Lifetime

Core exposes one bounded `no-store` catalog containing only installed, enabled,
activated, artifact-verified current view declarations. The Shell refreshes it
when the Core configuration or activation-lifecycle revision changes and
revalidates the exact coordinate immediately before asset fetch, immediately
before mount, and before every bridge operation. Drift, disablement,
deactivation, artifact loss, or a changed digest removes the picker entry and
tears down an open frame; the Shell never launches a stale cached descriptor.

The trusted Shell obtains each exact asset through a dedicated bounded
authenticated read operation, verifies its size and SHA-256 digest in the
browser, and retains the verified bytes only for that mount. The iframe receives
neither the asset-read operation nor its authority. The verified bytes and
message ports are discarded or closed on failure, navigation, close, refresh,
or teardown.

`+ View` becomes a host-rendered descriptor picker. Compile-time
`bundled-trusted` descriptors and activated sandbox descriptors may appear in
the same picker, but their controllers and loaders remain separate. Installed
plugin bytes never pass through the same-realm `bundled-trusted` module runtime.
The built-in conversation view and its one-to-one Agent-session identity remain
governed by ADR-134.

Only `view_type_id` and its exact activated release coordinate are durable
catalog identities. Each opened iframe, tab id, view instance, consent, port,
DOM, title override, selection, and layout is disposable Shell state. Refresh
or close may discard it; this decision adds no Core view brane, event stream,
restoration rule, or durable workspace layout.

### Fixed Opaque Frame

The trusted Shell alone creates the iframe and selects one fixed,
release-owned `/plugin-view-host.html` document from the same exact Shell
artifact. That path is a non-fallback, `no-store` response in development and
both production servers; it never resolves to the SPA index, redirects, or
accepts plugin input. The sandbox token set is exactly `allow-scripts`; it never includes
`allow-same-origin`, forms, popups, downloads, modals, presentation, auxiliary
navigation, or top navigation. The frame therefore has a unique opaque origin
and cannot read the Shell origin, storage, DOM, cookies, service workers, or
same-origin `/api` traffic.

The parent adds only `frame-src 'self'` to its existing policy; it does not add
`blob:`, `data:`, a nonce, a hash, or `unsafe-eval` to parent script authority.
The fixed child document receives its own exact response policy, repeated as
an early meta policy for defense in depth:

```text
default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval';
style-src 'unsafe-inline'; img-src data:;
connect-src 'none'; font-src 'none';
media-src 'none'; object-src 'none'; frame-src 'none';
worker-src 'none'; form-action 'none'; base-uri 'none'
```

The child response also uses `frame-ancestors 'self'`. The two unsafe script
keywords are deliberately confined to this opaque child document: installed
JavaScript is already arbitrary code within that frame, while a policy with no
script origin, scheme, nonce, hash, or `strict-dynamic` source cannot authorize
an external script request or mutable remote bytes. The fixed host document
contains only host-owned markup, its closed bootstrap, and an empty DOM root;
it contains no plugin bytes or plugin-selectable URL.

After the exact host document's first load, ordinary window messaging carries
only a random challenge and one control `MessagePort` under protocol
`branespace.sandbox_view.host.v1`. The fixed bootstrap answers on that port
with the exact challenge before any plugin byte or application port is
transferred. A missed, duplicate, malformed, or late answer tears down the
frame. The Shell then sends over that control port only the exact mount nonce,
view type, base64-encoded browser-verified JavaScript and optional CSS bytes,
and exactly one separate application `MessagePort`. The bootstrap rechecks all
bounds, decodes with a fatal UTF-8 `TextDecoder`, installs CSS as a `style`
element's `textContent`, executes the decoded classic JavaScript with indirect
evaluation, clears the transferred source values, and closes the control port.
It never fetches, imports, interpolates HTML, creates an object URL, or accepts
a plugin-authored bootstrap.

Only after installed code has initialized does the fixed bootstrap dispatch
to it one synthetic window message containing protocol
`branespace.sandbox_view.bridge.v1`, `kind: initialize`, `mount_nonce`,
`view_type_id`, and exactly the application `MessagePort`. A plugin that
navigates before accepting that message cannot transfer the port to the
replacement document. Every later iframe load is unexpected and tears down the
instance.

The frame answers on that port with the same protocol, `kind: ready`, and exact
mount nonce before the handshake deadline. No record data is released before
that reply, and all later application traffic uses only the dedicated port.

An unexpected load or navigation, malformed message, missed handshake or
deadline, excessive message rate, lifecycle drift, or frame error closes the
port and removes the frame locally. Protocol values are JSON-compatible only,
bounded to 1 MiB after canonical encoding, with at most sixteen requests in
flight. Query and read have a thirty-second host deadline. Each host-owned
`present_*` interaction has a thirty-minute deadline so ordinary human review
does not race a machine-call timeout; closing the form, view, authority, or
Shell cancels it sooner. There is no subscription, binary transfer, shared
memory, worker, or background continuation after teardown.

### Closed Bridge And Record Data Release

The only bridge identity is `branespace.sandbox_view.bridge.v1`. Its only
application methods are `domain_records.query`, `domain_records.read`,
`domain_records.present_create`, `domain_records.present_update`, and
`domain_records.present_delete`.

The host binds each port to its mount nonce and current catalog coordinate;
neither is caller-selectable authority. A request contains only the protocol,
`kind: request`, the mount nonce, one bounded caller-unique request id, one
method, one declared record type, and the method-specific fields below. Query
accepts only a limit no greater than fifty and an optional cursor previously
returned on that port. Read accepts only one exact record id. Present-create
accepts no additional field; present-update and present-delete accept only one
exact record id.

Query and read delegate only to ADR-150's bounded active-page and exact-record
reads. They cannot select another type, request arbitrary fields, search private
plugin state, or widen the ADR-150 response. A successful query result contains
only `schema_version: 1`, `declaring_plugin_id`, `record_type_id`,
`declaration_digest`, `corpus_revision`, `records`, and optional `next_cursor`.
Each record contains only `record_id`, `revision`, `lifecycle_state`, `label`,
`summary`, `created_event_sequence`, `created_at`, `changed_event_sequence`,
and `changed_at`.

A successful read result is exactly `schema_version: 1`, `record`, `document`,
and `corpus_revision`, where `record` has the same display members above plus
`declaring_plugin_id`, `record_type_id`, and `declaration_digest`. Neither
result exposes a version-brane id, content-object id, semantic text, private
plugin identity, or unselected record type.

The three `present_*` methods do not mutate and accept no record values, patch,
expected revision, action id, confirmation, command envelope, or arbitrary
payload. They ask the trusted Shell to open the matching same-manifest current
ADR-152 presentation. Create opens the host form. Update and delete name only
an exact record id; the host independently reads its current value and revision.
The user supplies or confirms the operation in host-owned DOM outside the
iframe. The host constructs the typed mutation intent and action id, revalidates
currentness, invokes ADR-150's create/full-replace/logical-tombstone operation,
and returns only a bounded completed, cancelled, conflict, unavailable, or
`outcome_unknown` result.

Every successful query/read response uses the closed envelope `protocol`,
`kind: response`, `mount_nonce`, `request_id`, `method`, `outcome: completed`,
and the `result` above.

A `present_*` response uses the same envelope with no `result` and exactly one
outcome from `completed`, `cancelled`, `conflict`, `unavailable`, or
`outcome_unknown`. The iframe requeries after `completed`; the bridge does not
disclose a mutation action id or mutation response. A rejected parsed request
uses `kind: error`, the protocol, mount nonce, request id, one bounded generic
message, and exactly one code from `invalid_request`, `not_found`,
`not_current`, `rate_limited`, `deadline_exceeded`, `unavailable`, or
`internal_error`. It contains no stack, nested detail, provider error, path, or
content. An envelope that cannot safely identify its mount and request closes
the port without a response.

Tombstone confirmation is always host-owned and shows host-derived record type,
label, identity, current revision, and logical-deletion meaning. Plugin copy
cannot replace, pre-confirm, obscure, or simulate it. A stale revision performs
no mutation. `outcome_unknown` is never converted to success or failure and is
never retried automatically.

The bridge carries no HTTP bearer, generic transport, route, fetch proxy,
`capability.invoke`, `command.execute`, `brane.query`, event appender, raw CRUD
writer, object or database handle, secret or connection reference, model or
Agent context, file API, clipboard, download, notification, or cross-plugin
facade. The iframe cannot register methods or request a broader bridge.

### Plugin-Owned Module Views And Declared Operations (2026-09-19)

System -> Modules derives names, ordinary settings, and credential forms from
activated plugin inventory and declarations. It has no concrete-provider switch.
Settings use the existing schema and compare-and-swap service; credentials use
ADR-074's host-owned forms and vault ceremony. Plugin code receives neither raw
credentials nor secret references. A custom manager belongs to its plugin's
verified frontend artifacts, with optional `placement: system.module`.

An additive `bridge_version: 2` view may declare `operation_access[]`: a finite
list of local operation ids, exact same-plugin provider ids, capability names,
and ADR-117 contract references. These references describe the view's consumer
requirements, not grants or an independent contract registry. Each reference
must intersect the activated manifest's provides declaration, registered
provider, ADR-118 runtime sidecar and exact contract package. Version one
continues to admit only its five record operations. A changed access scope needs
a new view identity; existing package bytes and declaration digests stay exact.

A v2 declaration permits at most sixteen unique operation ids. Each operation
contains exactly `operation_id`, `provider_id`, `capability_name` and
`contract_reference`. Ordinary operations must also be declared capability
requirements of the owning plugin; frontend declarations do not self-grant them.
The request payload is at most 64 KiB and a validated result at most 1 MiB.
V2 operation replies reserve a further 1 KiB for the fixed transport envelope;
the result and request limits remain unchanged.
Queries and operations retain the host's bounded request/concurrency budget;
confirmation permits thirty minutes of human review, then execution has a
fifteen-second client deadline. This aborts waiting, not an already entered
provider effect, and makes no hard cancellation or process-containment claim.

The `branespace.sandbox_view.bridge.v2` bridge adds only `plugin.operation`, carrying a declared operation id and
a bounded JSON request. The host derives the caller, provider and risk from the
exact mounted view and current registered contract. It validates requests and
responses with the package's bounded schema validator and rechecks activation,
runtime identity and live policy before dispatch and result release. Neither
the frame nor its payload selects a route, permission, caller or foreign plugin.
The HTTP surface is a thin adapter to these existing application and kernel
services, with no plugin-specific routes or second broker.

Existing typed contracts keep their stronger custody and effect rules. In
particular ADR-149 private Memory operations still use their revocable database
facet, content-minimizing audit and provider-private idempotency; the generic
HTTP capability endpoint remains closed to them. Mutation approval is separate
host-owned UI based on registered contract metadata. View consent, manifest
declaration and bridge messages cannot approve effects. Post-dispatch failures
preserve `outcome_unknown`; closing a view or timing out does not undo an effect
and never causes automatic replay. Streaming, cross-plugin dispatch and secret
operations are outside this profile.

This replaces the compiled provider-manager rule in ADR-149. The 2026-09-21
ownership amendment also removes the remaining compiled Agentic Engine exception.
Generic contract policy and explicit response-construction controls remain Shell
components without a concrete-plugin dependency. Implementation defaults and user
configuration belong to the declaring plugin; the Shell does not define or
interpret Engine-specific settings. System Modules uses one generic editor for
ordinary plugin settings rather than a duplicate all-settings tab. The tradeoff
is bounded bridge validation and lifecycle fencing, in exchange for independently
owned and released plugin managers.

### View-Scoped Consent And Trust Limit

Before any plugin byte executes, host-owned UI identifies the exact plugin
release and view, its manifest/declaration/runtime and individual asset digests,
and every record type, query/read release scope and declared plugin operation. The user must authorize that
exact view instance. Installation, activation, picker selection, or an earlier
view is not consent. Consent is memory-only, revocable, and ends on close,
refresh, teardown, or coordinate drift; version one defines no durable or
wildcard frontend grant.

This consent authorizes disclosure of the named records to those installed
executable bytes, not ambient browser or mutation authority. Every mutation
still requires the separate trusted host form or confirmation above.

The opaque origin, sandbox, CSP, bridge closure, and teardown are
defense-in-depth authority reductions, not a confidentiality, process
isolation, or availability guarantee against malicious JavaScript. Code that
receives record data can attempt to encode it in a self-navigation URL; the
host tears down an unexpected navigation, but a request may begin before that
teardown. Code may also mislead inside its frame or consume the browser's main
thread. Product copy and security documentation must present installation and
view-scoped data release as trust decisions and must not claim network-proof
containment.

## Alternatives Considered

- **Load installed code in the Shell realm.** Rejected because it inherits the
  Shell origin, transport, DOM, and compiled module trust.
- **Let a plugin provide iframe HTML, URL, or sandbox tokens.** Rejected because
  it could choose its origin, acquisition path, or browser powers.
- **Expose a generic bridge.** Rejected because a visual sandbox does not make
  ambient capability, command, route, or brane access safe.
- **Allow direct record writes over the bridge.** Rejected because iframe
  execution is not user intent; trusted ADR-152 forms keep values, revisions,
  action ids, and destructive confirmation in host authority.
- **Make opened views durable now.** Rejected because tabs are disposable and
  no consumer needs a canonical workspace-layout state machine.
- **Claim the iframe contains malicious code.** Rejected because browser
  sandbox and CSP controls reduce authority but do not guarantee confidentiality,
  preemptive availability, or prevention of every navigation request.

## Consequences

An independently released plugin can contribute a real list/detail application
to `+ View` while Core remains domain-neutral and the Shell retains origin,
mutation, confirmation, and lifecycle authority. The first application can
query its own canonical records and open working host CRUD interactions without
shipping a same-realm manager.

The cost is a new manifest family, verified frontend artifact roles, a second
Shell controller and fixed iframe host, an exact bridge, per-view consent,
currentness fencing, and honest trust UX. Remote apps, cross-plugin data,
plugin-defined transport, undeclared capability invocation, direct iframe mutation, persistent
view grants, durable workspace layouts, and hostile-code confidentiality or
availability containment remain outside this decision.
