# ADR-149: Provider-Private Memory Inspection And Logical Forget Boundary

Date: 2026-08-29

## Status

Accepted

Amended in place on 2026-09-21 with owner approval, coordinated with ADR-123/159
and ADR-153: the remaining compiled Agentic Engine manager exception is removed.
Generic capability policy and explicit construction selection are Shell contract
surfaces; plugin configuration comes from the owning plugin's declarations.

Accepted on 2026-08-29 after the owner required saved Memory to be directly
inspectable and governable from the product Shell.

Amended in place on 2026-08-29. The initial Shell rule admitted the Memory
manager as the first audited `bundled-trusted` System Module while deferring a
public or dynamically supplied plugin frontend contract. Memory and Brave
Search now provide the two concrete consumers needed for a compile-time
bundled-manager convention: each manager has an exact backend dependency and a
narrow host-authored typed facade, while installed plugins still cannot supply
frontend bytes, transport authority, or a generic dispatch payload.

Amended by ADR-152 on 2026-08-29. Installed plugins may now contribute one
closed inert domain-record presentation vocabulary that the trusted Shell
renders itself. It supplies no executable frontend bytes and cannot inherit
the `bundled-trusted` manager class, generic transport, or manager-specific
facades admitted here.

Amended by ADR-153 on 2026-08-29. Installed plugins may now contribute one
separate sandboxed application-view class backed by verified local artifacts
and a closed same-manifest record bridge. It never inherits the same-realm
`bundled-trusted` manager class or a manager-specific facade.

Amends: ADR-040, ADR-121

Builds on ADR-004, ADR-006, ADR-013, ADR-016, ADR-023, ADR-028, ADR-034,
ADR-064, ADR-117, ADR-118, and ADR-126.

The former 2026-09-13 amendment admitted ADR-159's Agentic Engine request-default
manager as a third compiled consumer. The 2026-09-21 ownership amendment removes
this exception; it grants no new installed-plugin frontend lane.

Amended by ADR-153 on 2026-09-19: activated declarations now supply generic
module settings and credentials; custom provider managers use verified plugin
views and finitely declared operations. This replaces the compiled Memory and
Brave manager ownership rule below, preserving all private Memory custody,
confirmation, revision, idempotency and uncertain-effect requirements. Exact
same-plugin provider bindings come from the current view declaration rather
than a Core constant. The subsequently removed Agent request-default exception
is governed by the 2026-09-21 amendment above.

## Context

ADR-121 gives each selected Memory provider private authority over its own
propositions, revisions, vectors, and corpus lifecycle. Core does not read that
schema or turn private propositions into canonical branes. The accepted surface
exposes observation, recall, and revectorization, but explicitly excludes
editing, forgetting, and a GUI.

That omission leaves a visible-governance gap. A user can authorize Memory and
receive recalled context but cannot inspect what the selected provider retained
or stop one retained proposition from participating in future recall. Direct
Shell access to the plugin database would break private-corpus ownership and
plugin communication. Reusing semantic recall as inventory would hide items,
call an embedding provider, and confuse relevance with durable custody.

The admission gate is met. The Memory provider, Core local-operator surface,
and bundled Shell are concrete consumers; inspection and forgetting change
content disclosure, durable private state, provider-database access mode,
concurrency, and HTTP authority; physical deletion, Core-owned Memory, generic
plugin dispatch, and bounded provider-owned management have different
tradeoffs; ADR-121 explicitly excludes the requested behavior; and the choice
is independent of one SQL schema or dialog implementation.

## Decision

Branespace admits two exact provider-owned Memory management contracts:

```text
capability             contract
memory.items.query     memory.items.query.v1
memory.item.forget     memory.item.forget.v1
```

Both are `high` risk and stewarded by `ai.branespace.core.memory`. The steward
declares schemas and semantics but has no corpus, provider handler, or private
database. The selected Memory plugin owns the implementation and the meaning
of its private item identities.

A **saved Memory item** here is one current provider-private proposition. It is
not a Core brane, portable user record, conversation message, model fact, or
universal Memory identity. Its handle is meaningful only with its exact
provider, private corpus scope, and current revision.

### Bounded Inspection

`memory.items.query.v1` is a read-only, keyset-paginated inventory over one
exact active provider's private corpus. A request carries a limit of at most
fifty, an optional bounded local search string, and an optional opaque cursor.
A response carries at most fifty current active items, each with only its
opaque item id, private scope id, current revision, retention-order value, and
bounded proposition text, plus an optional next cursor.

The current revision and retention-order value are positive integers no greater
than `9,007,199,254,740,991`, the largest integer represented exactly across
the Python Core and JavaScript Shell boundary.

Ordering is deterministic and provider-owned. A cursor is disposable paging
state, not authority or a durable Core identity. The host validates the closed
response and aggregate byte bound before release. Inspection performs no model
inference, embedding, network request, vector disclosure, relevance scoring,
or cross-provider merge. Search remains inside the selected local provider and
cannot widen response bounds.

Core supplies the existing sealed `memory.provider_database.transaction.v1`
facet in `read` mode for the exact provider, artifact, contract, and migrations.
Only that operation-scoped facet crosses the runtime boundary. Core neither
queries private tables nor persists item text, item ids, cursors, vectors,
scores, or search text.

### Logical Forget

`memory.item.forget.v1` targets one exact opaque item and private scope at one
expected current revision. It carries one caller-supplied bounded action id for
provider-private idempotency. The action id is one canonical lowercase
hyphenated UUID string, and the expected revision is a positive integer no
greater than `9,007,199,254,740,991`. The provider applies the command
transactionally through the same sealed database facet in `write` mode.

Successful forget creates a durable provider-private content-free tombstone
and makes that exact item immediately ineligible for inventory, recall, and
later revectorization source, catch-up, coverage, and promotion checks. Replay
of the observation that originally created the same item cannot remove the
tombstone or resurrect it. A later distinct observation may retain a new item;
this decision creates no permanent semantic suppression rule over future user
input.

The initial contract does not race a live shadow-generation build. The provider
atomically returns `revectorization_in_progress` while the exact corpus has a
`requested`, `building`, or `ready` revectorization. This narrow rejection keeps
promotion from reviving forgotten material until a later decision defines
forget catch-up semantics. Other closed outcomes distinguish committed,
already-forgotten, missing, and revision-conflicting requests without exposing
private diagnostics.

Forget is not physical deletion or forensic erasure. Existing revisions,
vectors, SQLite pages, backups, snapshots, exported copies, model-provider
copies, and operating-system remnants are outside its claim. Product language
must say **Forget**, explain removal from active Memory use, and must not call it
permanent deletion.

### Authority, Idempotency, And Uncertainty

These capabilities remain excluded from generic HTTP capability invocation.
Only dedicated local-operator application operations may reach them. Each
operation resolves and revalidates one exact active handler-backed provider,
contract sidecar, activated artifact, migration set, and provider-database
binding before handler entry and while the operation-scoped runtime fence is
held.

Authority-verified `local.http` may query inventory. Forget additionally
requires an exact item, scope, revision, and action id. The HTTP bearer remains
origin authority rather than a capability grant or generic plugin dispatcher.
The provider-private action record supplies effect idempotency without putting
Memory content or item identity into Core's generic idempotency ledger.

A provider exception, database commit ambiguity, or lost response after the
write is `outcome_unknown`; Core and the Shell do not guess or automatically
retry. A subsequent bounded inventory read may prove the exact revision is no
longer active. If it cannot prove the result, the user may deliberately retry
the same logical action, which the provider reconciles idempotently.

All HTTP responses are `Cache-Control: no-store`. Authority verification
precedes private state access. URLs, logs, errors, Core events, traces, status,
and diagnostics contain no proposition text, item id, scope id, cursor, vector,
score, or content digest. Errors are bounded and secret-free.

### Shell Presentation

The 2026-09-19 ADR-153 amendment replaces the former compiled Memory and Brave
manager convention. `Settings -> Modules` derives generic settings and credential
forms from exact activated declarations. Custom managers, including Memory,
belong to the owning plugin and execute as verified sandboxed views. Backend
activation never grants same-realm `bundled-trusted` execution or effect authority.

The host owns navigation, dialog chrome, focus, safe-mode unloading, lifecycle
fences and destructive confirmation. The Memory view requests only declared
query and forget operations. It receives no HTTP bearer, route client, plugin
runtime object, database handle, permission writer or private action identity.
Before forget confirmation the host obtains the exact item text, scope and
revision from the typed inventory response; frame-supplied confirmation copy
cannot replace that evidence. The host retains at most eight uncertain forget
actions across view closure in the same session and exact release. Explicit
reconciliation reuses the same action identity even when the item disappears
from active inventory. Session replacement or release drift ends that custody.

Credentials use ADR-074's exact host-owned ceremony. Plugin views receive no
connection id, secret ref, vault, stored value or credential input. The host
clears submitted values from retained UI state and accepts only the bounded
`completed`, `not_applicable`, or `required` managed-profile reconciliation state;
that state conveys no preset id or revision, provider selection, secret or ref,
diagnostic detail, generic callback or profile-mutation authority.

No compiled Agentic Engine settings manager or exact Engine dependency remains.
ADR-123's computer-delegation policy and ADR-159's explicit construction selection
are generic contract surfaces, independently available from plugin managers.
The plugin owns its configuration schema, defaults and semantics; the host may
render that schema through the same generic editor used for every plugin.
The installed-view lane does not admit a generic trusted-route client,
arbitrary `plugin_id + payload` dispatch or access to another plugin's facade.

## Alternatives Considered

- **Expose the private database to the Shell or Core.** Rejected because it
  breaks plugin ownership, couples both consumers to one schema, and creates a
  second interpretation of private Memory truth.
- **Use semantic recall as the manager.** Rejected because recall is
  relevance-ranked, incomplete, embedding-dependent, and lacks stable item and
  revision authority.
- **Physically delete revisions and vectors.** Rejected because provenance,
  observation replay, revectorization, SQLite remnants, and backups make that
  claim false and unsafe in the initial slice.
- **Add editing now.** Rejected because honest editing needs new revision
  provenance, embedding, optimistic concurrency, generation catch-up, and old
  revision-retention semantics.
- **Add one generic management action.** Rejected because disclosure and
  mutation require different access modes and an opaque dispatcher would
  bypass closed contracts.
- **Load plugin-supplied code in the Shell realm.** Rejected. ADR-153 now supplies
  a separate verified sandboxed-view lane, preserving host custody and consent.

## Consequences

Users can inspect propositions an active Memory provider currently uses and
withdraw an exact item from future active use without making Core the owner of
private Memory. The cost is two exact contracts, one provider-private
tombstone/idempotency lifecycle, bounded dedicated HTTP operations, and an
plugin-owned manager under ADR-153. Generic declaration-driven host forms
present settings and credentials without exposing transport or secret authority
to plugin code.

Editing, consolidation, portable/public Memory, whole-corpus purge, provider
uninstall erasure, backup deletion, disabled-provider recovery, cross-provider
inventory, semantic suppression of future observations, and
forensic erasure remain outside this decision.
