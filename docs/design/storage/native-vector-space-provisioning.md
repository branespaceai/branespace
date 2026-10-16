# Native vector space provisioning

Status: owner approved on 2026-10-17; supporting R&D design, not architecture authority.

Governing decisions: [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
and [ADR-161](../../adr/decisions/relevance/ADR-161-durable-relevance-projection-maintenance-authority-boundary.md).

## User outcome

Selecting an embedding model configures its dimensions before its vectors are
written. Branespace prepares compatible native vector storage and search indexes
in the instance's selected database. The user does not write DDL or perform a
separate manual schema migration for every new model. Existing searches continue
against their promoted generation while a replacement is prepared.

The same-database correction is already authorized. This design concerns the
additional authority needed for automatic, bounded physical index provisioning
while Core is running, and the planner's knowledge of storage capabilities.

## Approved bounded amendment

ADR-175 separates runtime DML credentials from operator DDL credentials and
excludes ordinary runtime work during general schema maintenance. The amendment
preserves that rule and adds one narrower operation for preparing or
retiring adapter-owned derived vector objects while unrelated runtime work
continues. It must not alter canonical application tables, grant ordinary runtime
DDL privileges or expose operator credentials to feature plugins.

The selected trusted storage adapter performs the operation through a closed
host-owned maintenance interface using the existing operator credential reference.
It receives a verified instance/history, exact embedding-space descriptor,
owner/generation scope and admitted native index specification. Identifiers come
from the adapter, never SQL or object names supplied by a feature plugin.
An explicitly configured embedding/indexing workflow authorizes preparation for
that exact configuration; read-only queries, plugin discovery and ordinary
activation cannot provision schema objects or start embedding work.

Provisioning has durable intent and inspectable progress in the existing Job/event
system, with normalized adapter-owned state in the selected database. It is not
a new scheduler or separate ledger file. Only one maintenance owner may prepare
an exact object set. DDL runs outside content publication transactions because
some engines commit DDL implicitly. An interrupted or timed-out attempt is
reconciled against exact catalog definitions and retained intent before another
attempt. Object-name existence or lease expiry alone does not prove success,
absence or permission to replay.

An index specification includes dimensions, representation, distance metric and
the engine's supported search algorithm/version. A provider keeps ownership of
its ranking recipe and final exact reranking. ADR-161's pure planner may receive
a bounded, host-validated description of supported storage/index capabilities;
it receives no database handle, DDL callback or credentials. The chosen index
semantics are sealed into the existing ranking descriptor. Switching from HNSW
to IVF, changing precision or changing model dimensions is never an invisible
fallback behind an unchanged descriptor.

## Physical representation and referential integrity

The adapter can use a native variable-width column with an index restricted to
one exact space, or a native fixed-width child table provisioned after the
descriptor is known. All source/version/space/generation metadata, vectors,
indexes, tombstones and receipts remain in the same selected database. Native
foreign keys bind vector rows to the normalized source and generation records.
Extension-managed index structures are derived projections of those rows and
must follow tested publication, deletion and recovery semantics.

Equal dimensions alone do not identify a space. Provider/model/revision,
preprocessing, normalization and metric matter too. The layout must isolate
incompatible models and retain the owner/privacy/generation scope required by
the query contract. It must not mix old and new generations or rely on an
unbounded application scan to repair inadequate index filtering.

New storage is prepared before publication. Data and receipt publication retain
their existing atomic writer; model calls retain separate effect custody. A new
index becomes query-eligible only through the existing generation promotion
rules. Old usable generations stay available until their replacement is ready.
Retirement waits for query/writer custody to be released and cannot erase
unresolved model-effect or operation history.

## Compatibility and visible failure

Setup checks the database version/edition, admitted extension, dimension range,
metric, index-build prerequisites and available resource configuration. An
unsupported pairing is explained before indexing starts. It does not create a
private SQLite database, truncate vectors or silently reduce precision.

Small-corpus exact search remains possible only where the provider's declared
recipe explicitly supports it. It must not be advertised as native ANN, and
cannot become an unbounded fallback when an ANN index is unavailable.

This approval does not select or admit a SQLite extension, approve a preview
database feature, change database licensing, allocate Oracle instance memory or
qualify every database/model pairing. Those engine profiles require concrete
implementation and evidence. The initial empirical Oracle test uses IVF; it
does not authorize silently replacing the current provider's HNSW recipe.

## Evidence and tradeoff

The [message-vector R&D record](message-vector-storage-rd.md) distinguishes native
storage from ANN and records current engine constraints. A disposable Oracle
23.26.3 probe has now created three independent IVF indexes at 768, 1,536 and
1,536 dimensions, verified the executed native index plans and checked cascading
source deletion. This demonstrates physical feasibility, not execution under the
approved maintenance boundary or a complete Branespace workflow.

The tradeoff is a small, auditable online DDL operation inside the trusted storage
adapter. Keeping all DDL behind the existing offline maintenance gate would
require stopping instances and performing schema maintenance when users select
new embedding models. Giving the ordinary runtime broad schema privileges would
weaken the established boundary. The approved operation confines authority to
exact adapter-owned vector objects and retains the independent DDL credential.

ADR-175's maintenance exclusion and ADR-161's pure-planner input boundary are
amended in place, with reciprocal metadata, the decision spine, security policy
and focused structural checks. No new numbered ADR or normative companion was
created. Product runtime implementation and engine qualification remain pending;
the disposable Oracle layout probe is feasibility evidence only.
