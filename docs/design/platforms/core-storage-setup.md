# Pre-Core storage setup: implementation design

Status: non-authoritative design and R&D plan. Accepted ADR-175 owns the setup and
credential boundary; ADR-174 owns managed maintenance. This document introduces
no architecture authority or release qualification.

The owner selected password entry with OS-vault storage. The minimum real outcome
is a native-authenticated browser creating a new selected Core, or reconciling its
exact interrupted setup, before ordinary Core or braneID is available. SQLite
remains the default and requires no credentials or online account.

## Existing composition constraints

- `app/server/application/main.py` selects Core storage before creating normal
  Shell authority. Do not weaken that check or mount partially working ordinary
  routes when selection fails.
- Installed and development supervisors wait for Core readiness before starting
  or exposing the Shell. ADR-126 already allows the Shell to render irreducible
  recovery while normal Core is unavailable.
- Supervisors retain shared `personal_storage_runtime` custody. Setup must branch
  before acquiring it; otherwise exclusive initialization/maintenance self-blocks.
  Retain installed-runtime/listener custody across the mode transition instead.
- `admitted_provider` is the only eligibility registry. Personal SQLite and the
  managed PostgreSQL service profile are distinct choices; the latter does not
  imply full personal Core PostgreSQL support or qualify other engines.
- Existing vault `store_secret` operations are upserts. macOS handles duplicate
  Add by updating; Linux requests replacement. Neither is the owned create-only
  primitive required here. Preserve ordinary upserts outside the reserved generated
  prefix; ordinary reads and mutations must refuse that prefix so they cannot race
  owned cleanup or expose its envelope through a generic secret interface.

## Authority and process ownership

Use a temporary pre-Core application profile with the same verified Shell and
loopback proxy. An explicit native launch fixes one home and exact Shell Origin,
then issues a separate, short-lived, one-use setup grant. A closed exchange returns
a memory-only setup bearer. It is not a normal Core bearer, presenter, browser
binding, person identity or workspace administrator credential.

Authenticate before parsing setup bodies, disclosing destination details or
resolving credentials. The narrow operation set is inspect, prepare/validate,
Create, reconcile/resume, explicit orphan disposition and existing maintenance.
No caller-supplied module, SQL, alternate home, generic vault operation or secret
read endpoint is accepted. Ordinary open/bookmarks cannot mint setup authority.

The application owns a dispatched operation independently of the HTTP request.
Expiry, browser closure and cancellation prevent new admission without terminating
an already-entered native call. Retain exclusion until that owner settles or the
process dies with its intent durable. Do not claim a hard native-return deadline
merely because an HTTP deadline or native cancellation timer expired.

Success requires verified canonical readiness and current-binding readback. Stop
the setup application and retire its authority before normal Core obtains shared
runtime custody and fresh ordinary Shell authority. Existing managed namespace
drain, generation and maintenance-barrier rules still apply.

## Owned credential representation

For password input, generate distinct high-entropy `os:` references for the exact
runtime and operator roles. User-provisioned references remain supported through
the existing path; they are never orphan-cleanup candidates.

Each generated OS-vault item contains a closed owned envelope: format version,
random custody identifier, exact reference, role, non-secret target-intent digest,
and password. Only the final member is secret material; the entire envelope stays
in the vault and is never logged. The protected local custody record contains the
matching metadata and operation state, never the password or any derivative.

The boot resolver unwraps only a reserved generated reference with an exact
matching custody record and envelope. It does not guess that arbitrary JSON stored
at an ordinary reference is an envelope. Existing explicit raw references remain
unchanged. The target digest excludes passwords, their lengths and all derivatives.
Any same-call value comparison is transient and produces no persisted commitment.

Use native creation without replacement. Serialize cooperating writers under the
home's exclusive custody. Linux's non-replacing creation flag does not enforce
attribute uniqueness: reject multiple matching items, including on readback.
For cleanup, validate the envelope and delete that exact native item while
retaining custody; do not resolve a name, release its handle and delete by name.
No claim is made against arbitrary same-user vault or filesystem tampering.

## Durable state and crash behavior

One active setup intent binds the admitted provider/profile/artifact, closed
non-secret destination, generated references and prospective store identity.
Publish it privately and durably before any vault effect. Preparation performs
no database initialization and may not silently change an existing intent.

| Group state | Meaning and permitted next action |
| --- | --- |
| `planned` | Exact target and owned references reserved; no vault mutation entered. Explicit Create may begin credential creation. |
| `writing` | At least one credential write may have entered. Reconcile exact references; only roles proved unentered may receive new input. |
| `credentials_verified` | Every required envelope has exact owned readback. No database initialization has yet been dispatched. |
| `storage_entered` | Persisted before destination/binding publication or initializer dispatch can reference credentials. Credentials are retained; only exact storage reconciliation/resume follows. |
| `published` | Canonical initialization/admission and current selection verified. References remain live boot custody. |
| `abandoned` | Explicit disposition of a never-adopted attempt. Unresolved references remain tracked and cannot be reused. |

Each role records a durable `write_entered` marker before calling its native
create. An acknowledgement followed by exact owned readback permits `verified`.
A crash after the marker may have happened before, during or after the native
call; the record alone cannot distinguish them.

| Readback after uncertain creation | Result |
| --- | --- |
| One exact matching envelope | Confirm current owned custody without password reentry or another write. |
| Mismatch, foreign item or duplicates | Fail closed; do not overwrite, adopt or delete it. |
| Vault inaccessible | Preserve unresolved custody; offer explicit read-only reconciliation later. |
| Missing item | Preserve uncertainty. Absence does not prove the earlier effect aborted or cannot appear later. |

A typed native precondition refusal may prove that this particular call never
entered mutation; it says nothing about earlier calls. Only proved-unentered roles
may accept explicit fresh input without abandoning the attempt. Never replay a
write automatically after transport failure, timeout, process death or reload.
After input is dispatched, clear browser fields and release application references
when the operation no longer needs them; do not promise secure memory zeroization.

The `storage_entered` boundary is monotonic. Even an absent staged/current file,
failed authentication, unavailable database or unknown initialization outcome
cannot move it backwards or justify deleting credentials. Database and local
publication are different transactions. Existing exact initialization receipts
and staged/current settlement remain the database recovery mechanism.

Before readiness is reported, prove the generated credentials still match their
owned custody and the canonical initialization/admission evidence binds the exact
non-secret destination and references. Do not fabricate earlier DB-backed secret
lifecycle events for operations that occurred before the database existed.

## Explicit orphan disposition

Cleanup is available only before `storage_entered`, with no live native writer and
no staged/current reference. Reserve the cleanup action durably before deletion.
An acknowledged exact-item deletion may settle its owned custody. Loss of a
delete acknowledgement leaves an inspectable uncertain state; a replacement item
is never deleted. After `delete_entered`, the single original create already had
positive owned readback and no future create or reference reuse is permitted.
Under exclusion, absence may settle present custody without claiming which delete
received an acknowledgement. An outstanding delete cannot later create an item.
This does not apply to missing `write_entered` custody, which remains unresolved.

An operator may explicitly abandon a never-adopted attempt even when its possible
orphan cannot be resolved. Keep its minimal non-secret reference/custody record.
A still-live native owner must first settle; abandonment does not cancel it or
prove cancellation. An abandoned intent and its references can never be adopted
by a later storage initialization.
A replacement uses fresh references and a fresh intent. Bound retained records;
at capacity refuse another attempt rather than evict unresolved records. The first
implementation should choose a small fixed operational bound and test it; it is
not an architecture constant or a general-purpose job history.

Capacity is recovered only from proven exact owned cleanup with all possible
original writers settled. An absent observation while a worker might still write
is insufficient. If process death leaves that fact undecidable, retain the record
and its capacity charge rather than manufacture successful cleanup.

Do not make abandonment available after the database adoption boundary. Retargeting
credentials, provider changes and restored-history admission remain their own
explicit operations; an unavailable store is not permission to start over.

## First implementation and verification sequence

1. Verify native create-without-replace, exact owned readback and exact-item
   cleanup on synthetic vault records. Exercise duplicate/mismatched records,
   denied/locked vaults and entered-before-call crash boundaries.
2. Build the private bounded intent and transport-neutral setup owner. Exercise
   lost acknowledgements, explicit abandonment, retention bounds and the
   irreversible `storage_entered` boundary with the real selected initializers.
3. Compose the narrow HTTP profile and native launcher using distinct setup
   authority. Prove wrong-Origin, expiry, replay and normal-Core-bearer rejection
   before body parsing, secret access or storage inspection.
4. Add the Shell Create/recovery view through its early bootstrap. Prove blank
   SQLite setup reaches ordinary pairing/onboarding without network or ID, then
   actual TLS PostgreSQL host setup persists only references and reaches the
   admitted managed profile.
5. Prove live-Core exclusion, operation survival after browser disconnect,
   process-death reconciliation, final-publication loss and fresh normal authority
   after setup teardown. Finish with independent adversarial review.

This plan is R&D. It neither qualifies production deployment nor expands backup,
restore, Windows, arbitrary provider loading or general-purpose secret management.
