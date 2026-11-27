# ADR-153: Installed-Plugin Sandboxed View Application Boundary

Date: 2026-08-29

## Status

Accepted

Amended in place on 2026-11-27 with the owner's approval. Bridge v7 adds
file versions to the subjects eligible for automatic contextual presentation.
ADR-123 governs how Core acquires and retains the exact version.
Under ADR-159's 2026-11-27 amendment, a Run can capture that version for local
presentation alone. Model inspection uses its own disclosure review.

Amended in place on 2026-11-26 at the owner's request. An app command may
ask the presenter to show or focus its window's dedicated conversation during
the person's own action in that window, for its current open document.
This presentation request grants no access to the chat or document.

Amended in place on 2026-11-26 at the owner's request. A v4 record-result
renderer can request the display names of the exact local record revisions
in its saved rows. This extends the snapshot-only display rule for names.
The saved result and the model's disclosure keep their original contents.

Amended in place on 2026-11-26 at the owner's request. A newer activated
release in the same uninterrupted plugin installation may automatically present
its own earlier v4 snapshots under the identical view declaration and tool-result
contract. This replaces the rule that a capture could only use its original
renderer release. The original invocation and capture keep their exact identity.
Each mount and read uses the exact current renderer and respects the particle's
existing automatic-view preference.

Amended in place on 2026-11-23 with ADR-159 for a general opt-in workspace
app Agent SDK. The view declares two bounded, same-manifest capability
contracts, `describe` and `propose`. Their schemas and domain meaning belong
to the app. On 2026-11-25 the owner amended this rule with ADR-159. When a person opens the
conversation, Core creates a private chat dedicated to that verified window and
document. A trusted Shell presenter reconnects only that chat and reviews its
actual recipients before sharing. The frame may answer correlated requests and stage a preview.
Applying the preview and saving are separate human actions. Code running inside
the frame is trusted to implement its own document semantics. It receives no
Profile, transcript, provider connection, bearer or general capability invoker.
ADR-040/116 and ADR-159 require a separate conversation history decision for
new recipients, including after this document closes. Only the presenter may
accept the named recipients. Document replacement, close, revocation, release drift or recipient change
invalidate the binding. Window loss after delivery preserves uncertain outcomes.
Workspace-v5 file and worker rules apply to the opt-in version. Ordinary v5
mounts keep their original closed protocol and public API.

Amended in place on the owner's 2026-10-25 instruction, coordinated with
ADR-118: an opt-in v5 workspace app may present human-directed physical-file
actions, read verified packaged resources and use dedicated browser workers.
Its ordered request identities support long sessions without lifetime request
accumulation. Artifact-backed projects and delegated/autonomous file writes are
not part of this amendment; v1-v4 retain their exact contracts.

Amended in place on the owner's 2026-10-04 instruction: eligible v4 captured
results open automatically, replacing their repeated pre-mount consent step.
A browser-local per-particle opt-out restores explicit opening. This changes
only v4 presentation admission; exact verification and v1/v2/v3 remain intact.

Amended in place on 2026-10-04 with owner approval, coordinated with
ADR-150/154/159: retained v4 results are historical captures, independent of
current live-tool preparation. Ordinary local settings saves change neither
source identity nor historical provenance.

Amended in place on the owner's 2026-09-28 instruction, coordinated with ADR-159:
v4 contextual views may bind one completed typed-tool presentation snapshot.
This is an opt-in disclosure/retention boundary, not an implicit CRM write.

Amended in place on 2026-09-27 with owner approval: installed views may opt in
to bounded host appearance updates. This adds presentation metadata only;
existing record, operation, consent and asset boundaries remain unchanged.

Amended in place on 2026-09-25 with owner approval: additive v3 contextual
views reuse verified installed assets and declared operations for host-bound
subjects. Conversation-scoped ephemeral renderer consent replaces per-instance
consent only for v3 contextual views; bound-record draft proposals add trusted
review without changing v1/v2 or existing CRUD semantics. ADR-151's generic
particle-only rule and ADR-152's no-iframe-values rule are amended only for this
separate path. Relevance claims still grant no presentation or effect authority.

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

Amends: ADR-006, ADR-064, ADR-117, ADR-118, ADR-126, ADR-149, ADR-151, ADR-152, ADR-154, ADR-159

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

### Live documents in installed workspace apps (v6)

The optional `branespace.sandbox_view.bridge.v6` workspace view retains the
v5 file and worker boundary. Its `agent_access` names the app's same-manifest
`describe` and `propose` contracts. One private port connects the trusted
presenter to one exact-release mount. Replacing the open document retires its
callbacks and outstanding previews. The editor owns its draft, revision,
validation, human Apply and Discard, and separate trusted Save. The presenter
opens the window’s dedicated conversation and owns recipient review under ADR-159.
Core issues the conversation identity and enforces the exact presenter, mount,
document epoch and release before review and acceptance. The app can request
presentation from its own menu during user activation. Hiding the window keeps
the binding. Another window or replacement document receives a fresh conversation. No conversation
token, transcript or model connection is handed to the installed view.

### Interactive Workspace Apps (v5, 2026-10-25)

The concrete consumer is an installed 3D editor requiring ordinary disk files,
packaged binary assets and interactive background computation. Raising record
limits cannot supply those browser capabilities. A bounded amendment to this
existing application boundary is sufficient; no new ADR identity, kernel
filesystem service, artifact project model or normative companion is introduced.

An opt-in `bridge_version: 5` workspace view retains v2's declared record and
same-plugin capability operations and adds closed `file_access`, `worker_access`
and named `resources` declarations. They participate in the exact manifest and
view declaration identity. Earlier versions cannot request these additions.
Resources are worker scripts or binary data already named in the release's
ADR-118 runtime-artifact set. Staging, whole-release identity, current activation
and per-asset browser digest checks remain mandatory. The existing runtime
package bounds apply to v5 scripts and resources; they are not document limits.

File access declares eligibility to present a human action, not filesystem
authority. The plugin may propose Open, Save, Save As or Export and supply one
immutable Blob snapshot. Only a fresh trusted Shell button and, when selecting
a file, the browser's user-controlled picker initiate the operation. Every Save
to a previous selection still requires that trusted action. View consent,
plugin timers, bridge messages and saved target tokens cannot approve a write.
This is a narrow human presentation operation, like the Shell's ordinary file
download; autonomous effects still require registered capabilities and policy.

The file belongs to the filesystem selected by the person using the Shell,
including a mounted filesystem available to that browser. It is never a path
on the Core server. No backend file route, artifact import, semantic record or
database write is implied. Artifact storage may be an independent future choice.
Raw paths and native file handles stay in trusted Shell memory. A random token
may identify only a live mount's previously selected save destination; it gives
no path selection, directory access, silent read or automatic write authority.
Teardown, release drift and revocation retire all such tokens and pending UI.

V5 permits structured-cloned immutable Blob values only in the closed file and
resource messages. Metadata retains finite validation bounds. The host admits
one file action at a time, retains a finite set of destination handles, and
passes Blob data to native streaming/file APIs without converting whole files
to JSON, base64 or an in-memory byte array. Browser and available-memory limits
remain; Core's 64 KiB record and operation bounds do not limit physical files.
The approved snapshot and exact live release are rechecked before disclosure
or writing. Successful writable-stream close proves `saved`; handing a Blob to
the browser downloader proves only `download_started`. Cancellation before an
effect is distinct from uncertainty after destination selection or write entry.
Late completion, timeout and teardown never promise rollback or automatic retry.
Browsers without native save handles expose Download a copy explicitly.

Worker-enabled v5 mounts use a separate fixed, release-owned host policy with
`worker-src blob:`; other mounts continue to deny workers. Both retain the
opaque `allow-scripts` sandbox, network denial and no Shell-origin authority.
The shared fixed bootstrap is hash/SRI-pinned. Before executing any plugin byte,
it applies an additional restrictive script policy that retires the initial
external-hash allowance; removing the meta element cannot loosen that policy.
Verified named worker resources provide provenance and an author loading API.
Arbitrary plugin JavaScript can also construct local blob/nested workers once
compute is admitted: declarations are not a hard code allowlist or worker/CPU/
RAM/GPU quota. Workers receive no native file handles or independent authority.
Closing the frame retires its computation; shared/service workers, detached
background jobs and cross-origin-isolated shared memory are not admitted here.
Verified data resources may become child-local Blob URLs for images, fonts and
media. No remote asset fetch or arbitrary Shell URL is introduced.

V5 uses a canonical positive safe-integer sequence as request identity, bound
to the mount nonce. The host synchronously advances a scalar high-water mark
before payload validation, rate admission or asynchronous dispatch; gaps are
allowed, old or duplicate sequences are silently discarded. Only the first
admitted correlation can settle a pending action. This replaces the lifetime
identity Set for v5 while retaining finite concurrency/rate limits and replay
rejection. Client helpers never automatically resend uncertain effects. V1-v4
opaque request identities retain their existing bounded profile until migrated.

The tradeoff is browser-dependent picker support and explicit human interaction
for every physical-file action. It delivers ordinary files without imposing an
artifact database or weakening the Core capability boundary. A blanket trusted
frame, same-origin plugin execution and implicit filesystem grants are rejected.

### Completed Tool-Result Views (v4)

A v4 contextual view declares one `tool_result_access`: same-plugin provider,
capability and exact contract reference, plus one top-level response field.
That field contains either an empty string (no presentation) or a bounded JSON
object string (maximum 32 KiB). The response must pass the registered contract;
the host never interprets SQL, business status, chart types or record fields.
V4 has no record or operation access. Its sole data method is selector-free
`context.read`; appearance subscription retains the existing closed contract.

After proved successful typed-tool settlement, the host may retain only this
declared payload as a content object with a canonical result brane, capture event
and typed links to the exact invocation and conversation. Raw tool results and
transcripts remain ephemeral under ADR-159. Capture failure never changes tool
settlement or permits replay. Initial eligibility requires secretless typed
execution-context tools with local-only services; remote data is not mirrored.

Discovery returns content-free offers for the selected conversation. The exact
installed renderer/release, contract, original saved binding and successful
invocation/conversation provenance are rechecked before content release.
Live services are validated at capture, not prepared again to read a retained
snapshot. A later settings, source-selection or tool-grant change cannot retarget
that snapshot or give it access to current records. For a newer release, Core
verifies the capture's original activation and a recorded in-place update of
that installation, together with the identical v4 view declaration, provider,
contract and response field. The local manifest path or the registry's verified
acquisition history must link both releases to the same source.
An uninstall, downgrade, same-version replacement,
incompatible declaration or invalid capture provenance prevents reuse. Renderer
deactivation and stale mount coordinates prevent disclosure on every read.
Eligible v4 result particles open automatically through that same verified
opaque-origin frame. The host admits the exact captured result and current installed renderer, and
automatic presentation grants no live read or effect authority.
A renderer may opt into historical record names on its selector-free
`context.read`. Core reads the record type, row identities and revisions from
the verified capture. The original local tool must have had read access to
that same plugin's record type, with the same execution-context and record
declarations. Core verifies private ownership and the canonical version and
content at or before capture. Only the declared display label for each
provable revision can accompany the original bytes. Missing evidence leaves
that name unavailable. The frame cannot supply a record, revision or field.
Names are transient presentation data and have no model recipient.
The trusted particle menu provides **Revoke automatic view**: it closes the frame,
fences pending disclosure and remembers a per-result, per-conversation opt-out in
this browser. An opted-out particle requires explicit opening; that permission
is memory-only and exact to the current instance. **Enable automatic view** clears
the opt-out. Only this negative presentation preference persists, never executable
bytes, data, ports or a wildcard grant. Unreadable preferences require manual
opening; a failed save is reported and the current page still applies revocation.
Automatic opening respects confirmed feedback and the shared three-view budget,
preserves focus, and never retries a failed or explicitly closed frame on polling.
Changing conversation, source or release destroys that
frame; source here is the original captured binding, not the current live-tool
selection. A snapshot is labelled as the result at capture time; it is never a live
database claim. Relevance filtering cannot erase direct evidence from a tool
invoked in this conversation. Existing v1/v2/v3 and CRUD remain unchanged.

Compared with silently saving reports during SELECT, this preserves read-only
business semantics. Compared with retaining all tool output, explicit bounded
presentation fields minimize disclosure and leave plugin authors in control.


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
Shell cancels it sooner. Apart from the appearance subscription below, there is
no subscription, binary transfer, shared memory, worker, or background
continuation after teardown.

### Closed Bridge And Record Data Release

The only bridge identity is `branespace.sandbox_view.bridge.v1`. Its only
record application methods are `domain_records.query`, `domain_records.read`,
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

### Optional Host Appearance (2026-09-27)

Every existing bridge version may accept `host.appearance.subscribe` with only
the ordinary request envelope and no data selector. It returns a closed
`schema_version: 1` appearance value: built-in `skin` (`lunar`, `pearl`,
`eclipse`), `density` (`compact`, `comfortable`), `motion` (`system`, `reduced`),
boolean `glass`, and finite `roundness` from 20 through 140. The trusted host
derives these effective presentation values from its theme owner, never from
plugin settings or arbitrary CSS. Subsequent `host_appearance_changed` events
carry only protocol, kind, mount nonce and that same appearance value, and are
sent only after the view subscribes. Teardown ends observation and delivery.

This opt-in exception keeps old views' initialization and traffic unchanged.
It grants no record, model, connection, settings or effect authority. Theme
changes update the mounted frame without replacing its subject or discarding
drafts. Plugins may bundle their own pinned UIKit and dependencies into the
existing verified assets, or choose another interface; no shared Shell runtime,
remote resource, new component registry or mandatory toolkit is introduced.

### View-Scoped Consent And Trust Limit

The per-instance rule below remains exact for v1/v2. V3 contextual views use
the explicit renderer-and-conversation scope described in the next section.
V4 result particles follow the bounded automatic-presentation rule above.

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

### Exact conversation file previews (v7, 2026-11-27)

A verified installed contextual view may declare one file type in
`subject_access`, with `kind: file_version`, `media_type`, `extensions`,
`magic` (a nonempty printable ASCII byte prefix) and `max_bytes` up to
16 MiB. Each field participates in declaration identity. The name's complete
suffix, size and exact byte prefix must match. A specific stored media type
must agree. An absent or generic binary media type uses the other three
checks. Ambiguous renderer matches have no automatic disclosure.

Only an exact version attached to an accepted turn or committed under its
reviewed Agent acquisition in the displayed private conversation qualifies.
Core checks ownership, turn provenance, content digest and the current exact
renderer release before releasing bytes. Listing a path or describing an
open document supplies no file. Opening a preview never reads a source path.
The frame's argument-free `context.read` returns `name`, `mediaType`,
`sizeBytes`, `sha256` (lowercase hex), `capturedAt` and one read-only
`blob`. It may subscribe to appearance. It has no other data, operation,
worker, file-system or Agent authority. A preview does not select model input.

The trusted Shell displays Text or 3D for each file. The first eligible
file can open automatically. A person's selection persists per conversation
and version in this browser. Selecting another 3D card disposes the previous
frame. Only one file frame may be live in the Shell, within the shared limit
of three contextual frames. Leaving the conversation or losing renderer or
subject authority retires the frame. The installed-code trust limit applies.

### Contextual Plugin Views (2026-09-25)

An additive `bridge_version: 3` declaration uses `placement: contextual` and
`subject_access[]`, a non-empty list of at most eight distinct same-manifest
bindings with exactly `kind: domain_record` and `record_type_id`. Each requires
the corresponding `record_access[]` entry with `read`; the two type sets match
exactly, and v3 record entries admit only `read` and optional `propose_update`.
This subject kind is the initial closed versioned profile, not a claim that every
future presentation is a record editor. Future kinds require explicit versioned contracts; unknown
kinds fail validation. The current catalog binds each subject type's declaration
digest. V3 retains v2's declared `plugin.operation` path and may subscribe to
host appearance. Its other methods are `context.read` and
`domain_records.propose_update`; generic record query,
read and `present_*` methods are denied on v3. V1/v2 methods remain unchanged.
Changing scope requires a new view identity; old digests remain exact.

The plugin owns its controls, composition, domain logic and local drafts. Core
does not register component kinds or infer domain fields. The Shell owns the
container, expansion, accessible activation and source identity. It chooses only
current eligible view declarations for a validated source target; relevance
output supplies neither executable bytes nor renderer authority. Verified
installed JavaScript may compose arbitrary interfaces from authorized live data.
This does not admit fresh generated executable assets, remote view URLs, new
browser powers, or MCP Apps protocol compliance.

Before execution or disclosure, trusted UI may authorize one exact renderer
coordinate for one exact conversation. This memory-only consent covers eligible
subject instances within that scope, never other conversations, changed assets,
record types, contexts or operations. Every mount independently revalidates its
exact source authority, current active subject, observed revision and declaration;
an initial revision mismatch refuses the binding. Consent is not read authority
or effect approval. Revocation, conversation disposal, Shell refresh, authority
session loss or renderer-coordinate drift invalidates the scope and its frames.
Closing one frame discards that instance, but need not discard this explicit
conversation scope. No persistent grant or wildcard renderer acceptance is added.

The host privately binds the exact authority-qualified subject and revision to
the mounted port. The `branespace.sandbox_view.bridge.v3` adds `context.read`,
which accepts no caller-selected context, subject or field selector. It rereads
only the bound current record through existing authorized source operations and
returns its bounded record/document projection plus host-derived subject and
display metadata. Full authority, connection, settings, secret and permission
handles remain host-private. No conversation text, vector, feedback, model/Agent
context or unrelated record is automatically disclosed. The v3 `read` declaration
authorizes only this bound read, never type-wide browsing. Additional domain
reads or actions use separately declared typed operations and host approval.
Bound reads and replacements supply the host-private `expected_authority` guard
from ADR-150/154; a matching UUID and revision in a newly selected dataset cannot
substitute for the authority originally bound to the view.

Only a v3 contextual view may additionally declare `propose_update` on a matching
subject's `record_access[]` entry with `read`. `subject_access[]` alone grants no
write. The `domain_records.propose_update` request supplies only a bounded full
replacement document and expected revision beyond its transport envelope; it
cannot choose a target, authority, action id, confirmation or patch. The document
is at most 64 KiB in the bridge's canonical JSON encoding. The trusted host
independently validates the current source, declared schema and expected revision,
then presents the exact target and before/after document in trusted review UI.
No ADR-152 presentation declaration is required: this is a separate generic
proposal review, not an inferred form or an extension of `present_update`.

Only trusted host approval constructs the action identity and invokes the existing
full-replace operation, with current authority, schema and compare-and-set checks
again at mutation. Plugin messages never supply user consent. A stale revision
performs no mutation and returns conflict without silently rebasing the draft.
Completion requests a fresh `context.read`; it does not retarget the frame or
turn stale relevance into current evidence. Replies retain completed, cancelled,
conflict, unavailable and `outcome_unknown`; uncertain effects are never retried
automatically. Proposal review uses the existing bounded human-interaction
deadline, not the short read deadline. Closing a frame, cancellation or timeout
does not prove a dispatched effect was cancelled.

Relevance rank churn is separate from an already opened subject's lifecycle.
The host keeps the selected subject and its draft stable while ranking refreshes;
it never swaps a port's subject to another hit. Live source and permission checks
remain authoritative: lost access invalidates the frame, while changed record
revisions require explicit refresh/conflict handling. Expansion and drafts remain
disposable Shell/plugin state. The canonical record and existing operation owners
retain durable truth; no view brane, new transaction system or background worker
is introduced. Long-running actions retain their existing capability lifecycle.

## Alternatives Considered

- **Load installed code in the Shell realm.** Rejected because it inherits the
  Shell origin, transport, DOM, and compiled module trust.
- **Let a plugin provide iframe HTML, URL, or sandbox tokens.** Rejected because
  it could choose its origin, acquisition path, or browser powers.
- **Expose a generic bridge.** Rejected because a visual sandbox does not make
  ambient capability, command, route, or brane access safe.
- **Allow direct record writes over the bridge.** Rejected because iframe
  execution is not user intent; trusted ADR-152 forms or the v3 proposal review
  keep final values, revisions, action ids, and confirmation in host authority.
- **Restrict contextual views to a shared widget vocabulary.** Rejected because
  dense independent plugin applications require arbitrary local composition;
  typed data/action contracts constrain authority without prescribing controls.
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

The bounded v3 amendment adds contextual placement, explicitly scoped disclosure
and trusted draft review to this same application boundary. Its architecture
review deliberately retains the earlier closed v1/v2 mechanics in place despite
crossing the register's 400-line guideline: moving immutable handshake and CRUD
rules into a new companion would enlarge the change and obscure compatibility.
The new section excludes implementation sequencing and exhaustive wire schemas;
it creates no second registry, ADR identity or normative companion.
