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

Wrong-phase request cardinality, enums, fields, or values fail before provider
dispatch and therefore before a provider effect. A structurally or semantically
invalid response is rejected after the callback and produces no Core receipt.
For `memory.project`, the provider-private transaction may already have
committed before the outer response can be validated; the sticky facet state
therefore preserves the known or unknown effect classification, and retry uses
only the same stable delivery key and payload digest. Both branches of a
capability are bound to one provider, artifact, handler, package, and package
digest and evolve atomically under that package version.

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
and canonical positive/negative vectors are fixed in Section 9.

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
2. one internally complete event with matching request and binding is replay
   and creates nothing;
3. one internally complete event whose sealed request or binding differs from
   the retry input is `conflict / reconcile` and creates nothing; and
4. an internally inconsistent durable digest or binding, partial graph, or
   second matching event returns `blocked / reconcile`.

Zero is absence only after the sentinel succeeds. An ambiguous family row,
selected unreadable/malformed candidate, or second candidate is inconsistent
canonical evidence and blocks. Query/deadline/interruption failure or uncertain
truncation is `outcome_unknown / canonical`: it permits no append or
redispatch but does not alter the durable fold. At most one sentinel row plus two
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
callback. It is side-effect-free and replay-safe: it returns only the exact
projection body, and repeating it from the same evidence must produce
byte-identical canonical projection data. The host validates exact canonical
fidelity; a changed payload digest later conflicts.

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
`unavailable` is accepted only with facet state `unused` or `known_read`;
`in_flight`, `known_no_commit`, or `outcome_unknown` invalidates the response.
Readiness is advisory; delivery repeats inventory validation in its write
transaction.

### 5.2 Delivery identity and branch

The payload digest uses the projection-payload domain over the exact
`memory.item.projection.v1` record.

The stable delivery-key preimage is the following exact closed record:

```text
operation_id              canonical operation id
item_id                   canonical item id
content_object_id         canonical content object id
materialization_event_id  canonical materialization event id
semantic_provider         complete exact memory.materialize role binding
project_provider          complete exact memory.project role binding
store_id                  sealed logical store id
generation_id             sealed store generation id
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
partial/malformed/unreadable candidate, or second candidate is inconsistent
durable evidence and returns `blocked / reconcile`.
Query/deadline/interruption failure or uncertain
truncation is `outcome_unknown / receipt`: it permits no append or redispatch
but does not alter the durable fold. Concurrent writers therefore create exactly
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
        | known_no_commit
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
Any branch whose transaction definitely rolls back becomes `known_no_commit`.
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

1. No materialization event and no receipt is `not_materialized`.
2. Exactly one complete event and graph with matching request/binding means
   canonical materialization.
3. A second materialization event, internally inconsistent durable digest or
   binding, partial graph, malformed payload, missing object, or unreadable
   evidence is `blocked`.
4. Any receipt without exactly one complete matching materialization is
   `blocked`.
5. Canonical materialization without a receipt is
   `materialized_projection_unqualified`.
6. Canonical materialization plus exactly one matching normalized receipt is
   `materialized_projected`.
7. A second receipt or any receipt mismatch, partial payload, malformed value,
   or unreadable evidence is `blocked`.

Changed retry input or binding against one internally valid durable
materialization is an attempt `conflict`; it leaves the durable fold unchanged
and is not `blocked`. When materialization is absent, a retry may call
`propose` again. Inside the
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
fixed `query_outcome=unavailable` and no status record. It never maps uncertainty to
not-materialized, pending, or blocked and never mutates state.

It reveals no text, provider row, SQL, path, raw event payload, grant payload,
or error detail and performs no repair or plugin call. Existing bounded local
event inspection and direct SQLite access may also expose the metadata stored
in the canonical event payloads; this contract makes no new metadata-redaction
claim.

## 8. Fixed Outcomes And Non-Disclosure

Materialization attempts return one closed `outcome` and one closed `stage`:

```text
outcome  succeeded | declined | denied | invalid | unavailable | conflict
         | blocked | failed | outcome_unknown

stage    admission | binding | reconcile | propose | canonical | continue
         | readiness | deliver | receipt | complete
```

Their meanings are exact:

- `succeeded`: one exact normalized receipt exists and the final fold is
  `materialized_projected`;
- `declined`: a valid semantic `propose` response declined, so no canonical item
  exists;
- `denied`: command, persistence, or scoped authority rejected before the next
  effect;
- `invalid`: caller input or a plugin response violates its closed contract;
- `unavailable`: an exact bound dependency is absent, drifted, or unready, with
  no effect uncertainty at that stage;
- `conflict`: retry input differs from one valid durable binding, or one stable
  delivery key is associated with another payload digest;
- `blocked`: durable Core evidence is internally inconsistent, ambiguous, or
  multiple;
- `failed`: the named stage failed and that stage's commit or effect outcome is
  known; and
- `outcome_unknown`: the named stage's commit or effect outcome cannot be
  established.

`outcome` plus `stage` is the complete sanitized reason. No free-form reason is
returned.

The only valid outcome/stage pairs are:

| Outcome | Permitted stage or stages |
| --- | --- |
| `succeeded` | `complete` |
| `declined` | `propose` |
| `denied` | `admission`, `binding`, `propose`, `canonical`, `continue`, `readiness`, `deliver` |
| `invalid` | `admission`, `propose`, `continue`, `readiness`, `deliver` |
| `unavailable` | `binding`, `canonical`, `continue`, `readiness`, `deliver` |
| `conflict` | `reconcile`, `deliver` |
| `blocked` | `reconcile` |
| `failed` | `admission`, `binding`, `propose`, `canonical`, `continue`, `readiness`, `deliver`, `receipt` |
| `outcome_unknown` | `propose`, `canonical`, `continue`, `readiness`, `deliver`, `receipt` |

Every unlisted pair is invalid. `blocked` always normalizes to
`blocked / reconcile`, including inconsistency first observed inside the
canonical or receipt transaction; its stage names the durable fold problem,
not the transaction in which it was discovered. `canonical` and `receipt`
remain the stages for known operational failure or commit uncertainty at those
effect boundaries.

The durable fold state is exactly:

```text
not_materialized
materialized_projection_unqualified
materialized_projected
blocked
```

`materialized_projection_unqualified` means exactly one complete canonical
materialization and no exact normalized receipt. It deliberately makes no
claim whether the provider was never called, returned a known failure,
committed without a receipt, or has an unknown outcome. Changed caller retry
input is `conflict / reconcile`; it never changes an internally valid fold to
`blocked`.

The status query returns `query_outcome = available | unavailable`.
`available` carries exactly one durable fold state, including `blocked`;
`unavailable` carries no status record. Invalid operation-id syntax is request
invalidity, not query unavailability.

The provider facet state is exactly:

```text
unused -> in_flight
       -> known_read
        | known_committed
        | known_replay
        | known_conflict
        | known_no_commit
        | outcome_unknown
```

`known_no_commit` means the provider-private transaction definitely did not
commit. `outcome_unknown` makes no rollback claim. A readiness result of
`ready` requires `known_read`; `unavailable` requires `unused` or `known_read`
and cannot override `in_flight`, `known_no_commit`, or `outcome_unknown`.
Facet state remains process-private and never appears in a durable event or CLI
result.

The CLI exit classes are exact:

```text
0  ok
1  operational_non_success
2  usage_invalid
```

Exit `0` covers materialize `succeeded`, status `available` regardless of fold
state, and successful or idempotent grant/revoke. Exit `1` covers every other
materialize outcome, status `unavailable`, and operational authority-command
failure. Exit `2` is reserved for parser or typed-request invalidity before
application-service effects. A provider-contract `invalid` result after
dispatch therefore exits `1`, not `2`.

The following cross-layer classifications are normative:

| Condition | Attempt | Fold | Provider facet |
| --- | --- | --- | --- |
| exact receipt found during reconciliation | `succeeded / complete` | `materialized_projected` | `unused` |
| changed retry input against valid facts | `conflict / reconcile` | existing `materialized_projection_unqualified` or `materialized_projected` | `unused` |
| delivery key already stores another digest | `conflict / deliver` | `materialized_projection_unqualified` | `known_conflict` |
| provider commit known, receipt append known rolled back | `failed / receipt` | `materialized_projection_unqualified` | `known_committed` |
| provider commit known, receipt append outcome uncertain | `outcome_unknown / receipt` | not reported; `query_outcome=unavailable` until Core reconciliation | `known_committed` |

Raw plugin outcomes `proposed`, `projection_ready`, `ready`, `committed`, and
`already_committed` are internal protocol outcomes, never command or fold
states.

Retry and effect claims are fixed by the attempt outcome and stage:

| Attempt result | Effect claim | Permitted next attempt |
| --- | --- | --- |
| `succeeded / complete` | exact canonical facts and receipt exist | reconciliation only; no plugin call |
| `declined / propose` | no canonical effect | unchanged explicit retry may call `propose` |
| any permitted `denied` pair | next gated effect did not occur | retry only after fresh authority, with the same sealed data if facts exist |
| `invalid / admission` | no application-service effect | caller may correct input; UUID reuse before a fact remains unprovable |
| `invalid / propose|continue` | no semantic-provider or new Core effect | retry only from the current durable fold |
| `invalid / readiness|deliver` | no receipt; private effect follows sticky facet evidence | readiness may refold; delivery retries only the same key and digest |
| any permitted `unavailable` pair | no uncertain effect at that stage | retry only after the exact bound dependency is freshly available |
| `conflict / reconcile` | valid durable fold is unchanged | only the original sealed request/binding can reconcile that operation id |
| `conflict / deliver` | no mutation for this conflicting digest and no receipt | no changed-payload retry under that delivery key |
| `blocked / reconcile` | durable Core evidence is inconsistent | no plugin redispatch or automatic repair |
| any permitted `failed` pair | that stage's effect outcome is known | refold first, then retry only if the resulting exact state permits it |
| `outcome_unknown / propose|continue|readiness` | no semantic or projection mutation is authorized | refold and rerun only after fresh gates |
| `outcome_unknown / canonical|receipt` | Core commit cannot be established | read back; no corresponding redispatch until resolved |
| `outcome_unknown / deliver` | provider commit cannot be established | retry only the same binding, delivery key, and payload digest through dedupe |

No non-success outcome includes provider exception text, SQL, parameters,
SQLite diagnostics, paths, tracebacks, locals, content, or query data.

Literal content may persist only in the local content-addressed object store,
including the canonical object and disclosed unreferenced residue, and in the
selected projection provider database. Materialization and receipt events,
generic brane/relation events, authority scopes, grants, traces, command
results, diagnostics, and logs remain content-free. Object and digest values
are correlation-sensitive metadata, not literal content.

## 9. Exact ADR-117 Packages And Vectors

The package steward is exactly `ai.branespace.core.memory`. Both semantic
profiles use media type `text/markdown;charset=utf-8`. In each profile block
below, the decoded document is exactly the bytes after the opening fence's LF
through the final visible character before the framing LF that precedes the
closing fence. Both documents are ASCII UTF-8 with LF separators and no
terminal LF. The framing LF and fences are not profile bytes. No Unicode
normalization, newline rewriting, trimming, or source-JSON escape spelling
participates in the document.

### 9.1 Exact semantic-profile documents

`memory.materialize.semantics.v1` is exactly 3,583 bytes:

~~~~markdown
# memory.materialize.semantics.v1

- Scope: high-risk, synchronous, explicit persistent-local `local.cli` materialization only; generic capability CLI and HTTP invocation is forbidden.
- Binding: one operation binds both phases to one exact provider, plugin, active artifact, current provider/capability handler slot, sidecar, and `memory.materialize.v1` package; request data and provider output never select a provider or grant authority.
- Request admission: the host validates the closed request schema and exact `phase`; wrong request branch values or zero-or-one array cardinality fail before dispatch.
- Propose input: `phase=propose`, one content record, one brane scope, zero to eight ordered unique source anchors, and `canonical_evidence=[]`.
- Propose output: `declined` means one `not_applicable` or `unsupported_content` reason, no proposal, and no projection body; `proposed` means no reason, one exact v1 proposal, and no projection body.
- Proposal topology: the provider authors exactly one content-object intent, one `core.memory.item` brane intent, one content relation, one scope relation, and one ordered source relation per source; it returns no durable identity, route, grant, store, generation, database, path, transaction, receipt, or lifecycle claim.
- Semantic effects: `propose` and `continue` are side-effect-free, replay-safe, may repeat, and retain no context; only the host validates fidelity and graph invariants, writes the content object, and atomically commits canonical brane, relation, and event facts.
- Canonical residue: an object written before a losing or failed canonical transaction may remain local and unreferenced; it is not canonical Memory, is not projected by this operation, and is not claimed deleted.
- Continue admission: `continue` occurs only after strict canonical readback plus fresh command, persistence, provider, artifact, handler, sidecar, object-integrity, and exact project-grant gates.
- Continue input/output: `phase=continue` receives exactly one canonical-evidence record and no proposal or phase-one context; `projection_ready` returns no reason, no proposal, and exactly one canonical `memory.item.projection.v1` body derived only from that evidence.
- Continuation fidelity: the body preserves exact canonical item, object, and materialization identities, content, scope, and ordered sources and is byte-identical when replayed from the same evidence.
- Continuation authority: the call receives no route, grant, store, generation, database, writer, transaction, callback, or generic host service and performs no projection mutation.
- Response validation: wrong response phase, outcome, fields, values, or branch cardinality fails closed; because both calls are side-effect-free, an invalid response creates no provider or canonical effect.
- Retry and failure: callbacks have no at-most-once guarantee; decline creates no durable terminal fact; exact canonical materialization skips proposal; unknown or inconsistent canonical evidence blocks redispatch; failure after canonical commit leaves the item projection-pending and never reverses materialization.
- Disclosure: literal content is permitted only in the closed materialize requests/responses, the local content-addressed object store, and the separately authorized project path; facts, receipts, grants, status, diagnostics, errors, traces, and logs remain content-free.
- Exclusions: no retrieval, preview, reveal, suppression, purge, physical deletion, automatic recovery, background work, model call, agent loop, containment, or hard cancellation.
~~~~

`memory.project.semantics.v1` is exactly 5,120 bytes:

~~~~markdown
# memory.project.semantics.v1

- Scope: high-risk, synchronous, local provider-private projection only for one preselected store and generation; generic capability CLI and HTTP invocation is forbidden.
- Binding: one operation binds both branches to one exact provider, plugin, active artifact, current provider/capability handler slot, sidecar, `memory.project.v1` package, semantic-caller requirement, fixed persistence observation, exact scoped grant, database identity, store, and generation; request data and provider output never select or grant.
- Request admission: the host validates the closed request schema and exact `operation`; wrong request branch values or zero-or-one array cardinality fail before dispatch.
- Readiness: `operation=readiness` has `deliveries=[]` and `acknowledgements=[]`, carries no item or content, and is advisory and mutation-free; `ready` requires exactly one read-mode `memory.project.provider_database.transaction.v1` call with `confirm_inventory` first and exactly once and sticky `known_read`; accepted `unavailable` requires facet state `unused` or `known_read`, while `in_flight`, `known_no_commit`, or `outcome_unknown` invalidates the response.
- Delivery admission: `operation=deliver` carries exactly one closed projection body only after fresh binding, persistence, provider, artifact, handler, sidecar, database, store/generation, and exact-grant gates; its response has exactly one acknowledgement that echoes the delivery key and payload digest.
- Delivery identity: the host derives one stable key from the exact operation, canonical materialization, semantic provider, project provider, artifacts, contracts, store, and generation; payload digest is excluded from the key and stored beside it as the conflict discriminator.
- Database authority: the only authorized provider side effect is bounded `SELECT`, `INSERT`, `UPDATE`, or `DELETE` against provider-owned `main` tables except the migration ledger through one write-mode facet call against the selected existing, migration-current private database.
- Facet isolation: the call is synchronous, same-thread, non-reentrant, and exposes no path, raw handle, transaction or savepoint control, DDL, migration, ledger access, attachment, extension, temporary database, schema write, backup, serialization, journal mutation, or other-plugin access.
- Facet bounds: busy timeout 250 ms; cooperative deadline 5 seconds; at most 8 statements, 4096 SQL bytes, 24 parameters, 131072 parameter bytes, 64 returned cells, 131072 returned bytes, 32 affected rows, 1048576 database-growth bytes, 5000 progress callbacks at 100 opcodes, and inert-result depth/items/bytes 8/128/131072.
- Delivery grammar: `confirm_inventory` is first and exactly once, then `observe_delivery`; absent key requires one or more projection/key mutations and an exact second observation before `committed`; same key and digest permits no mutation and yields `already_committed`; same key with another digest permits no mutation and yields `conflict`.
- Atomicity: every projection mutation and the delivery-key/digest record share one provider-private transaction; provider response cannot override sticky facet evidence.
- Authorization linearization: after callback return and before private commit, the host revalidates database, artifact, handler, binding, and persistence and performs the final exact scoped-grant read; a revocation committed before that point rolls back, and a later revocation is late for that admitted effect.
- Outcome proof: `committed` is accepted only after private commit plus exact existing-only readback; replay and conflict require their exact observations and zero mutation; commit or readback uncertainty yields no known successful outcome.
- Response validation: wrong response operation, outcome, store/generation echo, acknowledgement, branch cardinality, or facet-evidence agreement fails closed and produces no Core receipt; a provider commit may already exist.
- Receipt: only the host may append one metadata-only normalized `projected` receipt after sticky known commit or replay; a committed provider effect may precede its receipt, and the receipt proves neither searchability, coverage, isolation, hidden-copy absence, nor provider honesty.
- Retry and conflict: calls have no at-most-once guarantee; exact receipt skips dispatch; otherwise reconciliation retries only the same binding, stable delivery key, and payload digest, provider deduplication prevents a second effect, and a changed digest conflicts.
- Disclosure and failure: literal content crosses only in the admitted delivery and provider-side persistence is limited to the selected private database; readiness, receipts, grants, status, diagnostics, errors, traces, and logs remain content-free; denial, invalid output, conflict, or unknown outcome creates no successful receipt.
- Exclusions: no retrieval, preview, reveal, suppression, purge, physical deletion, runtime migration, rebuild, rollover, remote projection, egress, automatic recovery, background work, generic database API, hostile-plugin containment, or hard cancellation.
~~~~

### 9.2 Exact package assembly and digests

Each package mapping has exactly `contract_id`, `capability_name`,
`semantic_profile`, `request_schema`, and `response_schema`. The semantic
profile has exactly `profile_id`, `media_type`, and `document`. Each schema has
exactly `schema_id`, `schema_language`, and `schema`, where `schema_language`
is `branespace.closed_json_schema.v1`. The package fields are assembled as:

| Package | Capability | Profile | Request schema | Response schema |
| --- | --- | --- | --- | --- |
| `memory.materialize.v1` | `memory.materialize` | `memory.materialize.semantics.v1` | `memory.materialize.request.v1` | `memory.materialize.response.v1` |
| `memory.project.v1` | `memory.project` | `memory.project.semantics.v1` | `memory.project.request.v1` | `memory.project.response.v1` |

The literal ADR-117 component and package digests are:

| Package | Semantic profile | Request schema | Response schema | Package |
| --- | --- | --- | --- | --- |
| `memory.materialize.v1` | `sha256:e979f69f3316c97a063c67dc4bf99c59cd97ee3bf8bc3d29304307d3bd5d71f8` | `sha256:9bcdb214a020e9c335cf8696de24cf4db5015eec43816ec6c67fc52f98db934d` | `sha256:041cf523bd619140df195225afb9b41541bb4d0d6e1fd6346d06fb1aa5bd5731` | `sha256:30057f53ae2fc7c75e4676f57b2f066324dc78bedc07066ca62317292bad8a5d` |
| `memory.project.v1` | `sha256:21aebbeb88bd58f795a201c6aeb7e3f440901285727b4123329ffbce889b4cb3` | `sha256:8e8c9120e5d8e0bfdb80c62dd7f502eb27e9a829974d0d1880c30c83e18e9582` | `sha256:201443e1304fb2e44f989e43ad82afb137df18257695c50bb5f56ccee8ca0269` | `sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a` |

The materialize and project package digest envelopes are respectively 869 and
849 canonical JSON bytes. The semantic-profile digest envelopes are
respectively 3,986 and 5,525 canonical JSON bytes. These lengths are
conformance facts, not alternate digest inputs.

### 9.3 Exact closed structural schemas

The exact `memory.materialize.request.v1` schema document is:

```json
{"schema_id":"memory.materialize.request.v1","schema_language":"branespace.closed_json_schema.v1","schema":{"type":"object","properties":{"schema_version":{"type":"integer","const":1},"phase":{"type":"string","enum":["continue","propose"]},"operation_id":{"type":"string","minLength":36,"maxLength":36,"unpadded":true},"content":{"type":"object","properties":{"schema_id":{"type":"string","const":"memory.item.content.v1"},"text":{"type":"string","minLength":1,"maxLength":8192},"utf8_bytes":{"type":"integer","minimum":1,"maximum":8192},"media_type":{"type":"string","const":"text/plain;charset=utf-8"}},"required":["media_type","schema_id","text","utf8_bytes"],"additionalProperties":false},"scope":{"type":"object","properties":{"target_type":{"type":"string","const":"brane"},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false},"sources":{"type":"array","items":{"type":"object","properties":{"target_type":{"type":"string","enum":["brane","event","object"]},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false},"minItems":0,"maxItems":8},"canonical_evidence":{"type":"array","items":{"type":"object","properties":{"item_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"item_created_event_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"content_object_id":{"type":"string","minLength":64,"maxLength":64,"unpadded":true},"materialization_event_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"content_relation_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"scope_relation_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"source_relation_ids":{"type":"array","items":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"minItems":0,"maxItems":8},"request_digest":{"type":"string","minLength":71,"maxLength":71,"unpadded":true},"proposal_digest":{"type":"string","minLength":71,"maxLength":71,"unpadded":true},"binding_digest":{"type":"string","minLength":71,"maxLength":71,"unpadded":true}},"required":["binding_digest","content_object_id","content_relation_id","item_created_event_id","item_id","materialization_event_id","proposal_digest","request_digest","scope_relation_id","source_relation_ids"],"additionalProperties":false},"minItems":0,"maxItems":1}},"required":["canonical_evidence","content","operation_id","phase","schema_version","scope","sources"],"additionalProperties":false}}
```

The exact `memory.materialize.response.v1` schema document is:

```json
{"schema_id":"memory.materialize.response.v1","schema_language":"branespace.closed_json_schema.v1","schema":{"type":"object","properties":{"schema_version":{"type":"integer","const":1},"phase":{"type":"string","enum":["continue","propose"]},"outcome":{"type":"string","enum":["declined","projection_ready","proposed"]},"reasons":{"type":"array","items":{"type":"string","enum":["not_applicable","unsupported_content"]},"minItems":0,"maxItems":1},"proposals":{"type":"array","items":{"type":"object","properties":{"schema_version":{"type":"integer","const":1},"content_object_intent":{"type":"object","properties":{"local_ref":{"type":"string","const":"content"},"role":{"type":"string","const":"memory.literal_content"},"content":{"type":"object","properties":{"schema_id":{"type":"string","const":"memory.item.content.v1"},"text":{"type":"string","minLength":1,"maxLength":8192},"utf8_bytes":{"type":"integer","minimum":1,"maximum":8192},"media_type":{"type":"string","const":"text/plain;charset=utf-8"}},"required":["media_type","schema_id","text","utf8_bytes"],"additionalProperties":false}},"required":["content","local_ref","role"],"additionalProperties":false},"item_brane_intent":{"type":"object","properties":{"local_ref":{"type":"string","const":"item"},"brane_type":{"type":"string","const":"core.memory.item"}},"required":["brane_type","local_ref"],"additionalProperties":false},"content_relation_intent":{"type":"object","properties":{"local_ref":{"type":"string","const":"item_content"},"relation_type":{"type":"string","const":"core.memory.item.has_content_object"},"item_ref":{"type":"string","const":"item"},"content_ref":{"type":"string","const":"content"}},"required":["content_ref","item_ref","local_ref","relation_type"],"additionalProperties":false},"scope_relation_intent":{"type":"object","properties":{"local_ref":{"type":"string","const":"item_scope"},"relation_type":{"type":"string","const":"core.memory.item.in_scope"},"item_ref":{"type":"string","const":"item"},"scope":{"type":"object","properties":{"target_type":{"type":"string","const":"brane"},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false}},"required":["item_ref","local_ref","relation_type","scope"],"additionalProperties":false},"source_relation_intents":{"type":"array","items":{"type":"object","properties":{"local_ref":{"type":"string","enum":["item_source.0","item_source.1","item_source.2","item_source.3","item_source.4","item_source.5","item_source.6","item_source.7"]},"relation_type":{"type":"string","const":"core.memory.item.has_source"},"item_ref":{"type":"string","const":"item"},"source":{"type":"object","properties":{"target_type":{"type":"string","enum":["brane","event","object"]},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false}},"required":["item_ref","local_ref","relation_type","source"],"additionalProperties":false},"minItems":0,"maxItems":8}},"required":["content_object_intent","content_relation_intent","item_brane_intent","schema_version","scope_relation_intent","source_relation_intents"],"additionalProperties":false},"minItems":0,"maxItems":1},"projection_bodies":{"type":"array","items":{"type":"object","properties":{"schema_id":{"type":"string","const":"memory.item.projection.v1"},"item_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"content_object_id":{"type":"string","minLength":64,"maxLength":64,"unpadded":true},"materialization_event_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"content":{"type":"object","properties":{"schema_id":{"type":"string","const":"memory.item.content.v1"},"text":{"type":"string","minLength":1,"maxLength":8192},"utf8_bytes":{"type":"integer","minimum":1,"maximum":8192},"media_type":{"type":"string","const":"text/plain;charset=utf-8"}},"required":["media_type","schema_id","text","utf8_bytes"],"additionalProperties":false},"scope":{"type":"object","properties":{"target_type":{"type":"string","const":"brane"},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false},"sources":{"type":"array","items":{"type":"object","properties":{"target_type":{"type":"string","enum":["brane","event","object"]},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false},"minItems":0,"maxItems":8}},"required":["content","content_object_id","item_id","materialization_event_id","schema_id","scope","sources"],"additionalProperties":false},"minItems":0,"maxItems":1}},"required":["outcome","phase","projection_bodies","proposals","reasons","schema_version"],"additionalProperties":false}}
```

The exact `memory.project.request.v1` schema document is:

```json
{"schema_id":"memory.project.request.v1","schema_language":"branespace.closed_json_schema.v1","schema":{"type":"object","properties":{"schema_version":{"type":"integer","const":1},"operation":{"type":"string","enum":["deliver","readiness"]},"store_id":{"type":"string","minLength":1,"maxLength":128,"unpadded":true},"generation_id":{"type":"string","minLength":1,"maxLength":128,"unpadded":true},"deliveries":{"type":"array","items":{"type":"object","properties":{"delivery_key":{"type":"string","minLength":71,"maxLength":71,"unpadded":true},"payload_digest":{"type":"string","minLength":71,"maxLength":71,"unpadded":true},"item_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"content_object_id":{"type":"string","minLength":64,"maxLength":64,"unpadded":true},"materialization_event_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"projection_body":{"type":"object","properties":{"schema_id":{"type":"string","const":"memory.item.projection.v1"},"item_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"content_object_id":{"type":"string","minLength":64,"maxLength":64,"unpadded":true},"materialization_event_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true},"content":{"type":"object","properties":{"schema_id":{"type":"string","const":"memory.item.content.v1"},"text":{"type":"string","minLength":1,"maxLength":8192},"utf8_bytes":{"type":"integer","minimum":1,"maximum":8192},"media_type":{"type":"string","const":"text/plain;charset=utf-8"}},"required":["media_type","schema_id","text","utf8_bytes"],"additionalProperties":false},"scope":{"type":"object","properties":{"target_type":{"type":"string","const":"brane"},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false},"sources":{"type":"array","items":{"type":"object","properties":{"target_type":{"type":"string","enum":["brane","event","object"]},"target_id":{"type":"string","minLength":1,"maxLength":256,"unpadded":true}},"required":["target_id","target_type"],"additionalProperties":false},"minItems":0,"maxItems":8}},"required":["content","content_object_id","item_id","materialization_event_id","schema_id","scope","sources"],"additionalProperties":false}},"required":["content_object_id","delivery_key","item_id","materialization_event_id","payload_digest","projection_body"],"additionalProperties":false},"minItems":0,"maxItems":1}},"required":["deliveries","generation_id","operation","schema_version","store_id"],"additionalProperties":false}}
```

The exact `memory.project.response.v1` schema document is:

```json
{"schema_id":"memory.project.response.v1","schema_language":"branespace.closed_json_schema.v1","schema":{"type":"object","properties":{"schema_version":{"type":"integer","const":1},"operation":{"type":"string","enum":["deliver","readiness"]},"outcome":{"type":"string","enum":["already_committed","committed","conflict","ready","unavailable"]},"store_id":{"type":"string","minLength":1,"maxLength":128,"unpadded":true},"generation_id":{"type":"string","minLength":1,"maxLength":128,"unpadded":true},"acknowledgements":{"type":"array","items":{"type":"object","properties":{"delivery_key":{"type":"string","minLength":71,"maxLength":71,"unpadded":true},"payload_digest":{"type":"string","minLength":71,"maxLength":71,"unpadded":true}},"required":["delivery_key","payload_digest"],"additionalProperties":false},"minItems":0,"maxItems":1}},"required":["acknowledgements","generation_id","operation","outcome","schema_version","store_id"],"additionalProperties":false}}
```

### 9.4 Closed semantic-branch validation

ADR-117 validation runs first. A dedicated Memory validator then applies all
of these exact rules; the structural schemas deliberately remain closed
supersets:

| Record branch | Exact semantic cardinality and outcome |
| --- | --- |
| materialize `propose` request | `canonical_evidence=0` |
| materialize `continue` request | `canonical_evidence=1` |
| materialize `propose/declined` response | `reasons=1`, `proposals=0`, `projection_bodies=0` |
| materialize `propose/proposed` response | `reasons=0`, `proposals=1`, `projection_bodies=0` |
| materialize `continue/projection_ready` response | `reasons=0`, `proposals=0`, `projection_bodies=1` |
| project `readiness` request | `deliveries=0` |
| project `readiness` response | outcome `ready \| unavailable`, `acknowledgements=0` |
| project `deliver` request | `deliveries=1` |
| project `deliver` response | outcome `committed \| already_committed \| conflict`, `acknowledgements=1` |

No other phase/outcome combination exists. Response phase or operation must
equal its request. Project response store and generation must equal the
request; a delivery acknowledgement must equal the request delivery key and
payload digest. Top-level delivery item, object, and materialization ids must
equal the nested projection-body ids.

The dedicated validator additionally enforces canonical lowercase UUIDv4,
lowercase SHA-256/object-id, digest-prefix, lowercase dotted-identifier,
printable/unpadded identity, and UTF-8 byte grammars. It proves
`utf8_bytes == len(text.encode("utf-8"))`; anchor type-specific identity,
existence, uniqueness, and source order; exact request/proposal topology and
`item_source.N`; evidence/source-relation cardinality; canonical graph,
object, and projection-body fidelity; and payload/delivery-key recomputation.
Leading and trailing content whitespace remain valid literal content.

An invalid request branch fails before dispatch. An invalid materialize
response has no provider or canonical effect because both phases are
side-effect-free. An invalid project response produces no Core receipt but
does not erase sticky facet evidence about a provider-private effect that may
already have committed.

### 9.5 Digest preimages and domain separation

The six custom digests use the algorithm in Section 2 and exactly these
preimages. A proposal digest covers the one proposal record, not the response
or its one-element array. Package/component digests never use these domains;
they use ADR-117 envelopes. The scoped project-authority digest likewise uses
the existing generic scoped-permission algorithm.

| Digest | Domain | Exact preimage |
| --- | --- | --- |
| request | `branespace.memory.materialize.request.v1` | exact `propose` request |
| proposal | `branespace.memory.materialize.proposal.v1` | exact proposal record |
| binding | `branespace.memory.materialize.binding.v1` | complete materialization binding |
| direct authority | `branespace.memory.materialize.direct_authority.v1` | complete direct-authority scope |
| projection payload | `branespace.memory.project.payload.v1` | exact `memory.item.projection.v1` body |
| delivery key | `branespace.memory.project.delivery_key.v1` | exact closed delivery-key record in Section 5.2 |

### 9.6 Canonical positive vectors

The canonical-JSON control value with logical members
`schema_version=1`, `text="café\n"`, and `z=-2` has exactly this byte hex:

```text
7b22736368656d615f76657273696f6e223a312c2274657874223a22636166c3a95c7530303061222c227a223a2d327d
```

For that same value, the six custom domains in Section 2 produce:

| Domain role | Digest |
| --- | --- |
| request | `sha256:faf0787a1656afeeeeeac44b00b1ed5c01dcdff9ff25324df93bf20da1c8cdee` |
| proposal | `sha256:c46dc5bcc6078c28539eaeef36cac3af0b48ac81f0ce262ba104ee9941c04347` |
| binding | `sha256:f3953965c9671b251d58058866a3a0a32e7702c2a5e7a14308face44e23b5b15` |
| direct authority | `sha256:cbb990444aebcfa5953fb519c7acdc0ac97824ab8056515411303821e9a3046d` |
| projection payload | `sha256:c7e3b7871bf0bac2556d4cc4bdedfa4417d9f383e352c78a9bb0efa4cde6fb75` |
| delivery key | `sha256:d777db810fd315a1196781e122ea9ddba025d7b77cfada6f11012419e2362ef4` |

The coherent end-to-end vector uses operation
`123e4567-e89b-42d3-a456-426614174000`. Each block below is exact canonical
JSON text with no trailing LF. The content object is 125 bytes:

```json
{"media_type":"text/plain;charset=utf-8","schema_id":"memory.item.content.v1","text":"Remember café.\u000a","utf8_bytes":16}
```

Its raw Core object id is
`c63c3c426fec9a1ec6b75ff8a17d36667b6e773db9c9f4628dee81bee0ff2227`.
The exact propose request is:

```json
{"canonical_evidence":[],"content":{"media_type":"text/plain;charset=utf-8","schema_id":"memory.item.content.v1","text":"Remember café.\u000a","utf8_bytes":16},"operation_id":"123e4567-e89b-42d3-a456-426614174000","phase":"propose","schema_version":1,"scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"},"sources":[{"target_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb","target_type":"event"},{"target_id":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc","target_type":"object"}]}
```

Its request digest is
`sha256:2ec265285157c78c957a53c72b3029ed0f051a987bef197051f6b7d845dee6f1`.
The exact proposal record is:

```json
{"content_object_intent":{"content":{"media_type":"text/plain;charset=utf-8","schema_id":"memory.item.content.v1","text":"Remember café.\u000a","utf8_bytes":16},"local_ref":"content","role":"memory.literal_content"},"content_relation_intent":{"content_ref":"content","item_ref":"item","local_ref":"item_content","relation_type":"core.memory.item.has_content_object"},"item_brane_intent":{"brane_type":"core.memory.item","local_ref":"item"},"schema_version":1,"scope_relation_intent":{"item_ref":"item","local_ref":"item_scope","relation_type":"core.memory.item.in_scope","scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"}},"source_relation_intents":[{"item_ref":"item","local_ref":"item_source.0","relation_type":"core.memory.item.has_source","source":{"target_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb","target_type":"event"}},{"item_ref":"item","local_ref":"item_source.1","relation_type":"core.memory.item.has_source","source":{"target_id":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc","target_type":"object"}}]}
```

Its proposal digest is
`sha256:71778922bad8802a5fb4d974c713932307d693115e50bf16dffc4fec5e00d209`.

The exact generic project-authority scope is:

```json
{"contract_digest":"sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a","contract_id":"memory.project.v1","contract_steward_plugin_id":"ai.branespace.core.memory","generation_id":"generation.one","provider_id":"sqlite.memory.projection","provider_plugin_id":"ai.branespace.memory.projection.sqlite","schema_version":1,"scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"},"store_id":"memory.local"}
```

Its existing scoped-permission digest is
`sha256:bf42b3517c55c2b44647f026c4d769139f82eb90afd6efe146cd0ee3677bcc14`.
The exact direct-authority scope is:

```json
{"command":"kernel.memory_items.materialize","initiator_id":"local.node.operator","initiator_kind":"local_operator","operation_id":"123e4567-e89b-42d3-a456-426614174000","origin":"local.cli","persistence_observation":{"capture_intent":"explicit","decision":"allow","persistence_mode":"persistent_local"},"project_authority_scope_digest":"sha256:bf42b3517c55c2b44647f026c4d769139f82eb90afd6efe146cd0ee3677bcc14","request_digest":"sha256:2ec265285157c78c957a53c72b3029ed0f051a987bef197051f6b7d845dee6f1","schema_version":1,"scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"},"semantic_provider_id":"default.memory.semantic","semantic_provider_plugin_id":"ai.branespace.memory.default"}
```

Its direct-authority digest is
`sha256:a76bf613f8a36854b3b1610d9b9d0092132cf9a9691cdba9ce15231a37249ffd`.
The exact complete binding is:

```json
{"command":"kernel.memory_items.materialize","direct_authority_scope":{"command":"kernel.memory_items.materialize","initiator_id":"local.node.operator","initiator_kind":"local_operator","operation_id":"123e4567-e89b-42d3-a456-426614174000","origin":"local.cli","persistence_observation":{"capture_intent":"explicit","decision":"allow","persistence_mode":"persistent_local"},"project_authority_scope_digest":"sha256:bf42b3517c55c2b44647f026c4d769139f82eb90afd6efe146cd0ee3677bcc14","request_digest":"sha256:2ec265285157c78c957a53c72b3029ed0f051a987bef197051f6b7d845dee6f1","schema_version":1,"scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"},"semantic_provider_id":"default.memory.semantic","semantic_provider_plugin_id":"ai.branespace.memory.default"},"direct_authority_scope_digest":"sha256:a76bf613f8a36854b3b1610d9b9d0092132cf9a9691cdba9ce15231a37249ffd","generation_id":"generation.one","initiator_id":"local.node.operator","initiator_kind":"local_operator","operation_id":"123e4567-e89b-42d3-a456-426614174000","origin":"local.cli","project_authority_scope":{"contract_digest":"sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a","contract_id":"memory.project.v1","contract_steward_plugin_id":"ai.branespace.core.memory","generation_id":"generation.one","provider_id":"sqlite.memory.projection","provider_plugin_id":"ai.branespace.memory.projection.sqlite","schema_version":1,"scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"},"store_id":"memory.local"},"project_authority_scope_digest":"sha256:bf42b3517c55c2b44647f026c4d769139f82eb90afd6efe146cd0ee3677bcc14","project_provider":{"activated_manifest_digest":"sha256:3333333333333333333333333333333333333333333333333333333333333333","capability_name":"memory.project","contract":{"contract_digest":"sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a","contract_id":"memory.project.v1","contract_steward_plugin_id":"ai.branespace.core.memory"},"provider_id":"sqlite.memory.projection","provider_plugin_id":"ai.branespace.memory.projection.sqlite","runtime_artifact_revision":"sha256:4444444444444444444444444444444444444444444444444444444444444444"},"schema_id":"memory.materialization.binding.v1","scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"},"semantic_provider":{"activated_manifest_digest":"sha256:1111111111111111111111111111111111111111111111111111111111111111","capability_name":"memory.materialize","contract":{"contract_digest":"sha256:30057f53ae2fc7c75e4676f57b2f066324dc78bedc07066ca62317292bad8a5d","contract_id":"memory.materialize.v1","contract_steward_plugin_id":"ai.branespace.core.memory"},"provider_id":"default.memory.semantic","provider_plugin_id":"ai.branespace.memory.default","runtime_artifact_revision":"sha256:2222222222222222222222222222222222222222222222222222222222222222"},"store_id":"memory.local"}
```

Its binding digest is
`sha256:25851a2c75e80ae2479acb02a4d78f861527ccb2d85593fd7210dfcc07927212`.

The exact projection body is:

```json
{"content":{"media_type":"text/plain;charset=utf-8","schema_id":"memory.item.content.v1","text":"Remember café.\u000a","utf8_bytes":16},"content_object_id":"c63c3c426fec9a1ec6b75ff8a17d36667b6e773db9c9f4628dee81bee0ff2227","item_id":"dddddddd-dddd-4ddd-8ddd-dddddddddddd","materialization_event_id":"ffffffff-ffff-4fff-8fff-ffffffffffff","schema_id":"memory.item.projection.v1","scope":{"target_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","target_type":"brane"},"sources":[{"target_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb","target_type":"event"},{"target_id":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc","target_type":"object"}]}
```

Its payload digest is
`sha256:c00f5bf3cbb0c88e15403ebedf218768917fd561be8a3c4595740d216744f1fa`.
The exact delivery-key record is:

```json
{"content_object_id":"c63c3c426fec9a1ec6b75ff8a17d36667b6e773db9c9f4628dee81bee0ff2227","generation_id":"generation.one","item_id":"dddddddd-dddd-4ddd-8ddd-dddddddddddd","materialization_event_id":"ffffffff-ffff-4fff-8fff-ffffffffffff","operation_id":"123e4567-e89b-42d3-a456-426614174000","project_provider":{"activated_manifest_digest":"sha256:3333333333333333333333333333333333333333333333333333333333333333","capability_name":"memory.project","contract":{"contract_digest":"sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a","contract_id":"memory.project.v1","contract_steward_plugin_id":"ai.branespace.core.memory"},"provider_id":"sqlite.memory.projection","provider_plugin_id":"ai.branespace.memory.projection.sqlite","runtime_artifact_revision":"sha256:4444444444444444444444444444444444444444444444444444444444444444"},"semantic_provider":{"activated_manifest_digest":"sha256:1111111111111111111111111111111111111111111111111111111111111111","capability_name":"memory.materialize","contract":{"contract_digest":"sha256:30057f53ae2fc7c75e4676f57b2f066324dc78bedc07066ca62317292bad8a5d","contract_id":"memory.materialize.v1","contract_steward_plugin_id":"ai.branespace.core.memory"},"provider_id":"default.memory.semantic","provider_plugin_id":"ai.branespace.memory.default","runtime_artifact_revision":"sha256:2222222222222222222222222222222222222222222222222222222222222222"},"store_id":"memory.local"}
```

Its delivery-key digest is
`sha256:76b4606591c6f0dba5e168fd0ec91a378a915d873600adb41e9949d8d3718981`.
The payload body and payload digest are deliberately absent from this key
record.

### 9.7 Canonical negative vectors

The following failures are fixed conformance vectors:

| Mutation or invalid input | Required result |
| --- | --- |
| ordinary JSON newline escape `\n` instead of canonical `\u000a` for the control value | canonical bytes mismatch; wrong request digest `sha256:a1e0ccb3bd907328270321650b8994d131a0335cf5b3c9bf3abc1e8fcad7ead7` rejects |
| omit the NUL separator from request hashing | wrong digest `sha256:24cfcc9b4ca2969fce66c2a7cf40ed759c1b8f2aa0c70c42604e03f970119dee` rejects |
| omit both request domain and separator | raw digest `sha256:391358c93ad65840e434f458357975e1383315e0696b1fa5a00a302bf3dfc97d` rejects |
| hash the control value with proposal rather than request domain | `sha256:c46dc5bcc6078c28539eaeef36cac3af0b48ac81f0ce262ba104ee9941c04347` cannot satisfy request digest `sha256:faf0787a1656afeeeeeac44b00b1ed5c01dcdff9ff25324df93bf20da1c8cdee` |
| lone surrogate, float, signed-64 overflow, cycle, non-string key, or duplicate raw JSON member | canonical input invalid; no digest or effect |
| append one LF to either semantic profile | semantic and package digests change; declaration mismatch |
| reorder JSON object keys or schema `required`/`enum` members | component digest unchanged after canonicalization/normalization |
| change a real schema constraint, such as sources `maxItems` from 8 to 7 | schema and package digests change; declaration mismatch |
| reverse only the two request sources | request becomes `sha256:3cb3a24e02d86b5dd01cdcc50877903a7bea2c13b80f1977ef20327ed6ce5b8e`; replay against the original facts is `conflict / reconcile` |
| change only projection text to `Remember café!\n` | payload becomes `sha256:8236ebb43dd52e6bbe4b89af45df92fdc5c51f52205fe79eb3b6ecb2cfa192ab`; delivery key remains the exact vector above, so existing-key mismatch conflicts |
| include payload data/digest in the delivery-key record, omit either provider binding, or flatten provider fields | recomputation mismatch; `invalid / deliver`; no admitted new mutation or receipt |
| use a Memory domain for the project scoped-authority digest, or generic scoped hashing for direct authority | digest mismatch before the next effect |

Structural and semantic negative vectors are:

- unknown or missing fields, wrong JSON types including a boolean in an integer
  field, const/enum violations, more
  than eight sources, or a branch array larger than one fail ADR-117
  structural validation;
- `propose` with evidence, `continue` without exactly one evidence record, or
  any branch cardinality outside Section 9.4 may pass the superset schema but
  fails dedicated semantic validation;
- 8,192 `é` scalars with `utf8_bytes=8192` pass scalar `maxLength` but encode
  to 16,384 bytes and therefore fail semantic validation before dispatch;
- a 36-character non-UUID operation id, 71-character non-lowercase/non-hex
  digest, 64-character non-hex object id, padded identity, duplicate or absent
  anchor, or invalid dotted id may pass structure but fails before the next
  effect;
- proposal topology, source order, `item_source.N`, or request-fidelity
  mismatch is `invalid / propose` with no canonical write;
- contradictory durable evidence is `blocked / reconcile`; changed caller
  retry input against internally valid facts is instead `conflict / reconcile`;
- response echo, nested/top-level identity, payload/key recomputation, or facet
  disagreement is invalid and produces no receipt; a project commit may already
  exist and its sticky facet state remains authoritative; and
- same key plus another digest is `conflict / deliver` with
  `known_conflict`; exact replay is accepted only as
  `already_committed` plus `known_replay`.

## 10. Decision Acceptance Prerequisites

ADR-120 may not become Accepted until this companion contains the final
`memory.materialize.v1` and `memory.project.v1` semantic-profile bytes, closed
ADR-117 structural schemas, package digests, canonical vectors, exact branch
rules, and fixed failure catalog, and architecture review agrees those records
are coherent. Review must also agree that the implementation boundary can
remain outside `branespace/kernel/**` and needs no Memory-specific Core table.
The inert package/digest conformance tests lock the exact profile and schema
blocks, component/package identities, and canonical preimage vectors. They do
not convert the surrounding human-reviewed branch/failure prose into generated
authority and grant no production authority. Executable implementation
acceptance matrices, package inspection, rollout gates, and release evidence
belong in a later supporting acceptance record and do not become decision
authority through this companion.

Module layout below the boundaries fixed by ADR-120, SQL DDL, provider indexing
strategy, CLI spelling, implementation sequence, release pins, test counts,
and rollout evidence are non-normative.
