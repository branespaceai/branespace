# Registered plugin operations with selected-database receipts

Status: proposed for owner review, 2026-10-17. This design is not architecture
authority and does not authorize external operations or a release.

## Required outcome and current gap

An instance's operation receipts, reviews, duplicate guards, catalog activations
and recovery decisions belong in its selected database. Physical inputs and
downloaded output files remain in the file store. Credentials retain independent
vault custody and are represented by references.

The official Adobe PDF, Mailopoly and Zoom packages currently provide portable
skills plus standalone scripts. They execute as approved computer commands and
maintain their own JSON ledgers in OS-user directories. They have neither an
admitted selected-storage context nor an instance-bound database connection.
Changing the destination path would not solve instance ownership, normalized
relations, credentials, recovery or future server-only deployments.

The owner has already approved one database, at least 3NF, typed data-layer
interfaces and fresh instances without compatibility imports. The additional
decision here is how these executable integrations participate in the existing
plugin runtime and capability authority boundaries.

## Proposed boundary

Convert the ledger-bearing executable integrations into ordinary registered
runtime plugins. Their existing skills remain portable instruction resources
and describe the available typed tools. Installing or reading those resources
continues to execute nothing and grants no permission.

An integration's external actions run through registered capability contracts
and the existing policy broker. Contract owners declare the actual action risk
and data egress. The plugin supplies its provider-specific validation, network
protocol, workflow and recovery interpretation. Core does not acquire Adobe,
Zoom or Mailopoly business rules. Existing network allowlists, request bounds,
explicit repeat restrictions and secret-reflection checks must be carried over;
conversion is not permission to broaden operations or remote destinations.

Each affected operation contract may obtain a closed, typed, same-owner storage
facet from the host. The facet is bound to the exact active plugin revision,
instance/history, contract and operation identity. It exposes that contract's
record operations, not connections, SQL, table names, arbitrary JSON writes,
cross-plugin reads or general database access. Ownership is verified by the host,
not accepted from a caller-provided plugin ID or database name.

The selected trusted storage adapter implements the facet behind data-layer
interfaces for all five engines. Its schema and supported facet versions are
part of the admitted adapter package. Ordinary feature plugins never receive
runtime DDL or operator credentials and cannot submit their own SQL migrations
against shared tables. Missing adapter support produces an explicit installation
or readiness failure; it does not create a private database or file ledger.
This proposal does not add general online schema provisioning: initial tables
and later ordinary schema updates use the existing selected-storage maintenance
and package-update lifecycle.

The facet admission mechanism is shared because these three real integrations
need it; their business records and transition rules are not generalized into
one universal receipt document. Use existing branes, events, Jobs/invocations,
typed relations and policy primitives. Do not add a new scheduler, queue,
database, generic HTTP storage endpoint or script-to-Core credential bridge.

## Concrete record ownership

Each operation has a durable identity linked to its canonical events and its
admitted initiating invocation/Job. Originating conversation/Run references use
the existing lifecycle owners; deletion must not create dangling references or
erase an unresolved external-effect receipt.

| Owner | Native relational records |
| --- | --- |
| Adobe PDF | Operation identity, selected connection/region, input artifact version and byte identity, exact operation/options, repeat-of relation, stage/outcome, request/status references and retry-not-before observation. Separate asset rows retain roles/types and per-asset cleanup state. Separate result rows reference published artifact versions. |
| Mailopoly | Public client/catalog selection and descriptor revisions, user-admitted read/draft tool activations, ordered argument-key declarations, expiring review records, operation receipts, duplicate keys, bounded observation notes, cooldown and explicit resolution evidence. Reviews and receipts reference the exact catalog/connection generation and canonical request. |
| Zoom | Account/route selection, expiring create/update reviews, selected meeting and bounded change fields, canonical before/after observations, operation receipts, duplicate keys, reconciliation and explicit resolution evidence. Lists of changed fields and other repeated facts use child relations. |

All independently meaningful fields, repeated entities and references receive
typed columns, keys and native constraints through the owning storage adapter.
At least 3NF applies; a JSON receipt column or EAV table is not this design's
implementation. Exact immutable event/request encodings may remain encoded
where their existing contract requires it. An external MCP tool's genuinely
opaque arguments are distinct from the normalized local review/receipt model.

Raw remote access tokens, refresh tokens, client secrets and signed asset URLs
are never ordinary relational fields. The existing credential/vault owner
handles values and uncertain rotation. Public connection metadata, generation
identities, scopes and references remain instance data. Native endpoint keys
that genuinely belong to an external application stay under their explicit
custody contract, not under a broad exception for integration receipts.

## Effects, review and recovery

1. Current source/profile/connection authority and the exact requested operation
   are validated through the existing broker. A storage facet alone cannot send
   data, approve an action, choose a model or call another integration.
2. The owner commits a normalized operation and canonical dispatch-intent event
   before the corresponding remote request. Network I/O occurs outside the
   database transaction. A failed durable admission prevents dispatch.
3. The plugin performs the one admitted request and supplies typed result facts.
   The owner commits the supported result and projection changes atomically.
   A lost response or failed settlement retains uncertainty; it never authorizes
   an automatic repeat. Known success and unknown outcomes remain distinguishable.
4. Review is tied to the exact request digest, destination, connection generation,
   initiating identity and expiry. The existing explicit two-step restrictions
   for Mailopoly drafts and Zoom writes remain represented by database-backed
   review state; conversion must not collapse them into a blanket integration grant.
5. Restart inspects committed intent and supported external observations.
   `outcome_unknown` remains unresolved unless the existing owner's reconciliation
   contract proves otherwise. Lease expiry, restart or token renewal is not proof
   that an effect did not happen. Late evidence grants no new execution authority.
6. Physical output publication retains the existing database/file-store
   reconciliation boundary. A downloaded PDF or exported JSON result can be a
   physical artifact; its operation receipt, metadata and lifecycle cannot be a
   sidecar file.

## Scope, alternatives and governance

The recommended conversion uses the existing registered-plugin execution model.
Keeping standalone scripts while introducing a privileged local storage bridge
would add another authentication/IPC boundary and would not serve remote computer
resources or HTTP-only instances cleanly. Giving scripts direct database
credentials would bypass scoped storage and policy. Keeping their file ledgers
or moving JSON receipts wholesale into a generic table would preserve the
ownership/modeling defect. Deferring the integrations is possible during R&D,
but is not completion of the user's requested correction.

The tradeoff is additional provider code, typed storage adapters and tool setup
for these integrations. In return, database choice, backups, operation inspection
and server deployment have one ownership boundary. The old portable script
execution is replaced for these instance integrations; ordinary inert skills
that merely instruct an Agent remain supported.

Admission-gate review: the three existing ledgers are concrete pressure; the new
same-owner operation facet and conversion of execution authority are durable;
the alternatives above have materially different consequences. ADR-175 already
owns selected persistence and ADR-013 plugin storage custody. ADR-165 already
distinguishes instruction resources from runtime capabilities. A bounded
amendment to those owners is appropriate; no new ADR number or normative
companion is proposed. The durable decision is independent of any endpoint,
first integration, table layout or test fixture.

After owner approval, record the bounded amendment and reciprocal metadata,
decision-spine and executable invariant updates before implementation. The
three plugins' current script-only instructions and documentation must change
with their implementations, not silently remain contradictory. Plugin logic
continues to live in the plugin repository; native SQL remains in the selected
adapter's implementation package.

## Implementation and proof

Start with one Adobe PDF operation from real plugin activation and tool binding
through a fake remote transport, durable intent, result publication, process
restart and receipt inspection. Preserve the existing uncertain-outcome and
duplicate tests. Then port its other existing operations and the two additional
integrations using their own typed contracts and native models.

Focused tests must prove same-database references and rollback on all five
engines, no application ledger files, source/history isolation, revoked or stale
facet rejection, review expiry and single-use admission, interrupted dispatch
without replay, credential-reference behavior and physical artifact retention.
Use deterministic fake remote transports and explicitly fake credentials.
Database-only recovery must recover all relational operation state; combined
recovery must also recover referenced physical artifacts. Only afterward perform
one disposable integrated installation/update/recovery workflow.

Fresh schemas and fresh test accounts are the target. There is no legacy receipt
importer, dual writer, compatibility file path or automatic retry of an old
remote action. No live dev reset, real external effect, dependency repin,
canonical release artifact or production deployment follows from this proposal.
