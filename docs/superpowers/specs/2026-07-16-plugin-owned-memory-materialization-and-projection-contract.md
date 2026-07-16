# Plugin-Owned Memory Materialization And Projection Contract

Date: 2026-07-16

Status: Proposed normative companion to ADR-120

Authority: while ADR-120 is Proposed, this document is review material only.
If ADR-120 becomes Accepted, this exact file supplies only the closed v1
records, bounds, algorithms, failure semantics, and conformance requirements
within that ADR's scope.

Governing decision: ADR-120.

## 1. Closed V1 Profile

V1 is explicit, local, CLI-only, and synchronous at each plugin call. One
operation binds one semantic provider, one projection provider, one scope
brane, one logical store, and one store generation. One plugin release may
fill both provider roles, but their provider identities, capability handlers,
contracts, authority, and transactions remain distinct.

The operation command is:

```text
kernel.memory_items.materialize
```

The content-free read-only query is `kernel.memory_items.status`; it accepts one
canonical operation id and performs only the fold in Section 7. Projection
authority grant/revoke commands are fixed in Section 3.

It accepts only host-authored `local.cli` origin, `direct_command` authority,
and `local.node.operator` attribution. The operator or trusted CLI composition
supplies explicit semantic-provider, projection-provider, store, and generation
identities. There is no default, fallback, fan-out, replacement, or HTTP
variant.

The high-risk capabilities and exact ADR-117 packages are:

```text
memory.materialize  memory.materialize.v1
memory.project      memory.project.v1
```

The package schema identities are:

```text
memory.materialize.request.v1
memory.materialize.response.v1
memory.project.request.v1
memory.project.response.v1
```

Their semantic-profile identities are
`memory.materialize.semantics.v1` and `memory.project.semantics.v1`.

Each ADR-117 request and response schema is one closed structural superset.
ADR-117's schema language has no `oneOf`, nullable union, or conditional
required fields, and its requirement `accepts` list is alternative rather than
conjunctive. Branch-only records therefore use closed arrays with cardinality
zero or one. The dedicated coordinator performs a second exact
semantic-branch validation:

```text
memory.materialize request/response: phase = propose | continue
memory.project request/response:     operation = readiness | deliver
```

Wrong-phase array cardinality, enums, fields, or values fail before an effect.
Both branches of a capability are bound to one provider, artifact, handler,
package, and package digest and evolve atomically under that package version.

Every generic local CLI capability invocation and ADR-040 generic HTTP
preflight/invocation rejects both capabilities after only enough bounded syntax
to identify the capability and before home/database access, runtime loading,
content decoding, grant reads, handler lookup, idempotency reservation, event
append, or plugin execution.

V1 does not include retrieval, preview, reveal, suppression, purge, physical
deletion, models, agent integration, remote projection, automatic recovery, or
background work.

## 2. Common Validation And Digest Rules

Every record below is closed. Unknown, duplicate, missing-required, padded, or
wrong-typed fields are invalid. Every string is a Unicode-scalar sequence.
Byte limits are measured after UTF-8 encoding. Integers are non-boolean signed
64-bit values. JSON values follow `branespace.canonical_json.v1`.

Identifiers are non-empty, unpadded, printable Unicode strings of at most 256
UTF-8 bytes unless a narrower grammar is stated. Plugin, provider, capability,
contract, type, role, store, and generation identities use their owning
lowercase dotted-identifier grammar. A digest is exactly
`sha256:<64 lowercase hexadecimal>`.

New digests use:

```text
"sha256:" || lowercase_hex(
  sha256(utf8(domain) || 0x00 || branespace.canonical_json.v1(value))
)
```

The v1 domains are:

```text
branespace.memory.materialize.request.v1
branespace.memory.materialize.proposal.v1
branespace.memory.materialize.binding.v1
branespace.memory.materialize.direct_authority.v1
branespace.memory.project.payload.v1
branespace.memory.project.delivery_key.v1
```

The project authority-scope digest is not a new domain-separated digest. It is
the existing scoped-permission digest: `sha256:` plus SHA-256 of the exact
canonical-JSON scope bytes, as required by ADR-079 and the generic scoped-grant
store. No record includes its own digest recursively. The final package digests
and canonical positive/negative vectors must be added before ADR-120 can become
Accepted.

Each materialization or receipt reconciliation shares this Core-query budget
across its attribution sentinel and exact-operation candidate query:

```text
elapsed cooperative deadline  5 seconds
SQLite progress callbacks      5,000 at 100 opcodes each
rows crossing data layer       at most 1 sentinel + 2 candidates
```

Result cardinality is bounded but, without a new semantic index, successful
absence may scan the full event-type family inside SQLite. Deadline,
interruption, or query uncertainty is never absence: it yields the applicable
canonical/receipt outcome-unknown result and no append or plugin redispatch. V1
accepts this cost to avoid new lifecycle state; a later non-authoritative
performance index may optimize the same canonical-event fold.

An `anchor` is exactly:

```text
target_type  "brane" | "event" | "object"
target_id    valid existing identity for that target type
```

The operation has exactly one scope anchor whose target type is `brane` and
zero to eight ordered unique source anchors. The host proves every target
exists and is structurally valid before proposal dispatch and canonical commit.
Source order participates in request and proposal digests.

`memory.item.content.v1` is exactly:

```text
schema_id    "memory.item.content.v1"
text         1..8,192 UTF-8 bytes
utf8_bytes   exact positive encoded byte count
media_type   "text/plain;charset=utf-8"
```

No normalization, trimming, newline rewriting, or whitespace folding occurs.

An exact contract reference is:

```text
contract_steward_plugin_id
contract_id
contract_digest
```

An exact provider-role binding is:

```text
provider_id
provider_plugin_id
capability_name
activated_manifest_digest
runtime_artifact_revision
contract                    exact contract reference
```

The semantic source provides `memory.materialize` with the exact source
compatibility reference and artifact sidecar; it does not declare the steward's
package. Its active manifest requires `memory.project` through exactly one
requirement whose `accepts` contains the exact project package. The selected
project source independently provides `memory.project` with its exact source
compatibility reference and artifact sidecar. The current mounted generation
must freshly prove each exact descriptor, current provider/capability handler
slot, artifact bytes, and sidecar. Mounted-generation identity is ephemeral and
is neither durable binding data nor digest input.

Call eligibility is the exact intersection of the trusted steward package and
digest, each provider source's compatibility reference, its matching
staged-artifact sidecar, active artifact/current handler slot, the semantic
consumer's exact project requirement, the fixed persistence observation, and
the scoped grant where required. None substitutes for another.

## 3. Authority And Materialization Binding

`memory.project.authority_scope.v1` is exactly:

```text
schema_version              1
provider_id
provider_plugin_id
contract_steward_plugin_id
contract_id                 "memory.project.v1"
contract_digest
store_id
generation_id
scope                       exact brane anchor
```

The durable scoped-grant key uses:

```text
caller_plugin_id            semantic provider plugin id
capability_name             "memory.project"
risk_class                  "high"
authority_scope_schema_id   "memory.project.authority_scope.v1"
authority_scope_digest
```

The trusted local lifecycle commands are:

```text
kernel.memory_projection.authority.grant
kernel.memory_projection.authority.revoke
```

Both admit only host-authored `local.cli`, `direct_command`, and
`local.node.operator`. Their typed inputs are the semantic provider id, project
provider id, scope brane id, store id, and generation id. The host resolves the
active plugin identities, exact package references and sidecars, requirement,
risk, and project authority scope; callers supply neither raw scope JSON nor a
digest. Grant and revoke use the existing scoped-permission service and its
`kernel.permission.scoped_granted` / `kernel.permission.scoped_revoked` facts.
They create no Memory-specific grant state, invoke no provider, and disclose no
content. Missing, ambiguous, inactive, or drifted selections fail closed.

Matching is exact; there are no wildcard stores, generations, scopes, provider
families, contract ranges, or inherited grants. The exact two source
compatibility references, materialization declaration, project requirement and
its `accepts`, project declaration, sidecars, grant, provider/handler/artifact,
store, generation, and scope are revalidated before readiness and delivery. A
final scoped-grant read inside the provider transaction participates in the
authorization linearization defined in Section 6.

The grant is not required for proposal or canonical commit: direct operator
authority may create the item with projection pending. It must be active before
the fresh continuation is invoked and at every project gate. Missing or revoked
authority leaves the canonical item pending and invokes no continuation or
project handler after that commit.

The fixed persistence observation nested in direct authority is exactly:

```text
capture_intent       "explicit"
persistence_mode     "persistent_local"
decision             "allow"
```

The host derives this record only for the typed local CLI command in a known
persistent-local execution mode. Incognito, ephemeral, retention-denied,
remote-only, policy-bearing unknown, or otherwise unknown execution modes fail
before proposal dispatch. V1 does not accept plugin- or caller-authored policy
fields and creates no policy registry.

`memory.materialize.direct_authority_scope.v1` is exactly:

```text
schema_version                  1
command                         "kernel.memory_items.materialize"
origin                          "local.cli"
initiator_kind                  "local_operator"
initiator_id                    "local.node.operator"
operation_id                    canonical lowercase UUIDv4
semantic_provider_id
semantic_provider_plugin_id
scope                           exact brane anchor
request_digest
project_authority_scope_digest
persistence_observation         complete fixed record above
```

It is host-derived one-attempt authority, not a stored permission grant,
reusable handle, or delegation.

Before proposal dispatch, before object put, and inside the canonical
transaction before graph write, the host revalidates the typed command, origin,
initiator, exact request/binding, fixed persistence observation, semantic
provider descriptor, current provider/capability handler slot, manifest,
verified artifact bytes, materialization sidecar, and anchor existence. Unknown
or changed evidence fails before the next effect.

`memory.materialization.binding.v1` is exactly:

```text
schema_id                       "memory.materialization.binding.v1"
operation_id
command
origin
initiator_kind
initiator_id
scope
semantic_provider               exact memory.materialize role binding
project_provider                exact memory.project role binding
store_id
generation_id
direct_authority_scope          complete exact direct scope
direct_authority_scope_digest
project_authority_scope         complete exact project scope
project_authority_scope_digest
```

Store and generation are explicit lowercase dotted identifiers, each 1..128
UTF-8 bytes, sealed before proposal dispatch. They are not plugin output,
database paths, current-default labels, or lineage aliases. V1 binds one
generation permanently; rollover, rebuild, replacement, and custody lineage
are absent.

The binding digest uses the binding domain and the complete binding record.
The request digest uses the request domain and the exact `propose` request.
Once a materialization event exists, changed request or binding data under its
operation id is conflict. A decline or crash before canonical commit leaves no
durable correlation, so the host cannot prove changed UUID reuse; CLI guidance
requires retrying unchanged.

The CLI creates a UUIDv4 operation id when omitted, emits and flushes it before
plugin execution, and accepts the same id for an explicit retry. The operation
id is not a canonical item id, command-authority token, or proof of callback
uniqueness.

## 4. Materialization Package

### 4.1 Propose branch

The exact `propose` request is:

```text
schema_version      1
phase               "propose"
operation_id
content             memory.item.content.v1
scope               exact brane anchor
sources             ordered anchor array
canonical_evidence  [] exactly
```

The structural response always carries:

```text
schema_version     1
phase              "propose"
outcome            "declined" | "proposed"
reasons            zero-or-one reason array
proposals          zero-or-one exact-proposal array
projection_bodies  [] exactly
```

For `declined`, `reasons` contains exactly one
`not_applicable` or `unsupported_content` value and `proposals` is empty. For
`proposed`, `reasons` is empty and `proposals` contains exactly one proposal.
Decline is a transient provider decision and creates no durable terminal fact.

The exact proposal is:

```text
schema_version           1
content_object_intent
item_brane_intent
content_relation_intent
scope_relation_intent
source_relation_intents
```

`content_object_intent` is:

```text
local_ref    "content"
role         "memory.literal_content"
content      exact request content
```

`item_brane_intent` is:

```text
local_ref    "item"
brane_type   "core.memory.item"
```

`content_relation_intent` is:

```text
local_ref       "item_content"
relation_type   "core.memory.item.has_content_object"
item_ref        "item"
content_ref     "content"
```

`scope_relation_intent` is:

```text
local_ref       "item_scope"
relation_type   "core.memory.item.in_scope"
item_ref        "item"
scope           exact request scope
```

`source_relation_intents` has exactly one entry per request source in the same
order. Entry index `N`, starting at zero, is:

```text
local_ref       "item_source." + decimal N
relation_type   "core.memory.item.has_source"
item_ref        "item"
source          exact request source at N
```

The plugin authors and returns every intent. The host does not synthesize a
proposal after decline or from the request alone. The v1 contract deliberately
admits only this interoperable explicit-memory topology; a strategy needing
another canonical shape requires a new contract version.

The host validates exact fidelity, references, stewardship, target existence,
bounds, and generic graph invariants. The canonical relations use
`schema_version=1`, `weight=1.0`, and these ordered participants:

| Relation | Position 1 | Position 2 |
| --- | --- | --- |
| content | role `item`, local item brane | role `content`, local object |
| scope | role `item`, local item brane | role `scope`, external brane |
| source | role `item`, local item brane | role `source`, external anchor |

The proposal contains no durable id, timestamp, provider, route, grant,
authority decision, store, generation, path, database value, transaction,
callback, receipt, or lifecycle claim.

### 4.2 Canonical transaction and evidence

The proposal callback is side-effect-free and replay-safe. It may execute more
than once for concurrent retries. Return or raise revokes its entire
operation-scoped context before object or database work.

The host writes the content object first. It then enters the existing Core
`SQLiteUnitOfWork`, which begins `BEGIN IMMEDIATE`. Before any graph write, one
data-layer lookup first runs a DB-side `EXISTS ... LIMIT 1` attribution sentinel
for that event type, then selects at most two raw rows for the exact canonical
JSON `operation_id`. The sentinel proves every same-type payload has exactly one
top-level canonical UUIDv4 operation id, including duplicate-member rejection.
The coordinator strictly materializes each candidate before folding:

1. zero events permits the graph and materialization append;
2. one exact complete event with matching request and binding is replay and
   creates nothing; and
3. a changed digest, partial graph, or second matching event blocks.

Zero is absence only after the sentinel succeeds. An ambiguous family row,
selected unreadable/malformed candidate, or second candidate is inconsistent
canonical evidence and blocks. Query/deadline/interruption failure or uncertain
truncation is `canonical_outcome_unknown`: it permits no append or redispatch
but does not alter the durable fold. At most one sentinel row plus two
candidates cross the data-layer boundary; no application-level family scan
occurs.

The first case atomically creates:

- one `core.memory.item` brane and its generic creation event;
- one content relation, one scope relation, and zero to eight source relations,
  each with its generic creation event; and
- one `kernel.memory.item.materialized` event.

All graph and materialization events use the semantic provider plugin id as
`actor_id`. The materialization event source is `kernel.memory`. Its exact
payload is:

```text
schema_version                 1
operation_id
request_digest
proposal_digest
binding                       complete memory.materialization.binding.v1
binding_digest
initiator_kind
initiator_id
origin
item_id
item_created_event_id
content_object_id
content_object_bytes
content_relation_id
scope_relation_id
source_relation_ids           ordered
scope                         exact anchor
sources                       ordered anchors
payload_persisted             false
```

The payload contains no content text. The complete binding is persisted so a
fresh process can reconstruct exact provider, artifact, package, authority
scope, store, and generation identity. The materialization event's own id is
read from the event envelope rather than copied into its payload.

An object written before a failed or losing graph transaction may remain
unreferenced. It is non-canonical residue. No v1 operation projects it or calls
it deleted.

Strict readback requires exactly one event and verifies the item, every
relation, every generic source event, object identity and size, scope, ordered
sources, complete binding, and all digests. Exact canonical replay is based on
that first committed evidence, not on a later callback result. A second
materialization event is always blocked.

### 4.3 Continue branch

The exact `continue` request is:

```text
schema_version      1
phase               "continue"
operation_id
content             integrity-checked canonical memory.item.content.v1
scope               canonical scope
sources             canonical ordered sources
canonical_evidence  array containing exactly one evidence record
```

`canonical_evidence` is:

```text
item_id
item_created_event_id
content_object_id
materialization_event_id
content_relation_id
scope_relation_id
source_relation_ids
request_digest
proposal_digest
binding_digest
```

The exact response is:

```text
schema_version     1
phase              "continue"
outcome            "projection_ready"
reasons            [] exactly
proposals          [] exactly
projection_bodies  array containing exactly one memory.item.projection.v1
```

`memory.item.projection.v1` is:

```text
schema_id                  "memory.item.projection.v1"
item_id
content_object_id
materialization_event_id
content                    exact canonical memory.item.content.v1
scope                      exact canonical scope
sources                    exact canonical ordered sources
```

Immediately before continuation the host freshly revalidates typed-command
admission, origin and initiator, the bound fixed persistence observation, the
semantic provider's active descriptor, manifest digest, verified artifact
bytes, materialization sidecar, current handler registered for the exact
provider/capability slot, and active exact project grant. A fresh process-local
callable identity is permitted when that exact slot is registered from the same
artifact. The host also reads
the canonical object, verifies its address, bytes, size, content record, graph,
and all binding digests. Failure leaves projection pending and invokes neither
semantic nor project provider.

The continuation receives no proposal object, phase-one context, route,
provider identity, store, generation, grant, database, path, writer, or
callback. The host validates exact canonical fidelity. Repeating it from the
same evidence must produce byte-identical canonical projection data; a changed
payload digest later conflicts.

## 5. Projection Package

`memory.project.request.v1` and `memory.project.response.v1` are closed
structural supersets whose exact branches follow.

Before readiness and again before any projection content crosses into the
delivery handler, the host revalidates the project provider's exact descriptor,
current provider/capability handler slot, manifest, verified artifact bytes,
project sidecar, the semantic plugin's exact requirement, the bound fixed
persistence observation, active scoped grant, store/generation, and provider
database identity. Any drift or unreadable evidence fails before that call.

### 5.1 Readiness branch

The request is:

```text
schema_version  1
operation       "readiness"
store_id
generation_id
deliveries      [] exactly
```

The response is:

```text
schema_version     1
operation          "readiness"
outcome            "ready" | "unavailable"
store_id
generation_id
acknowledgements   [] exactly
```

The request contains no item identity, content, source, projection body, or
query. `ready` is accepted only with facet state `known_read` bound to the
host-derived database identity and matching private inventory observation.
Readiness is advisory; delivery repeats inventory validation in its write
transaction.

### 5.2 Delivery identity and branch

The payload digest uses the projection-payload domain over the exact
`memory.item.projection.v1` record.

The stable delivery-key value is:

```text
operation_id
item_id
content_object_id
materialization_event_id
semantic provider id, plugin id, manifest digest, artifact revision,
  contract steward/id/digest
project provider id, plugin id, manifest digest, artifact revision,
  contract steward/id/digest
store_id
generation_id
```

The delivery key uses the delivery-key domain over that value. The payload
digest is not an input.

The exact request is:

```text
schema_version  1
operation       "deliver"
store_id
generation_id
deliveries      array containing exactly one delivery record
```

The delivery record is:

```text
delivery_key
payload_digest
item_id
content_object_id
materialization_event_id
projection_body       memory.item.projection.v1
```

The exact response is:

```text
schema_version     1
operation          "deliver"
outcome            "committed" | "already_committed" | "conflict"
store_id
generation_id
acknowledgements   array containing exactly one acknowledgement record
```

The acknowledgement record is:

```text
delivery_key
payload_digest
```

Inside one provider-private write transaction the provider first reads and
matches its current inventory row for the exact store and generation. No
mutation is allowed before that same-transaction observation. It then applies:

```text
absent delivery key, any digest       -> mutate projection and store key+digest
same delivery key, same digest        -> no mutation; exact replay
same delivery key, different digest   -> no mutation; conflict
```

The delivery-key row and every projection mutation are atomic. `committed` is
valid only with sticky `known_committed`; `already_committed` only with sticky
`known_replay`; and `conflict` only with a known no-mutation conflict.
Provider output cannot override facet evidence.

### 5.3 Normalized projection receipt

After a matching known commit or replay, the host normalizes both positive
provider outcomes to `projected`. It never persists the raw acknowledgement.

The source is `kernel.memory`, the actor is the project provider plugin id, and
the event type is
`kernel.memory.projection.receipt.recorded`. Its exact payload is:

```text
schema_version                 1
operation_id
delivery_key
payload_digest
delivery_outcome          "projected"
item_id
content_object_id
materialization_event_id
binding_digest
project_provider_id
project_provider_plugin_id
project_runtime_artifact_revision
project_contract_steward_plugin_id
project_contract_id
project_contract_digest
store_id
generation_id
payload_persisted         false
```

In one existing Core `BEGIN IMMEDIATE` transaction, the same bounded lookup
first proves receipt-family operation-id attribution with a DB-side sentinel,
then returns at most two raw candidates for the exact operation id. The
coordinator strictly materializes them and validates the derived delivery key.
Zero is absence only after the sentinel succeeds. One exact receipt prevents
another append. An ambiguous family row, mismatched key,
partial/malformed/unreadable candidate, or second candidate blocks as
inconsistent evidence. Query/deadline/interruption failure or uncertain
truncation is `receipt_outcome_unknown`: it permits no append or redispatch but
does not alter the durable fold. Concurrent writers therefore create exactly
one receipt, although a losing attempt may already have invoked or replayed the
provider.

Once the provider-private transaction has sticky known commit/replay evidence,
the receipt append proceeds even if the project grant is revoked afterward.
That event records a completed previously authorized effect; revocation blocks
new provider disclosure or mutation, not truthful audit evidence.

The receipt qualifies only exact delivery. It proves no searchability, rank,
coverage, hidden-copy absence, containment, or provider honesty.

## 6. Restricted Provider Database Facet

The exact facet identity is
`memory.project.provider_database.transaction.v1`. It exists only on a
dedicated Memory project provider context for the selected `memory.project`
handler. It is absent from generic `ProviderInvocationContext`, the semantic
materialize context, every other capability, and every public DTO.

The context exposes one synchronous method:

```text
with_own_database(work) -> exact inert result
```

It may be called exactly once. `work` executes on the invoking thread and
receives a facade valid only during that call. Re-entry, recursion, another
thread, retention, a second call, or use after return fails closed.

Read mode exposes:

```text
confirm_inventory(sql, parameters)
```

Write mode adds:

```text
observe_delivery(sql, parameters)
execute(sql, parameters)
```

The host chooses read mode for readiness and write mode for delivery. The
provider cannot request mode or transaction control. SQL and parameters use
exact built-in values. Results and the final `work` value must be exact built-in
inert scalars, tuples, lists, or string-keyed dictionaries. A delivery `work`
result is the exact response outcome `committed`, `already_committed`, or
`conflict`; the handler response must match it. Subclasses,
iterators, properties, callbacks, lazy values, cycles, and repeated containers
are rejected before copying.

The security maxima are:

```text
busy timeout                 250 ms
elapsed cooperative deadline 5 seconds
statements                   8
aggregate SQL bytes          4,096
parameters                   24
aggregate parameter bytes    131,072
returned cells               64
returned bytes               131,072
affected rows                32
database growth              1,048,576 bytes
SQLite progress callbacks    5,000 at 100 opcodes each
inert result depth/items      8 / 128
inert result bytes            131,072
```

These are upper security and interoperability bounds, not tuning defaults.
They include host-executed post-commit readback of retained provider-authored
queries. Relaxing one changes the v1 facet contract.

Before exposure, the host verifies:

- exact selected provider/plugin identity and capability;
- activation manifest and staged artifact revision;
- exact project contract sidecar and current handler;
- existing regular no-follow provider database identity;
- complete managed migration ledger;
- foreign keys, structural integrity, bounded busy policy, and validated
  rollback-journal `DELETE` mode; and
- current exact scoped project grant and binding.

Runtime never creates or migrates the provider database.

The SQLite authorizer permits bounded `SELECT`, `INSERT`, `UPDATE`, and
`DELETE` against provider-owned `main` tables except the managed migration
ledger. It denies transaction/savepoint control, DDL, ledger access,
`ATTACH`/`DETACH`, temporary database access, every `PRAGMA` and table-valued
pragma, extension/UDF loading, schema writes, backup, serialization, and
journal-mode mutation.

The sticky facet state is:

```text
unused -> in_flight
       -> known_read
        | known_committed
        | known_replay
        | known_conflict
        | failed
        | outcome_unknown
```

`known_read` binds database identity, provider/plugin/artifact, store,
generation, and normalized inventory. Delivery states additionally bind the
operation, key, requested digest, exact in-transaction authority observation,
and the observations below.

`confirm_inventory` must be the first and exactly one facade operation that
precedes every write-mode `observe_delivery` or `execute`. It runs one
provider-authored SELECT and accepts exactly one normalized three-cell row:

```text
store_id
generation_id
state          "current"
```

The facet validates the row against the sealed store and generation, records
the observation, and only then enables the remaining facade methods. A missing
row, extra cell, wrong value, second confirmation, or attempted earlier
read/mutation fails closed. The provider owns the query and table schema; the
host owns the normalized result and call order. This closes the
readiness-to-write gap without teaching the host the provider's schema.

In write mode, `observe_delivery` is next. It runs a provider-authored SELECT
that the authorizer proves reads at least one provider-owned `main` table and
returns zero rows or exactly one normalized two-cell row:

```text
delivery_key
payload_digest
```

More rows/cells, another key, an invalid digest, or a query with no real table
read fails. The exact SQL and parameters are retained internally for readback.
The only legal call grammars are:

```text
absent
  -> one or more effectful execute calls
  -> a second invocation of the same retained query and parameters returns
     exact key + requested digest
  -> work result "committed"

exact key + requested digest
  -> no execute
  -> work result "already_committed"

exact key + different digest
  -> no execute
  -> work result "conflict"
```

The committed branch invokes `observe_delivery` exactly twice. Replay and
conflict invoke it exactly once. No extra observation is permitted inside
`work`; the later host-owned post-commit readback is not a facade invocation.

Any other order, zero affected rows on the committed branch, mutation on a
replay/conflict branch, or response/work/evidence disagreement fails closed.
All `execute` calls, including the provider-owned delivery-key write and its
projection writes, share the one private transaction. The host thereby proves
their atomic transaction and key/digest observation, not the semantic quality
or completeness of the provider-owned projection.

The facade is revoked before transaction end. After `work` returns and before
private commit, the host revalidates database identity, project artifact,
current provider/capability handler slot, binding, and re-derives the fixed
persistence observation, then performs one final exact scoped-grant snapshot
read. That final read and observation check is the authorization linearization
point for private mutation. A revocation committed before the read prevents the
effect and rolls back; one committed after the read is late for this admitted
attempt. A clean readiness read records `known_read` only after transaction end.
Replay/conflict becomes known only from the exact first observation plus zero
mutation. The committed branch becomes `known_committed` only after commit and
an existing-only readback, against the same database identity, repeats the
retained inventory query and delivery query and finds the exact key/digest.
Commit or readback uncertainty poisons and closes the connection as
`outcome_unknown`; no rollback claim is made.

Deadline checks and SQLite progress interruption cover cooperative and
SQLite-interruptible work only. The facet cannot hard-cancel ordinary
non-cooperating Python and is not containment against a trusted plugin using
ambient process authority.

## 7. Reconciliation, Retry, And Status

Before any plugin call, the coordinator reads and strictly validates
materialization and receipt evidence for the operation id.

The exact fold is:

1. No materialization event and no receipt means no canonical item.
2. Exactly one complete event and graph with matching request/binding means
   canonical materialization.
3. A second materialization event, any mismatch, partial graph, malformed
   payload, missing object, or unreadable evidence is `blocked`.
4. Any receipt without exactly one complete matching materialization is
   `blocked`.
5. Canonical materialization without a receipt is
   `materialized_projection_pending_or_unknown`.
6. Canonical materialization plus exactly one matching normalized receipt is
   `materialized_projected`.
7. A second receipt or any receipt mismatch, partial payload, malformed value,
   or unreadable evidence is `blocked`.

When materialization is absent, a retry may call `propose` again. Inside the
canonical transaction it refolds before writing, so competing proposal calls
cannot both commit. If exact materialization already exists, proposal and graph
creation are skipped.

When the receipt is absent, the host performs all fresh continuation and
projection gates above. Provider uncertainty retries only the same exact
binding, delivery key, and payload digest. A prior private commit produces
`already_committed`/`known_replay` without another projection effect. A changed
continuation payload conflicts. If the exact receipt exists, both plugins are
skipped during initial reconciliation. An exact receipt found only in the later
append transaction prevents a duplicate receipt but does not imply that this
attempt skipped provider invocation.

An exact historical receipt remains truthful if a later grant is revoked or a
plugin becomes unavailable. For an item still pending, missing exact artifact,
sidecar, current handler slot, grant, matching fixed persistence observation,
database, store, or generation prevents new work; no default or compatible
successor resumes it.

Unknown Core graph or receipt commit is read back before any corresponding
redispatch. Confirmed absence may retry; unknown, partial, or conflicting
evidence may not. There is no automatic startup recovery, event subscriber,
outbox, worker, lease, liveness record, or elapsed-time takeover.

After both lookups complete, the successful read-only status result contains
only:

```text
operation_id
state
item_id | null
content_object_id | null
materialization_event_id | null
projection_receipt_event_id | null
semantic_provider_id | null
project_provider_id | null
store_id | null
generation_id | null
```

If either lookup has query/deadline/interruption uncertainty, the query returns
fixed `status_unavailable` and no status record. It never maps uncertainty to
not-materialized, pending, or blocked and never mutates state.

It reveals no text, provider row, SQL, path, raw event payload, grant payload,
or error detail and performs no repair or plugin call. Existing bounded local
event inspection and direct SQLite access may also expose the metadata stored
in the canonical event payloads; this contract makes no new metadata-redaction
claim.

## 8. Fixed Outcomes And Non-Disclosure

The bounded command outcomes are:

```text
command_denied
request_invalid
binding_unavailable
authority_denied
declined
proposal_invalid
canonical_outcome_unknown
canonical_blocked
materialized_projection_pending_or_unknown
materialized_projected
projection_conflict
provider_failed
provider_outcome_unknown
receipt_outcome_unknown
status_unavailable
```

No non-success outcome includes provider exception text, SQL, parameters,
SQLite diagnostics, paths, tracebacks, locals, content, or query data.

Literal content may persist only in the local content-addressed object store,
including the canonical object and disclosed unreferenced residue, and in the
selected projection provider database. Materialization and receipt events,
generic brane/relation events, authority scopes, grants, traces, command
results, diagnostics, and logs remain content-free. Object and digest values
are correlation-sensitive metadata, not literal content.

## 9. Decision Acceptance Prerequisites

ADR-120 may not become Accepted until this companion contains the final
`memory.materialize.v1` and `memory.project.v1` semantic-profile bytes, closed
ADR-117 structural schemas, package digests, canonical vectors, exact branch
rules, and fixed failure catalog, and architecture review agrees those records
are coherent. Review must also agree that the implementation boundary can
remain outside `branespace/kernel/**` and needs no Memory-specific Core table.
Executable acceptance matrices, implementation tests, package inspection,
rollout gates, and release evidence belong in a later supporting acceptance
record and do not become decision authority through this companion.

Module layout below the boundaries fixed by ADR-120, SQL DDL, provider indexing
strategy, CLI spelling, implementation sequence, release pins, test counts,
and rollout evidence are non-normative.
