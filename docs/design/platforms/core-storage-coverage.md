# Core storage coverage — 2026-10-12

This is a source and R&D evidence snapshot, not architecture authority or a
production eligibility decision. ADR-175 governs the storage boundary.

For a finite list of user journeys, their per-profile evidence states and concrete
remaining exits, use the [workflow checklist](core-storage-workflows.md). This
report supplies its detailed evidence; interface counts below are a separate
structural measure.

The [application consumer audit](core-storage-consumers.md) now enumerates 578
registered Core entrypoints across CLI/local HTTP/managed HTTP/setup, with source
handlers and workflow-family mappings. It separately records the native OIDC
callback and 130 background/offloaded-operation candidate sites. G01 is partial:
registration and surface-port wiring do not prove every inner persistence/effect
path or its authority/evidence. Existing feedback assessment is now explicit as
P25. Current workflow counts are **54 rows / 77 cells: R19, F44, P9, O1, D4**;
the dated slice counts below retain their original historical denominators.

The owner confirmed on 2026-10-12 that final/full release qualification is outside
this goal. Its absence must not hold completion open. Relevant implementation,
focused R&D verification and adversarial review remain required, followed by the
owner's manual testing on a fresh environment. Qualification limitations in dated
entries below describe evidence boundaries, not a new completion gate.

## Owner-selected completion scope — 2026-10-12

The owner selected the working first managed profile as this goal's enterprise
exit: private conversations, model runs, exact-version attachments and queues,
together with their identity, administration, maintenance and recovery boundaries.
Managed tools/computer actions, Memory/Relevance, channels and schedules are
explicitly deferred. M09–M11 now use D, which means deferred rather than complete
or enabled. Their personal selected-storage workflows remain in scope.

M08 now describes the first profile's actually exposed history, file, contextual
material and polling responses. Its linked native and real-ID/browser evidence
establishes bounded private disclosure and revocation behavior. Managed search and
streaming are not exposed; adding them belongs to the later extensions. The row
moves to R because its exit is now bounded to the owner's selected profile, not
because a new test ran. No source, route, grant or runtime profile changed.

Full release qualification remains excluded. The owner subsequently deferred
Branespace-managed backup/restore for personal Core using a remote database.
P22's PostgreSQL cell is D; this is a scope decision, not implementation evidence.
Its [authority proposal](managed-core-restore-rd.md#personal-authority-decision)
remains unaccepted future work. Existing local SQLite backup behavior and managed
enterprise recovery are unaffected. Counts at that scope decision were R18/F43/P10/O2/D4;
the final local-backup proof and acceptance review below update them to R19/F44/P9/O1/D4.
The final review must distinguish genuine implementation gaps from unqualified
deployment variants and future features; neither a deferred row nor an unrun
release verifier may be silently represented as passing evidence.

The scope review checked the current closed managed router composition and the
personal snapshot admission: ordinary local routes are not mounted remotely, and
the local-file snapshot format refuses a remote personal selection. Four current
architecture checks pass in 8.30 seconds (selected-provider composition, native
SQLite/SQL placement, data-layer independence and inbound-surface imports). A
read-only AST check of 843 adapter source files finds no cross-engine imports.
These are structural checks, not new native runtime or browser evidence. The
six-document diff, counts, new links and whitespace checks pass. Evidence is in
the directory named by `/private/tmp/current-branespace-completion-scope-stage`.
No product source, accepted architecture, test inventory or release input changed.

The architecture command was:

```sh
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_core_consumers_receive_ports_instead_of_native_storage \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_sqlite_code_lives_only_in_data_layer \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_data_layer_does_not_import_app_bootstrap_or_surfaces \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_http_surface_does_not_import_concrete_layers -v
```

## Final R&D delivery review — 2026-10-12

The selected implementation goal is complete for new instances and the owner's
first managed profile. This closes R&D delivery, not the public hosted ID product,
every deployment variant or release qualification. The owner's manual test on a
fresh environment follows. No production deployment, source freeze, dependent
repository repin or canonical release artifact was performed for this closeout.

The final scope decision defers **Branespace-managed backup/restore for personal
Core using a remote database**, across the remote engines. Users retain their
ordinary database-administrator tools. Those tools are outside Branespace's
coordinated database/object/credential/execution recovery contract; their
availability is not evidence that a database rollback reconciles those other
domains. The proposal for future personal restored authority remains unaccepted.
Managed same-deployment recovery and the existing personal SQLite snapshot
behavior remain implemented within their distinct documented policies.

### Acceptance reconciliation

The completed native/interface selection and the integrated rehearsals are the
acceptance evidence, not interface-method counts alone:

- [Provider-boundary refactor](#core-provider-boundary-cleanup-and-verification--2026-10-11):
  application and executable plugin consumers use supplied Core ports. Its
  consolidated SQLite/PostgreSQL selection has 2,431 distinct passing cases
  after corrections; this is reconciled evidence, not one all-green frozen run.
- Native Oracle, SQL Server and MySQL implementations have their recorded
  481/231/227-case implementation batches, respectively, plus the later common
  contextual-transfer checks. These results do not qualify every server version,
  driver installation or full browser topology.
- P08's fresh SQLite and PostgreSQL browser onboarding includes model selection,
  an actual synthetic completion, counts and restart without repeating that
  completion. L03/L04 exercise spatial readiness and approved work across
  temporary storage loss. The later PostgreSQL restart/Settings observation
  retains 141 successful HTTP responses after recovery.
- M01–M08/M12/M13 link real ID, private service, enrolled origin and browser
  rehearsals, including three distinct people, private text/files, exact
  contextual Send/Queue, explicit Resume, expiry/revocation, service/origin
  restart, missing acknowledgement, captain maintenance and reviewed restoration.
  Synthetic models/accounts and the exact composition limits remain recorded.
- ID's common configuration runs on Node/PostgreSQL and local Worker/native D1;
  the separate Registry OIDC client has its own session and no second password
  authority. Operator account provisioning/recovery, key rotation and independent
  restore reconciliation have native evidence. Public self-service account
  methods and remote hosted qualification are not delivered by this first slice.
- The [completed setup recovery](core-storage-execution.md#recovered-setup-handoff-and-principal-continuity--2026-10-12)
  closes the previously incomplete PostgreSQL lost-response/handoff check:
  one Create, explicit recovery, normal Shell entry and the same store/principal
  after process restart. The fixture cleaned its database, native vault items,
  TLS keys and owned processes.

### Preserved SQLite backup through the public CLI

Three focused existing tests passed in **2.324 seconds**:

```sh
.venv/bin/python -B -m unittest \
  tests.system.substrate.persistence.test_offline_node_snapshots.OfflineNodeSnapshotTests.test_round_trip_preserves_durable_state_and_recreates_exclusions_empty \
  tests.system.substrate.persistence.test_offline_node_snapshots.OfflineNodeSnapshotTests.test_cli_create_verify_and_restore_use_the_public_command_spelling \
  tests.system.substrate.persistence.test_offline_node_snapshots.OfflineNodeSnapshotTests.test_create_and_restore_refuse_existing_destinations -v
```

A separate subprocess rehearsal ran `python -B -m branespace init`, then the
actual `backup create --confirm-stopped`, `backup verify` and `backup restore`
commands on fresh disposable paths. Selected-port readback before and after
agrees on store, history, principal, personal profile and bundled provider.
Synthetic configuration and object bytes match, and excluded secrets/logs/runs
directories are empty. The commands start no agent work. Temporary homes are
removed. The stage named by
`/private/tmp/current-branespace-local-backup-closeout-stage` retains `commands.json`,
`result.json` and `rehearse.py`; its command was `.venv/bin/python -B <stage>/rehearse.py`.

This is preservation of the existing stopped local-file v1 format. It does not
add new-history personal restoration, reconcile an arbitrary rollback with
external effects, or prove safe execution after every later restart. P22's
SQLite exit now states that bounded preservation explicitly; its remote cell is
deferred, not marked passing.

### Adversarial source and behavior review

The final challenge pass revisited the implemented boundaries against the
[causal review](identity-shared-core-causal-review.md), ADR-173/174/175 and the
owner's scope decisions. It reviewed these concrete rejection scenarios:

| Counterexample | Implemented boundary and reviewed evidence |
| --- | --- |
| Ordinary application work silently chooses a concrete database or a different history. | `app/runtime/storage/selection.py` is explicit startup composition; consumers receive sessions/ports. Artifact, profile, destination and history mismatches refuse admission. Source/import checks include executable plugins; adapter internals remain independent. |
| Y guesses X's conversation/file or an administrator treats a role claim as private-content authority. | `managed_access/admission.py` verifies the configured proof, current namespace/history, canonical active membership and private scope in the selected transaction. Managed metadata/artifact owners use it. The closed managed router never mounts personal inspection routes; M03/M08/M12 retain negative real-interface evidence. |
| A stale process releases data or a migration overlaps an admitted request. | The namespace admission barrier intersects ordinary selected transactions; generation validation occurs after the writer gate. The adapters own native lock/DDL mechanics. M06/M13 and native namespace tests cover duplicate owners, drain, interruption and stale authority. |
| Sign-in alone restarts a queue, or a duplicate promotion dispatches twice. | `ManagedHumanSessions` removes queue arms with the exact session; promotion checks private scope, current enrolled origin, revisions and exact head. A duplicate receipt contains no execution assignment. M05/M08 cover explicit Resume, expiry/sign-out and exact attachments. |
| Lost acknowledgement or later revocation causes automatic effect replay or turns unknown work into success. | Managed completion authenticates retained prior-attempt custody and returns an already-unknown turn unchanged. Fresh human/node authority is separate. M13's native and real-browser proofs retain uncertainty after one physical model call. |
| A restored database reactivates stale authority, or ID/Core repair needs the broken login it is repairing. | Managed restore uses independent captain custody, external history admission and complete retained-tail review. ID reconciliation uses independent current account/client evidence and retires restored sessions, one-time credentials and keys. Their operator paths and migration ownership stay separate. M07 and native ID restoration/rotation cover these boundaries. |
| Personal use depends on ID, or public Registry login implies publisher/enterprise administrator rights. | Personal startup provisions a local principal without ID. ID/Core and Registry communicate through purpose-bound OIDC; Registry discards issued tokens for its separately scoped session and retains domain authorization. No public federation or implicit publishing grant is enabled. |

The review also inspected ID's shared authentication configuration, Registry's
OIDC callback/session boundary, selected storage admission, managed service/router
composition, private disclosure, human-session queue custody, maintenance and
restore composition. No new material defect blocking the selected delivery was
found. This is a substantive bounded review, not a claim to have individually
audited all 578 registered entrypoints or proved all distributed schedules.
Existing failure evidence is retained; no integrity check was weakened.

### Remaining evidence and product limits

The broader P/O cells remain visible in the workflow index. They include the
full combined browser fault/performance matrix, G01's exhaustive per-operation
and background evidence catalogue, named enterprise issuer qualification and
binding-change journeys, future ID schema upgrades/remote deployments, and ID's
publication license/dependency review. Public signup/email verification and
recovery, GitHub/passkeys/MFA are not implemented. These are not claimed as
finished features of the first private ID slice. Core's five adapter engines
do not establish corresponding ID adapters; private cohosting is proven first
on PostgreSQL, with separate roles and namespaces.

One earlier transient approval-read 503 lacks a retained response body; its
cause remains unproven. Subsequent bounded startup/Settings and approval-recovery
checks pass, and no automatic approval or replay follows an unavailable read.
There is no agreed numerical latency SLO or every-topology performance claim.
The existing unrelated ADR-133 scheduler assertion, three release/development
inventory assertions and recorded pre-existing structural violations are not
silently repaired or declared green by this work. No full repository or release
suite was run for the documentation-only closeout.

G02 now records **focused consolidated R&D acceptance**, not a new monolithic
current-source run. Final workflow counts are **R19/F44/P9/O1/D4**; they describe
the retained evidence baseline, not a percentage of unfinished implementation.
The scoped final diff and documentation verification are retained under
`/private/tmp/current-branespace-personal-recovery-deferral-stage`.

## Current startup and catalog observation — 2026-10-12

Three fixed current-source samples use the real assembled HTTP application and
fresh native TLS PostgreSQL. Each starts five concurrent reads (model-only,
sequential and function-tool Profile catalogs, onboarding and Relevance
maintenance authority), followed by the selected Agent's model-authority read.
All 18 requests return HTTP 200, and each sequential Profile reports available.
The combined samples take **3.6887, 3.6298 and 3.4976 seconds**. Sequential catalog
reads take 2.20–2.36 seconds; the subsequent authority reads take 1.29–1.33 seconds.
This confirms the current workload under this fixture. It is not a controlled
comparison with the earlier implementation, a LAN/cloud latency guarantee or
proof of every Settings/browser path.

The separately bounded browser attempt uses a fresh home, normal CLI/Vite startup,
the PostgreSQL setup form and native OS-vault password custody. Storage creation
publishes successfully, Continue reaches the normal Shell, and local-only plugin
selection reaches Step 2 of model onboarding. The attempt is stopped within its
nine-minute fixture budget before inference configuration, a model call or restart.
It therefore remains **partial**, not a passing combined journey or a demonstrated
application timeout. The attempted cross-command browser request capture returns
an empty list and supplies no timing evidence; the timings above come only from
the separate HTTP measurement. Earlier P08 browser/restart evidence is unchanged.

The absent SQL Server choice in this browser matches the setup catalog's
native-driver availability requirement: the current host reports no usable
ODBC Driver 18. It is not evidence that the SQL Server provider or its form is
unimplemented. No driver was installed or deployment changed for this PostgreSQL
observation.

The real-interface commands and temporary runners, measurement JSON, partial
browser result and cleanup evidence are retained under the target of
`/private/tmp/current-branespace-startup-catalog-stage`. The measurement command is
`python3 <stage>/run-measurement.py current`; the bounded browser command is
`python3 <stage>/run-browser.py`. All owned servers, the database container, native
test vault entries and the browser session are removed; fixture database passwords
and TLS private keys are deleted. No product source changed, no release gate ran,
and workflow counts remain **R17/F42/P12/O6**. L01 remains partial for its stated
browser exit, rather than reopening a passed slice or inventing an optimization
without a current failing workload.

## Focused PostgreSQL startup, restart and Settings — 2026-10-12

The current PostgreSQL startup failure did not reproduce in a focused browser
check. A fresh native TLS database is initialized through the normal CLI; the
actual authenticated onboarding HTTP interface configures its Profiles. Normal
CLI/Vite startup then supplies browser authority. The browser explicitly grants
the selected Agent's permissions and sends one synthetic prompt through the
composer. It completes with one answer and 16 tokens; the UI reports 18 seconds.
The model records one Agent completion and one separate Memory-retention call.

An operator-triggered Core process restart leaves that same browser page open.
Authority renews automatically, the same answer/token count remains visible, and
the composer accepts an unsent draft with Send enabled. No page reload, Refresh,
second prompt or renewed model grant is needed. Settings Overview populates,
including 32 total tokens from the two model calls. Settings Profiles displays
the two active saved profiles. The final check finds no alert or “Run profiles
unavailable” notice and still exactly one Agent completion.

Content-free browser Resource Timing records include 69 requests across restart:
60 HTTP 200 and nine entries without a completed response. Console evidence shows
the deliberate outage's proxy/renewal failures. Subsequent catalog reads return
200 in 1.93–2.57 seconds. A separate capture spanning Settings startup records
**141 HTTP 200 responses**, including the Profile catalogs, settings and token
usage. Fifteen-second corpus-revision requests are long polls, not Profile query
latency. These captures are overlapping observations, not 210 distinct test cases
or a causal performance comparison with historical source.

The earlier full-wizard retry reaches saved inference/embedding defaults and
conversation/relevance authorization, then hits its nine-minute fixture cleanup
deadline during the remaining indexing review. Its evidence is partial; it does
not reproduce a product timeout. The focused check avoids repeating storage and
model-entry UI steps to isolate the actual unresolved restart/Settings behavior.
Its first Settings observation mistakenly waited for a dialog after opening the
Settings submenu. A fresh snapshot identified `All settings`; using that visible
menu item succeeds. This is a browser-driver correction, not a product change.

Adversarial classification retains the console observations instead of treating
every non-200 response as either a defect or a pass:

- The initial optional account-catalog 503 matches Ollama's absence of an account
  catalog resolver. The mounted provider supplies its ordinary model-options
  interface, which the Shell uses. The actual public-lifecycle mount test verifies
  this declared interface set.
- Spatial 403 responses match the deliberately ungranted relevance permissions;
  the Shell displays the permission action. Spatial grant/recovery coverage remains
  in L03, not implied by this check.
- One computer-approval 503 followed by scheduled-presentation 409 is retained.
  Source and focused tests preserve unavailable custody, probe an eligible live
  scheduled owner and treat 409 as no such owner; they never grant approval or
  replay work. The browser capture lacks that response body, so the exact cause
  of this occurrence is not established. It does not prevent this completed turn
  or restart, and is not evidence of a repaired approval defect.
- The existing Three.js deprecation warning remains unrelated to storage.

Verification adds **28 passing focused checks**: one native provider mount and
27 existing Shell checks for model selection and scheduled/computer presentation.
Exact commands:

```text
.venv/bin/python -B -m unittest tests.integration.models.providers.test_first_party_provider_snapshot_interoperability.FirstPartyProviderSnapshotInteroperabilityTests.test_ollama_snapshot_mounts_through_public_lifecycle_contracts -v
# From shell/web:
node node_modules/vitest/vitest.mjs run --environment jsdom src/bridge/functionTools/execution/scheduledPresentation.test.ts src/modules/agentic/profiles/modelSelection.interaction.test.ts
```

The focused fixture command is `.venv/bin/python <stage>/run-browser.py`; the stage
is recorded in `/private/tmp/current-branespace-restart-focused-stage`.
`/private/tmp/current-branespace-catalog-restart-stage` retains the incomplete
full-wizard retry. Both fixtures stop their owned Core/Vite/model processes and
containers and remove native roles/schema and synthetic credentials. The focused
fixture uses environment-backed database credentials; the wizard uses owned OS-vault
credentials. Neither is a production credential-storage qualification. Browser
sessions and temporary TLS private keys are cleaned up. Source, test identities,
dependency pins and release inputs are unchanged.

L01 is now focused: the current assembled HTTP workload and normal browser
restart/Settings path have evidence without the old reload workaround. This is
not a claim that the interrupted full wizard completed, that all database engines
share measured latency, or that P23's broader interactive cases are complete.
Workflow counts are **R17/F43/P11/O6**. Full release qualification remains excluded
from this goal by the owner's explicit decision.

## ID encryption-secret rotation — 2026-10-12

ID now accepts an explicit protected versioned key set in its existing Node/D1
secret file or Worker secret binding. Plain secrets select version 0. The shared
configuration supplies the exact key set to Better Auth 1.7.7 and explicitly pins
hashed client-secret/opaque-token storage; unrelated host `BETTER_AUTH_*` values
cannot select an extra authentication key set. Restoration journals bind the full
resolved key configuration, including decryption overlap.

The independently authorized `rewrap-keys` operator command requires closed
maintenance. It validates the credential/public-subject profile and all existing
signing-key ciphertext before writing. The pinned library owns envelope parsing,
encryption and decryption. Conditional updates preserve concurrent changes instead
of overwriting them; a final read verifies that all stored signing keys decrypt
using only the current key. Partial native writes retain configured overlap and
explicitly resume. Already current ciphertext is unchanged on a repeated command.
No account, client, signing-key identity, public key or expiry is replaced.

Two native scenarios pass through compiled Node/TLS PostgreSQL and compiled
Worker/local D1. Each checks missing-key preflight refusal, rejection of pairwise
subjects, an actual trigger failure after the first of two writes, maintenance
persistence, explicit resume, idempotent completion, old-key retirement, restart,
fresh public-PKCE and confidential-client login, stable subjects and public keys,
and verification of a previously issued token. The confidential client continues
to use its existing secret. Both versioned and older bare-hex library ciphertext
are exercised. Only synthetic disposable keys/data are used.

The probe and native cases also establish a material behavior boundary: changing
the current secret invalidates old ID browser cookies, but an issued authorization
code can still be redeemed within its normal lifetime. JWT signing keys remain
the same, so existing tokens retain their expiry and verification behavior.
This is planned encryption-key rotation, not emergency revocation. Core and relying
applications retain their independent authorization/session rules. The
[operator runbook](../../../../branespace_web/apps/id/docs/README.md#planned-id-encryption-secret-rotation)
records exact steps, overlap custody, interruption handling, bounds and limitations.

**25 distinct ID checks pass:** six signing/encryption-key checks plus 19 existing
restore, protocol, consent and operator checks. The optional native Node operator
case was separately enabled and passed on an owned TLS fixture. The shared
confidential-login helper was rerun through both client-repair and key-rotation
native cases. An initial PostgreSQL assertion incorrectly compared JWKS row order;
the retained failure shows identical key members in a different order. The corrected
key-set comparison passes without changing the implementation.

Build/typecheck and affected structure/diff checks pass. No dependency, Core
provider, Python test identity, ADR number or release artifact was added. ADR-173
already owns ID credential/signing-key authority; the register's admission gate
does not justify a new provider-specific operational ADR for this command.
Exact commands, bounded diffs, source hashes, probe/failure logs, causal review and
cleanup are under `/private/tmp/current-braneid-secret-rotation-stage`'s target.

I06 remains partial for remote platform replacement and schema-upgrade evidence.
The combined product closeout and release qualification have not run. Counts stay
**54 rows / 77 cells: R17/F42/P12/O6**. No claim of arbitrary rollback detection,
global writer exclusion, remote Cloudflare qualification, emergency key compromise
response or support for other account/client profiles follows from this slice.

## ID restored-client repair and recovery completion — 2026-10-12

The ID operator now repairs supported conflicting client registrations inside the
same closed restoration procedure. It retains the client/account IDs and proves
that the restored client identity, owner, authentication method and application
type match independently captured current evidence. Currently revoked, missing
or unsupported clients stay closed. The existing owner must authenticate; another
account cannot approve the repair. New callbacks and narrow scopes are explicit
operator input. Repair cannot reopen or alter shared resource policy.

Confidential client secrets are freshly generated by the pinned authentication
library and written to a new protected output before activation. Public native
clients retain PKCE without a secret. Prepared registration fingerprints are
journaled before activation. A failure after saving credentials keeps activation
unconfirmed; a fresh database check settles the result without blindly rotating
again. The output marker is `repair_prepared`, not proof of completion.

Reconciliation now leaves a `reconciled` repair window. A separate
`recovery-finish` verifies the actual active registrations, refuses an unapproved
active or changed approved client, retires temporary operator sessions/one-time
attempts, and only then writes `complete`. The library was observed to acknowledge
sign-out even when a native database trigger prevented session deletion; final
completion explicitly requires that deletion to succeed. Completion consumes the
repair window, and maintenance reopening is still a separate operator action.
ADR-173 and its register entry clarify this lifecycle within the existing
owner-approved restoration boundary; no new ADR or architecture companion was added.

Four native recovery cases pass across compiled Node/TLS PostgreSQL and compiled
Worker/local D1. The repair cases cover confidential and public native clients,
stable subjects, real code/PKCE exchange, Core-resource token issuance, rejection
of both historical confidential secrets and the historical callback, current-owner
and method changes, wrong owner, inactive resource policy, credential retention
failure, activation failure, sign-out deletion failure, final-state tampering,
completed-journal rejection and protected output custody. They use actual storage
fault triggers and real operator processes. The two repair cases were rerun after
adding the public-native branch; this is four distinct cases, not six.

Verification adds **15 distinct passing existing ID protocol/consent/operator
checks** (14 in the combined run plus the separately enabled native Node operator)
and **38 passing identity/ADR checks**: **57 distinct passing checks** in this slice.
Build/typecheck, Ruff, scoped whitespace and all five affected structure scopes
pass. No Python test inventory entry or cap change was needed. Earlier failed
assertions/build output remain in the evidence directory with their corrections:
HTTP 400 versus 401, a shadowed fixture variable, the library's acknowledged failed
sign-out, and a generic test helper requesting scopes outside the native profile.
They are not passing evidence and are not reported as production defects.

The exact commands, source hashes, bounded before/after diff, causal/failure review
and cleanup record are retained in the directory named by
`/private/tmp/current-braneid-client-recovery-stage`. Synthetic credentials,
archives and authority journals are excluded; owned fixtures clean them up.
The earlier restoration/startup section below records its own preceding scope.

I06 remains partial for the separate operational exits in the checklist; current
counts stay **54 rows / 77 cells: R17/F42/P12/O6**. Remote Cloudflare replacement,
encryption-secret rotation, schema upgrade and the combined product closeout are
not established by these focused checks. Missing-current-state disaster recovery,
owner/method conversion and shared-resource policy repair remain outside this
bounded profile. The four previously retained wider metadata failures were not
rerun or resolved by this slice. No release qualification, public deployment,
dependency repin or unrelated Core adapter change was performed.

## ID restoration and startup schema admission — 2026-10-12

The owner selected password preservation only after reconciliation with independent
current-state evidence. ADR-173 and the decision register now record that bounded
rule; Core restoration still cannot restore or authorize ID. The original native
PostgreSQL rollback counterexample restored a revoked session, consumed code and
older password while retaining the issuer/account ID. That failure evidence is
preserved, rather than treating identifier continuity as credential freshness.

ID now has separate `recovery-capture` and `recovery-reconcile` operator commands
for Node/PostgreSQL and D1. The shared policy uses Better Auth's existing adapter
and a protected external journal. Closed maintenance precedes current-state
capture and native replacement. Matching credential/account bindings preserve
passwords; changed, deleted or rebound accounts stay closed until explicit
account recovery. Clients require separate selected-ID approval against current
registration, credential and resource evidence. Unsupported client authentication
methods remain disabled because their replay state is not covered by this profile.
Restored sessions, one-time credentials, token rows, consent and signing keys are
retired. Issuer and account/client IDs remain stable, including disabled records.

The [operator procedure](../../../../branespace_web/apps/id/docs/README.md#recognized-id-restoration)
defines journal custody, current-state freshness, writer exclusion, explicit
reopening and interruption handling. An environment flag on the CLI is not proof
that other service processes stopped. Runtime maintenance configuration is outside
the restored database; the commands never reopen it. A completed journal refuses
reuse, but a trusted operator must preserve its authoritative current copy. This
is recognized restoration, not arbitrary rollback detection or protection from
the host/DBA. Cached keys/tokens and other applications' sessions retain their
independent freshness rules.

Two disposable real-interface rehearsals pass on the compiled Node service with
native TLS PostgreSQL 17 and on the compiled Worker with native local D1. They
cover a real snapshot rollback, unchanged/changed/deleted/rebound accounts,
revoked/changed/unapproved clients and resource policy, missing/wrong evidence,
consumed codes and revoked cookies, explicit client reapproval, fresh OIDC/Core
tokens and stable identity. Native deletion failure interrupts reconciliation
after partial changes; closed ingress persists, changed approval cannot resume,
and explicit same-approval resume completes. The PostgreSQL rehearsal changes a
neighboring namespace after backup and proves that ID restore does not rewind it.
Previously issued tokens still verify against independently cached old keys;
they fail against ID's new published keys. No immediate global revocation claim
is made.

A separate reproduction found that awaiting Better Auth initialization did not
stop Node from listening on an empty ID schema. Node now awaits the library's
schema check before listening. Two native schema cases cover missing tables,
missing columns, incompatible required columns, runtime DDL denial, explicit
operator repair and restart. Worker authentication likewise refuses a missing
D1 schema without automatically creating it.

Verification for this slice:

- ID build/typecheck passed. The affected protocol, consent, operator, signing-key,
  startup and recovery modules have **22 distinct passing tests**. The optional
  native Node operator case was initially skipped, then explicitly enabled and
  passed against its own disposable TLS PostgreSQL fixture. Review changes reran
  the exact native recovery cases, not the full product suite.
- **17 Core OIDC checks** passed with owned loopback sockets. **38 identity/ADR
  checks** passed, including the updated recovery invariant and seven decision
  register/metadata checks. Ruff and the five affected structure scopes pass;
  no new Python test identity or inventory allocation was introduced.
- A broader metadata-module run retained four failures outside this slice:
  the ADR-133 closed-runtime wording assertion and three dependency/release-set
  assertions involving the already changed development dependencies. Those
  files were not modified here; the whole-repository gate is not claimed green.

Exact commands, bounded diffs, failure evidence and cleanup records are in the
directory named by `/private/tmp/current-braneid-recovery-stage`. Synthetic
credentials, database archives and reconciliation journals are excluded from
retained evidence; the owned fixtures remove them during cleanup.

I06 remains partial. Remote Cloudflare replacement, missing-current-state disaster
recovery, conflicting-client administrative repair, encryption-secret rotation,
schema-upgrade/release rehearsal and the combined product closeout remain outside
this evidence. No public deployment, new dependency, release repin or canonical
qualification ran. Workflow counts remain **R17/F42/P12/O6**.

## ID signing-key rotation — 2026-10-12

The shared ID configuration now uses Better Auth 1.7.7's 30-day signing-key
rotation interval and 30-day public verification overlap. ES256, encrypted
private keys, token lifetimes, account identity and Core authority remain under
their existing owners. This is an implementation setting within the accepted
identity boundary; no Core adapter, schema or architecture authority changes.

The original ID brief requires signing-key operations. The first fast protocol
reproduction proved that replacement keys had no expiration. The initially
suspected resource algorithm-pin incompatibility did not reproduce through the
actual OAuth flow, so that registration code was preserved. After configuring
rotation, the same scenario passed on Node with native TLS PostgreSQL and the
compiled Worker with native D1, as well as the fast Node/SQLite protocol fixture.
The final three cases include four concurrent code exchanges at key expiry,
verification of old/new tokens during overlap, stable issuer/subject, encrypted
stored keys, key/session restart persistence and removal from published JWKS
after the grace period. Fixture-only timestamp changes exercise real library
behavior; they do not simulate thirty days of deployment operation.

Final distinct evidence:

- In `branespace_web/apps/id`, `npm run build` and subsequent `npm run typecheck`
  pass. `ID_TEST_DOCKER_TLS=1 node --experimental-strip-types --test
  --test-timeout=30000 tests/signing-keys.test.ts` passes all three runtime cases.
- `node --experimental-strip-types --test --test-timeout=30000
  tests/protocol.test.ts tests/consent.test.ts tests/operator.test.ts` passes
  14 cases and initially skips the optional PostgreSQL operator case. That exact
  case then passes with protected `ID_TEST_OPERATOR_DATABASE_URL_FILE` and
  `ID_TEST_OPERATOR_DATABASE_CA_FILE` inputs from an owned TLS fixture. These are
  15 distinct regression passes, not a claim that a skip passed.
- Core's `.venv/bin/python -m unittest -v
  tests.integration.governance.managed_access.test_oidc` passes 17 cases after
  repairing a demonstrated diagnostic classification loss: the owned transport's
  response-size rejection now remains a fixed, content-free authentication error.
  It still rejects the response and consumes the login attempt without retry.
- With `BRANESPACE_ID_SOURCE_ROOT` set to the actual web source, the
  `test_issuer_deadline` and `test_managed_native_flow` modules pass eight cases.
  The latter runs three real ID logins through private-CA HTTPS, private Core
  metadata, revocation and service-repoint refusal. Core's retired-key check uses
  a protocol fixture; it is separate from this actual-ID integration proof.

The adversarial pass covered concurrent issuance, key overlap/retirement,
wrong issuer/audience, identity continuity, no role escalation, credential-safe
errors, bounded issuer transport and no automatic retry. The stale test inventory
is reconciled against all discovered IDs without reclassifying or omitting any
module. Source/test structure, Ruff, TypeScript and whitespace checks pass.

Evidence and preserved initial failures:
`/private/tmp/current-braneid-key-rotation-stage`. Disposable PostgreSQL containers,
D1 persistence and protected operator inputs are removed by their owners. This
is focused R&D, not Docker-image or remote Cloudflare release qualification.
Existing R&D keys without expiry are not retroactively migrated. The ID encryption
secret is separate from signing keys; its rotation, ID backup/restore and schema
upgrade rehearsals remain open. I06 moves from **O** to **P**. Counts become
**R17/F42/P12/O6**; the whole goal remains active.

## Managed attachment selection and exact recipient — 2026-10-12

The Shell now selects newly uploaded private files, displays the exact profile,
model/provider and egress class, and requires fresh recipient confirmation for
Send or Queue. Confirmation carries the displayed model-authority digest through
local custody, canonical acceptance and origin assignment validation. A changed
recipient refuses new work before material release. Refreshing the recipient,
changing context/conversation/profile/material, or attempting submission consumes
or invalidates confirmation. An unconfirmed upload retains its import UUID and
blocks submission until the user explicitly discards that failed selection.

The real-ID browser rehearsal uses a fresh PostgreSQL managed service, a SQLite
origin, native OS-vault credentials, the actual standalone Engine and a synthetic
capturing model. A 44-byte direct attachment and a 384,000-byte queued attachment
arrive byte-for-byte exactly once. The queue remains pending before explicit
Resume. Both canonical turns complete, both origin custodies settle, and normal
Refresh displays both completed request/response pairs. This proves newly selected
files. Additional completed-version transcript controls and reuse are optional
Shell enhancements, outside this goal's completion requirements.

The rehearsal exposed a real history-read defect: its old text-only profile guard
rejected completed contextual turns. The reader now admits the existing contextual
profile while retaining canonical lifecycle, ownership, lineage and bounded text
checks. It does not read or return attachment bytes. The focused private-history
module passes **36 checks on SQLite/PostgreSQL**, including both new contextual
regressions and existing revocation, substitution, deletion and cursor checks.

Accumulated evidence for this slice contains **166 distinct passing backend checks**
and **113 Shell checks**. It includes exact-recipient preview/privacy, stale
confirmation, changed runtime recipient, origin-assignment substitution, direct
and queued custody, upload uncertainty, conversation switches and 32 architecture
checks. Shell typecheck, Ruff, whitespace and 17 affected directory checks pass.
The inventory remains 1,629 lines under the owner's 1,700-line exception.

Adversarial review found and fixed the queue-busy flag surviving a conversation
switch; it also checked consent lifetime, duplicate/uncertain dispatch, retained
imports and both sides of the recipient comparison. No new durable decision or
ADR number is introduced. The browser retains initial failed collector/rehearsal
logs: immutable-value serialization was corrected, a restart of the modified
frozen fixture failed and was cleaned, and the final queue inspector needed a
bounded wait for its visible button. No failed or uncertain submission was replayed.
The successful final rehearsal started from fresh consistent source/data.

Evidence, per-test identities, source snapshots and cleanup records are indexed by
`/private/tmp/current-managed-attachment-ui-stage`. The owned runtimes, browser
sessions, temporary homes, container and exact vault credentials are removed.
This is focused R&D, not release qualification or a browser matrix across all five
engines. M08 remains **P** for scoped search and stream batches; overall workflow
counts remain **R17/F42/P11/O7**.

## Managed contextual queue promotion — 2026-10-12

This subsection records the earlier queue-only stage. Its then-open Shell
selection and real-ID browser work is addressed by the selection slice above.

M08's service-owned queue now carries exact attachment selectors and explicit
consent through the local HTTP endpoint, durable pending input, origin preparation,
first acknowledged promotion and actual Engine/model settlement. Text edits keep
the exact selected versions and captured recipient. Enqueue validates current
private ownership and bounds; promotion rechecks ownership, material, captured
selection, grants and the exact enrolled head under its native transaction.

The additive `managed-contextual-inputs.v1` contract retains the original text
command encoding and text-only contract. Its promotion response alone may use
the existing contextual 24 MiB body/34 MiB worker envelope. Ordinary queue requests
and metadata responses keep their smaller bounds. No raw artifact bytes are
stored in pending commands, events or origin custody, and duplicate promotion
returns no assignment or material. An older text-only client cannot read a
contextual command or promote its material under the text contract.

**90 distinct focused checks pass**, including nine identical native TLS scenarios
on SQLite and PostgreSQL: exact completion after a text edit; FIFO and duplicate
inspection; the local HTTP dispatcher with fresh sign-in plus explicit Resume;
uncertain origin commit before vault creation; lost promotion acknowledgement;
missing material before acceptance; assignment substitution; incompatible text
contract; and absent consent, foreign/unknown versions and repeated versions.
The file is 360,000 synthetic bytes, so the actual accepted response exceeds the
old 256 KiB bound. The deterministic model receives the exact bytes once through
the actual Engine. The ordinary text queue, node/human credential transport,
shutdown/arm ownership, HTTP boundaries and 32 architecture checks also pass.

The Shell bridge now validates the complete contextual command and rejects raw
bytes, malformed identity, invalid metadata, excess material and missing consent.
Queue inspection displays exact file-version metadata and explains that a text
edit preserves those selections. **15 Shell interaction/client checks and the
full Shell typecheck pass.** This is read/inspection composition; the file-selection
and exact-recipient consent controls remain unfinished. The interaction fixture
reports the existing JSDOM `scrollTo` warnings; no browser rehearsal is claimed.

The separate actual-ID session-arm module was collected but its ten tests skipped
because this run did not supply the ID source environment; they are not included
in the 90 passes. The queue scenarios use a signed protocol issuer. This step does
not claim a real-ID browser attachment journey or a new qualification of Oracle,
SQL Server or MySQL queue behavior. Their attachment execution evidence remains
in the independently verified service/origin slice below.

Adversarial review traced queue edits, command/object identity, current disclosure
authority, transaction acknowledgement, material substitution, old-contract intake
and retained attempt ownership. It found no new durable architecture decision.
The existing managed preset list exposes display names only, so the next Shell
step must add exact model-recipient display before attachment consent. Shell
selection, real-ID browser attachment execution, scoped search and stream batches
remain open; M08 stays **P**, with overall counts **R17/F42/P11/O7**.

Logs, exact test identities, commands and source snapshots are indexed by
`/private/tmp/current-managed-queue-material-stage`. This is accumulated focused
R&D evidence, not release qualification. Ruff check/format, whitespace and all
twelve affected source/test directory structure checks pass; the 1,629-line test
inventory is unchanged. The owned PostgreSQL container and generated credential
were removed; existing containers and unrelated source work remain untouched.

## Managed contextual transfer and native service custody — 2026-10-12

M08 now has the managed service-to-origin attachment slice. Canonical acceptance
records exact private selectors, consent and turn/version relations under the
selected provider. The first acknowledged response carries transient verified
material to the exact enrolled origin; duplicate receipts carry neither material
nor another assignment. Native local-send preparation binds selectors and consent
into durable custody before credential creation or remote dispatch. The registered
standalone Engine makes one contextual model call, and the service validates
profile/schema, accepted material and canonical model intent before settlement.

`managed-origin-contextual.v1` is separately negotiated. Model bodies and responses
are bounded to 24 MiB, with a 34 MiB isolated transport envelope for base64 encoding.
The existing text contract and ordinary control request limits remain unchanged.
Large model-start/evidence bodies require exact node/attempt proof before intake;
authority is rechecked after parsing. The 16 MiB aggregate attachment transport
passes a real TLS boundary check. Canonical workflows use a 369,000-byte synthetic
file with a deterministic local model and the actual Engine plugin.

Seven identical native TLS scenarios pass on **SQLite, PostgreSQL, Oracle,
SQL Server and MySQL**: completion/canonical settlement, durable origin custody
and restart inspection, duplicate receipt without material, revocation before new
model dispatch, lost start acknowledgement without model effect/retry, late
settlement after membership revocation and source-object loss, and rejection of
unknown/size-changed/duplicate selectors without acceptance. These 35 cases use a
SQLite origin and each independently selected service adapter. They do not prove
all five origin-store/browser combinations or production eligibility.

The native checks exposed and corrected:

- SQLite's managed-only and PostgreSQL's final turn-profile constraints omitted
  the existing contextual profile. The fresh initialization migrations now admit
  it; no existing development-data upgrade or compatibility is claimed.
- Oracle/MySQL/SQL Server held their managed owner session on the startup thread
  while HTTP admission ran on worker threads. Each adapter now owns that session
  on a dedicated thread; checks and close are serialized there, while request
  transactions keep their own connections. Cross-thread use/close, duplicate
  service exclusion and drain/replacement pass on all three native engines.
- Five SQL Server generated parameter lists still used another adapter's binding
  notation. Model-only, sequential and embedding profile creation and revision
  lookup, plus managed-context listing, now use this adapter's native binding
  helper. The actual Profile HTTP/CLI workflow, onboarding default reads,
  uncertain-mutation checks and application context join/list/leave pass.

The first MySQL fixture lacked the documented DBA trigger setting; that setting
was applied only to its disposable server. Docker then killed that server under
memory pressure while SQL Server was also running. Its failed runs are retained.
SQL Server was stopped after its passing checks, and all nine MySQL checks passed
on restart with fresh test databases. Test corrections also distinguish an allowed
accepted display label from an invalid size/identity, and remove only the attachment
object when testing late evidence; deleting all objects would also remove required
conversation content.

**141 distinct focused checks pass**, reconciled by exact test identity under
`/private/tmp/current-managed-transfer-stage`. This includes the 35 native TLS
cases, full-size transport, pre-body authentication, contextual codec/material
substitution, local custody, existing text behavior, canonical turn/model completion,
50 focused Core/architecture checks and adapter lifecycle/Profile/context regressions.
The initial three PostgreSQL custody skips were subsequently run and passed.
This is accumulated R&D evidence, not one frozen exhaustive or release run.
The adversarial pass traced release/commit ordering, exact material and credential
purposes, current dispatch authority, late evidence, duplicate/unknown custody,
owner-thread lifetime and native DDL constraints. No new authority or ADR number
was needed; ADR-136/173/174/175 retain their existing boundaries.

Ruff check/format and whitespace checks pass for the changed files. The skill's
structure checker passes all 21 affected source/test directories; the approved
test inventory stays at 1,629 lines. The four owned disposable containers and
their generated credentials/private TLS keys were removed; existing containers
and unrelated source changes were preserved. Exact logs, source snapshots and
the cleanup record remain in the disposable evidence directory above.

Queue/Shell attachment selection, real-ID browser attachment execution, scoped
search and stream batches remain open in M08. Its state stays **P** and the overall
checklist stays **R17/F42/P11/O7**. Existing private file upload/download UI is not
new Agent egress consent. The broader identity/enterprise goal remains active.

## Managed contextual origin boundary — 2026-10-12

M08 now has a focused origin execution step for ADR-136's existing
`agent.run.single_move.contextual.v1` contract. The registered standalone Engine
receives immutable exact material and invokes one registered contextual model
child. Managed binding/attribution preserve the selected execution profile;
model-start evidence must match that profile and request schema. The origin
rechecks its selected runtime and local model authority before provider custody.
No database adapter, identity mapping or existing text transport changed.

The disposable SQLite callback fixture runs the real Engine with a synthetic
capturing model. It records one physical model call, exact artifact bytes and
metadata, ordered canonical model evidence and no local Job mirror. Neither the
canonical events nor the encoded Engine result contain the material payload.
The fixture's synthetic model-call log is a test observation, not application
logging. Service acceptance and content-release authority are not supplied by
this callback fixture and are not claimed by this proof.

Adversarial input cases substitute artifact/version identity, display name,
media type and bytes, remove material or duplicate it. Each stops before the
service model-start callback and provider effect. Duplicate initial versions and
a text request under contextual attribution also fail before execution. Current
grant revocation after service dispatch denies provider custody; a lost dispatch
acknowledgement produces no model call; lost result delivery retains one uncertain
call without retry. History/tool execution families remain inadmissible under
this bounded origin attribution. The existing text wire rejects the contextual
model envelope, and its 256 KiB request/response bounds retain their native TLS
negative coverage. This is not silent network-profile expansion.

**45 distinct focused checks pass:** 39 origin/fact/lifecycle/wire cases, two
real TLS cases and four architecture checks. The positive contextual case was
rerun after adding its content-free result and old-wire rejection assertions.
Ruff check/format pass for the seven changed source/test files. The skill's
read-only structure checker passes all six affected source/test directories;
no directory, module or test-inventory exception was added.

The initial experiment hit the existing text-only attribution guard. The next
fixture run exposed a helper that stamped text-only Move lineage beside a
contextual Job; the helper now derives both from the same facts. The independent
layout check also found three pre-existing inventory mismatches: existing
`operation_observation.py` and artifact `private.py` were absent from its expected
set, while removed `model_lineage.py` remained listed. Source hashes verify that
those implementation paths were not changed here. Only their explicit test
inventory was corrected, and the exact layout check then passed. Failure logs
and exact commands remain under `/private/tmp/current-managed-contextual-stage`.

Managed service turn acceptance, private material release, bounded negotiated
transfer, queue/Shell attachment selection and real-ID browser execution remain
unfinished. The [implementation boundary and causal order](identity-shared-core-plan.md#managed-attachments-current-implementation-boundary-2026-10-12)
record those next obligations. M08 stays **P**, and the checklist stays
**R17/F42/P11/O7**. No new PostgreSQL/Oracle/MySQL/SQL Server run or release
qualification is claimed by this origin-only step.

## Spatial readiness and related-message recovery — 2026-10-12

L03 now has passing personal SQLite and native TLS PostgreSQL browser rehearsals.
Each uses a fresh disposable home, normal Core CLI/Vite startup, the installed
first-run plugin catalog and a synthetic local model. Storage and Profile
configuration use authenticated test setup/onboarding HTTP; this is a focused
readiness journey, not another complete browser-onboarding claim. Core runs
without the earlier temporary readiness observers or monkeypatches.

The Shell completes one conversation, then its Settings flow separately reviews
and grants the exact conversation-query route, embedding-model recipient and
host-managed indexing scope. Each grant returns 200. The first usable index
correctly yields no related messages in the one-conversation corpus. The user
then creates a second conversation through View → Conversation and submits one
related prompt. Once incremental indexing catches up, the live Shell displays
both messages from the first conversation as related objects. The response
contains one focus node and two non-focus nodes belonging to the first session;
the success check explicitly excludes the focus node from its related count.
Screenshots confirm both cards are visible alongside the second reply.

The retained spatial response samples distinguish the states:

| Selected Core provider | Missing usable index: 503 | Indexing pending: 425 | Accepted: 200 |
| --- | ---: | ---: | ---: |
| SQLite | 5 | 5 | 4 |
| PostgreSQL | 5 | 23 | 4 |

For each engine the accepted samples contain two empty one-conversation results,
then two nonempty second-conversation results. These are captured completed JSON
responses, not an exhaustive request count. Normal conversation Refresh returns
the same single completed canonical turn and retains the related cards. Both
replies display 16 tokens. Final counters contain exactly two Agent completions
and two separate retention calls per engine. Indexing uses two SQLite-run and
three PostgreSQL-run embedding requests; batch timing is not an Agent replay.
No source edit, browser reload, Core restart or database reset is required between
the grants, related-result recovery and refresh.

The challenge pass traced missing, active-build, lagging, promoted and quarantined
states through `resolve_host_local_query_projection`, `presentation_coordinate`
and the HTTP status mapping. Six existing backend checks pass, covering those
readiness distinctions, promotion races, current coordinates and pending-lane
eligibility. Three Shell modules pass **64 checks**: `relatedReadStatus.test.ts`,
`WorkspaceIndexingRecovery.interaction.test.tsx` and the agentic semantic
`neighborhood.test.ts`. Thus **70 focused checks pass**, with no skips. The
readiness checks keep unavailable/uncertain state distinct from empty success;
the browser assertions require actual messages from the first conversation.

An initial SQLite observation window expired before all permissions were granted.
The fresh SQLite run corrected two test locators that matched visible and hidden
renderings of the same message. Neither correction resubmitted a prompt or changed
the product. Those failures remain with the passing evidence. The PostgreSQL
browser sequence passed without a source change. The six backend checks ran in
6.01 seconds; the three Shell modules ran in 2.25 seconds. Vitest retains its two
jsdom `scrollTo` notices. Browser logs also retain model-account-catalog 503s and
Three/Solid warnings; L03's completion does not close P23/L01/L02 or claim clean
general startup, model latency, storage-outage recovery or release qualification.

Exact browser drivers, grant/query response traces, screenshots, canonical
readback, model counters, test commands/logs and source hashes are under
`/private/tmp/current-related-readiness-stage`. The final browser drivers both
report `completed: true`. All 6,975 source files captured before the rehearsal
were unchanged before this documentation update. Owned Core/Vite/model ports are
closed; temporary homes and browser profiles were removed. The exact disposable
PostgreSQL container is absent and its generated credentials/TLS private keys
were deleted. Current checklist counts are **R17/F42/P11/O7**; the broader goal
remains active.

## Administrator inspection with real ID — 2026-10-12

M12 now has a complete CLI/HTTPS rehearsal for the admitted managed model
profile. Three native clients sign in through actual ID authorization-code/PKCE
endpoints against a disposable TLS PostgreSQL service. Each creates a private
conversation, private title and private file through the admitted APIs; each can
read its own bytes. The captain's independent host authority does not become
private-content authority in that person's ordinary signed-in session.

The actual CLI parser registers 31 captain command leaves, including seven read
families. Their fields, owners and availability are mapped in the
[operator guide](managed-workspace-rd.md#inspect-permitted-operational-metadata).
The native rehearsal exercises every live read family: namespace, membership,
node, plugin, preset and exact model-grant inspection. It checks public node-ID
and credential-ID selectors, excludes the verifier value, and rejects private
canaries and credential values in command output. The complete canonical event
count and digest are identical before and after these inspections. Restore
inspection is the separately governed seventh family; the preceding M07 proof
already traverses its complete, nonempty six-page content-free review.

The new native scenario additionally verifies:

- All 18 cross-user conversation, history and file reads return `not_found`.
  Each user's conversation list contains only its own conversation. Supplying
  an administrator header and another principal ID does not change that result.
- Personal inspection and unregistered managed administration endpoints remain
  unmounted on the service. Eight HTTPS probes return 404 with `no-store`.
  Five valid personal CLI inspection commands reject the managed home at storage
  admission without returning private data.
- Revoking the third person's human membership closes that person's profile
  access. The independently provisioned captain can still inspect membership
  and namespace metadata. Namespace inspection also succeeds while the owned
  ID process is paused.
- After explicit drain, namespace inspection reports `draining`; membership,
  node, plugin, preset and model-authority inspection all refuse ordinary
  admission. Their previous success and the recorded phase transition distinguish
  these refusals from an unconfigured service.

Three distinct checks pass, with no skips. The new
`tests.integration.governance.managed_service.test_operator_inspection.ManagedOperatorInspectionTests.test_captain_metadata_never_becomes_private_content_authority`
passes in **114.75 seconds**. The existing
`test_no_first_login_enrollment_no_ambient_admin_no_scope_selector` cases on
`ManagedHttpTests` and `ManagedPostgreSQLHttpTests` both pass; these use the
protocol issuer fixture to prove that signed `admin` claims and a matching email
also grant no ambient authority on SQLite/PostgreSQL. They complement the actual
ID journey, whose account tokens carry no invented administrator role.

Two earlier runs retained test-helper failures: immutable event payloads needed
the existing JSON conversion helper instead of dataclass deep copying, and the
fixture needed to retain its already-owned ID process handle for the outage
step. The second run had already passed live metadata and private-access checks.
The corrected complete run supersedes both failures. No production source or
architecture policy changed. Ruff, formatting, whitespace and scoped source
preservation checks pass. Inventory discovery validates 18,345 tests in 1,587
modules; those discovery counts are not execution counts.

The protected stage is named by `/private/tmp/current-managed-operator-audit-stage`.
`run-native.py` runs the initial three selected `unittest` cases;
`run-native-2.py` and `run-native-3.py` rerun only the new scenario after its
helper corrections. The stage retains their exact commands, outcomes, sanitized
CLI results, canonical-preservation assertions, parser inventory and cleanup
verification. All three owned containers and temporary database credentials were
removed. The fixtures completed their process/home cleanup; the two home roots
recorded in completed inspection output were independently verified absent.

The adversarial pass traced each read through its selected namespace and owner,
checked the distinction between human membership and independent host custody,
and reviewed private-content and credential output boundaries. It found no
material product defect. This evidence admits no remote administrator API,
private-content auditor role or confidentiality from raw DBA/host/backup access.
Other engines' complete operator journeys and release qualification were not run.
M12 is **rehearsed**; M08–M11 and the broader goal remain open as recorded below.

## Real-ID browser managed restoration — 2026-10-12

M07 now combines the same-deployment restore with actual ID, two independent
Shell/local Core clients, native OS-Keychain enrollment and the standalone
Engine. ID and Core use a disposable PostgreSQL database with separate owned
namespaces. Runtime connections use verified TLS. Captain backup/restore uses
the real CLI and native PostgreSQL 17.11 utilities; the fixture substitutes only
their process transport into its owned container. This does not qualify
host-installed utility packaging or other engines' complete browser journeys.

The first real backup enrolled the protected history anchor and exposed two
composition defects: normal managed-service startup and captain model-authority
commands omitted the selected history when loading plugin runtime contracts.
Both now receive `CoreHistoryAdmission` from selected startup configuration.
The application remains behind storage interfaces; no authority is inferred
from the database being opened and no engine-specific application branch was
added. The permanent maintenance regression covers normal startup after anchor
enrollment, startup after native restore, stale-context refusal, membership
reconfirmation requirements and explicit model-authority revoke/grant.

The corrected browser rehearsal proves the following sequence:

- Each teammate creates a private conversation. One prompt completes before
  backup; another remains queued. The drained backup captures four objects,
  and normal service restart preserves the original history.
- Explicit Resume starts the queued model call. A transport cut after model
  entry retains unresolved origin custody and an uncertain delivery outcome.
  The physical model has run twice; only the earlier turn has completed.
- Before restore, the captain reads all six review pages covering 107 events
  and six newer/unresolved work facts. An incorrect review digest is refused.
  Applying the exact reviewed intent creates a new history. All 13 ID tables
  retain identical row counts and digests across Core restoration.
- Both old contexts return `workspace_changed`. Retained tokens against the
  new history return `authentication_required`; fresh ID sign-ins still return
  `membership_required` before captain reconfirmation. Fresh authorized clients
  recover their own conversations and both foreign reads return `not_found`.
- Both browsers explicitly leave their former local connection, review and
  join the new history, sign in, and enroll fresh origin-node authority through
  the captain and origin CLIs. A genuinely new prompt remains paused until
  explicit Resume. Its rendered reply is the only additional model call.

Final selected-port inspection records three physical model calls and two
completed turns/model terminal events. The historical queued input remains
unchanged, and the old uncertain custody remains unresolved at revision 8.
Neither restoring data nor signing in replays that effect. A real five-minute
token expiry delayed the final browser read; normal fresh sign-in recovered the
new reply without another invocation. The fixture also corrected path
canonicalization and evidence-serialization mistakes; their diagnostics remain
separate from the two product defects. Intermittently disabled controls required
waiting for an enabled state; this rehearsal does not close the latency rows.

Verification contains **43 distinct passing checks**, with no skips:

- The new native maintenance regression, invoked by `.venv/bin/python -B
  <initial-stage>/run-regression.py`, passes in 66.15 seconds. Earlier failing
  fixture and product runs are retained rather than counted again.
- `.venv/bin/python -B -m unittest
  tests.integration.substrate.persistence.test_runtime_storage.SQLiteRuntimeStorageTests.test_runtime_history_mismatch_is_rejected_before_plugin_registration
  tests.architecture.governance.test_accepted_identity_storage_adrs
  tests.architecture.application.test_backup_storage_boundary -v`: 34 pass.
- `.venv/bin/python -B -m unittest
  tests.integration.models.inference.test_model_inference_authority_commands -v`:
  eight pass. Ruff, formatting and whitespace checks pass. Inventory discovery
  registers 18,344 tests in 1,586 modules; discovery is not test execution.

The protected stage is named by `/private/tmp/current-managed-restore-browser-stage`.
Its `run.py`, `flow.py`, `pw.py`, `control.py` and `finish-proof.py` retain the
real-interface orchestration and assertions. `rehearsal-result.json`, complete
review pages, before/after ID and canonical records, authority denials and
rendered-history snapshots preserve the evidence. `initial-stage.txt` locates
the initial failures and final native regression. The owned database,
ID/service/origin processes and both browser profiles were removed. All seven
exact native-vault credentials were deleted and verified absent. Temporary
database keys/passwords were removed, and retained text was checked for the
synthetic passwords and private URL values.

The adversarial pass traced the selected history through startup, runtime
registration and the authority transaction; it also checked complete review,
unchanged ID state, stale authority refusal and the uncertain operation before
and after fresh work. Final source comparison preserves every unrelated file.
Documentation counts, links and whitespace checks pass. No release qualification ran.
M07 is **rehearsed** for the admitted managed model profile; the wider workflow
inventory and goal remain active.

## Real-ID browser queue lifetime — 2026-10-12

M05 now has a complete browser lifecycle rehearsal on a fresh local Core and a
disposable TLS PostgreSQL service, using actual ID sign-in, native OS-Keychain
enrollment and the standalone Engine. All input creation, sign-out, sign-in,
Resume and private-history inspection use the normal Shell/local HTTP path.
The deterministic model has a bounded timing gate; identity checks and clocks
are unchanged. This one-origin lifecycle proof complements the separate
three-user isolation evidence.

The run completed four inputs, each with one canonical completed turn, one
settled origin custody record, one model terminal event and one physical model
call:

- Two inputs initially remain pending with no local attempt or model call.
  Explicit Resume starts the first. Signing out while its model is held removes
  private access. The accepted turn then completes under its retained custody;
  the waiting second input does not start. Fresh sign-in still leaves starts
  paused.
- After another input is queued, explicit Resume starts the second turn before
  the actual five-minute access token expires. Private access closes while the
  model is held. The accepted turn can finish, but the third input remains
  pending and has no accepted local attempt. Fresh sign-in does not dispatch it;
  another explicit Resume completes it once.
- The now-empty queue remains armed. Restarting its originating Core preserves
  the three completed turns and service control revision, but loses the old
  human-session arm. After the new launch handoff and fresh sign-in, a fourth
  input stays pending until explicit Resume. Refreshing and scrolling the
  rendered history shows all four private replies; the queue is empty.

The second model entered 216.1 seconds after observed sign-in completion. Private
access closed 295.4 seconds after that completion; token issuance precedes the
completion action. The issuer resource actually uses a 300-second lifetime.
Neither a fake expiration clock nor a reduced token lifetime substitutes for
this transition.

One initial rehearsal expectation was corrected. While signed out, the canonical
turn was already completed and custody settled, but its queue entry still read
`running`. The existing authenticated queue read reconciles that entry from
canonical turns. The retained failure records this difference; the corrected
checks assert canonical completion while signed out and queue reconciliation
after fresh authorized access. No product source or authority rule changed.

The protected stage is named by `/private/tmp/current-managed-queue-browser-stage`.
The runner was `.venv/bin/python -B <stage>/run.py`; `flow.py` and `pw.py` drove
Playwright through current visible controls. `wait_queue.py`, `wait_completion.py`
and `control.py observe-queue` retain selected-port readback, sign-in/expiry timing,
before/after restart records and exact call counts. `rehearsal-result.json`, the
initial expectation record and final screenshots preserve the result and limits.
The owned database, ID/service/origin processes and browser profile were removed.
All five exact native-vault credentials were deleted and verified absent;
temporary database secrets and private browser values were removed or redacted.

The adversarial pass checked that already accepted work really entered the model,
waiting inputs had no accepted custody, sign-in alone never rearmed the queue,
and a persisted resumed control could not recreate process-local authority after
restart. No material product defect was found. Source preservation, documentation
scope/counts/links and whitespace checks pass; no product suite was repeated.
M05 is **rehearsed** for the admitted managed model profile. The broader goal,
other managed effect profiles and release qualification remain separate.

## Browser post-commit acknowledgement loss — 2026-10-12

M13 now has the remaining normal Shell/local HTTP fault rehearsal. Three fresh
local Cores join a disposable TLS PostgreSQL service through actual ID browser
sign-in, explicit trust review and native OS-Keychain node enrollment. Each
browser creates its own private conversation. The origin selects the actual
standalone Engine's managed model Profile and sends one synthetic prompt through
the rendered Shell; no application helper substitutes for that request.

The test-only ASGI wrapper withholds the successful model-evidence response after
the real route and native transaction return. Its two markers establish commit
and the real client's subsequent disconnect. The Shell retains the exact send
operation, warns against repeating it and offers inspection. Native inspection
through the selected storage ports proves one model terminal event, an
`outcome_unknown` turn and unresolved origin/retained custody. The physical model
provider ran once. Neither peer holds that operation or unresolved custody.

After both the designated service and originating Core restart, the same browser
uses the new local launch handoff, explicitly selects its saved workspace and
signs in again. Operation inspection still shows unresolved custody, engine and
model entry, and `engine_result, evidence` as uncertain phases. The local custody
revision remains **9**; canonical turn, retained custody and model-event digests
are unchanged. The model-call count remains **one**. Three additional fresh
native-client ID sign-ins recover three distinct private conversations and deny
all six foreign-conversation reads with `not_found`.

The protected stage is named by `/private/tmp/current-managed-ack-browser-stage`.
The runner was `.venv/bin/python -B <stage>/run.py`; `<stage>/pw.py` and
`<stage>/flow.py` drove the Playwright CLI using current visible controls.
`rehearsal-result.json`, before/after custody and canonical records, fault markers,
`private-recovery.json` and the rendered recovery screenshot retain the evidence.
The owned database, ID/service/origin processes and three browser profiles were
removed. All four exact native-vault credentials were deleted and verified absent;
temporary database keys/passwords were removed, and retained browser text was
checked for synthetic passwords and private URL queries.

The adversarial pass distinguished the committed model result from permission to
publish or retry the unknown turn, checked both local and canonical custody,
verified peer exclusion, and confirmed that fresh sign-in and inspection do not
replay the effect. No material product defect was found. No production source
changed, so no product suite was repeated. Source-preservation, documentation
scope/counts/links and whitespace checks pass.

Together with the earlier three-browser outage journey and permanent native
late-evidence-after-revocation scenario, M13 is **rehearsed** for the currently
admitted model-only profile. This run does not add managed tool, Memory, channel
or scheduling admission, prove production topology, or complete the broader goal.

## Native lost acknowledgement and late evidence — 2026-10-12

Two permanent native scenarios now combine the actual ID application, three
fresh private Core homes, native OS-Keychain enrollment, the standalone Engine
and a disposable TLS PostgreSQL service. Initialization, plugins, model grants
and captain changes use the normal CLI. Identity uses authorization code/PKCE
and actual HTTP sign-in/consent pages. Origin invocation uses the application
owner; execution callbacks and metadata use the real HTTPS interfaces.

`test_acknowledgement_journey.py` covers:

- **Committed evidence without acknowledgement.** A test-only ASGI wrapper holds
  the successful response after the real route and native transaction return.
  The real client's bounded transport disconnects without receiving the result.
  Durable inspection proves one committed model terminal, an `outcome_unknown`
  turn and unresolved origin/retained custody with the uncertain evidence phase.
  Service restart and repeated local intent leave those records unchanged and
  the physical model call count at one. All three authenticated clients retain
  their own conversation and all six foreign reads are denied.
- **Late evidence after revocation.** The real model runs once. The fixture
  initially supplies an uncertain observation while retaining that actual typed
  result in memory; it does not invent a successful result or invoke the model
  again. After the unknown turn is committed, the captain revokes membership.
  Human profile access returns `membership_required`, and a fresh operation
  returns `authentication_required`. After service restart, exact prior-attempt
  evidence can still record the model result. The original turn, unresolved
  custody and earlier unknown observation remain unchanged. A repeated terminal
  evidence mutation reports uncertainty and creates no additional canonical fact.

The first combined run took **294.32 seconds**: the lost-acknowledgement case
passed; the last assertion in the late-evidence case expected the wrong exception
class. Its successful preceding assertions and failure diagnostic are retained.
The correction checks the transport's `TransactionOutcomeUnknownError`, then
checks canonical state again. It also requires the fresh-work refusal's exact
authentication code, preventing an unrelated admission error from satisfying the
revocation assertion. The corrected late-evidence scenario passed in **141.90
seconds**, with no skips. These are two distinct passing scenarios reconciled
from the initial run and one focused rerun, not a frozen exhaustive-suite result.

The exact commands were
`.venv/bin/python -B /private/tmp/run_managed_ack_journey.py` and the same command
with `test_late_evidence_survives_revocation_without_rewriting_unknown_turn`.
`/private/tmp/current-managed-ack-journey-stage` names the protected stage;
`run-1` and `run-2` retain results, native service diagnostics, content-free fault
markers, completed stages and cleanup receipts. Each run removed its disposable
database and temporary database credentials. Every exact OS-vault credential
created by these cases was deleted and verified absent.

The review checked that the acknowledgement fault happens after native commit,
does not manufacture an HTTP error, and cannot pass merely because no model ran.
It also distinguished new-work authority from retained evidence authority and
checked unchanged unknown history after late and repeated evidence. No material
product defect was found; no production implementation changed. Ruff, formatting,
affected structure and whitespace checks pass. Inventory validation discovers
**18,343 tests in 1,586 modules**, using **1,628 inventory lines** within the
approved exception; it does not run the complete suite.

At this native closeout, M13 moved from partial to **focused**, alongside the
preceding rendered browser outage/restart evidence. The post-commit fault still
needed to be combined with normal local HTTP/Shell request ownership in G02.
That later browser proof is recorded above; this native composition alone is not
the complete Shell journey or production qualification.

## Managed browser partition and origin restart — 2026-10-12

A fresh disposable PostgreSQL deployment, the actual ID application, three
independent local Core homes and three isolated browsers now exercise the bounded
managed model profile through real onboarding, external-browser sign-in, consent,
native node enrollment and OS-Keychain custody. Each user creates one private
conversation in the Shell. The fixture uses the actual standalone Engine and a
deterministic model provider whose single invocation can be held before returning.

The observed journey completed these transitions:

- X starts one model call on its enrolled origin. Y's local Core restarts while
  that call is held. A TCP gate then closes the clients' real TLS connections to
  the designated service; it neither terminates TLS nor replaces responses.
- The held model is released while the gate is closed. The Shell removes private
  workspace access and retains the exact send operation for inspection. Local
  custody records engine/model entry and remains unresolved. The physical model
  call count is one; neither other origin contains that operation or unresolved
  execution custody.
- After connectivity returns, fresh sign-in reopens X's private view without
  resending the operation. Separately pausing the actual ID process and the
  disposable database makes normal private reads fail closed. Database pause
  affects both Core and its cohosted ID namespace; it is not evidence of an
  independent ID database outage.
- After both services recover, X's Core restarts. The same operation, custody
  revision and unresolved state survive and remain inspectable through the
  rendered Shell. The model call count remains one. Three fresh native-client
  ID sign-ins then recover exactly three distinct private conversations and
  reject all six foreign-conversation reads with `not_found`.

The adversarial review keeps the intervention's limits explicit. The service
gate affects all clients. It closes before the evidence POST, so this is not a
lost mutation-acknowledgement experiment. No uncertain exchange phase is recorded
for a POST that was never admitted; the original model effect still has unresolved
custody. Reconnection, fresh login and process restart grant no replay authority.
The combined post-commit lost-acknowledgement and late-evidence recovery journey
remains open in M13; focused transport/custody tests are not relabelled as that
composed proof. No material product defect was established by this bounded run.

Earlier delayed browser joins received `invalid_signature`; new authorization
requests completed successfully. The recorded error establishes signed-request
rejection, without separately isolating expiration from other signature checks.
The observation helper also needed its field name corrected from
`node_credential` to the existing `new_work_credential`. These are retained
diagnostics, not changes to authentication or custody semantics.

The protected stage is named by `/private/tmp/current-managed-partition-stage`.
Its `rehearsal-result.json`, `after-service-partition.json`,
`after-origin-restart.json`, `private-recovery.json` and browser traces record the
results. The runner was `.venv/bin/python -B <stage>/run.py`; `<stage>/pw.py` and
`<stage>/flow.py` drove the Playwright CLI through observed controls. The separate
recovery check used `<stage>/verify-private-recovery.py` with the fixture's frozen
interpreter. All owned servers, the PostgreSQL container and browser profiles were
removed; all four exact OS-vault credentials were deleted and verified absent.
Synthetic passwords and private URL queries were removed from retained browser
text evidence. Existing databases and source work were preserved.

This is disposable integrated R&D evidence. At this closeout M13 remained partial
and the workflow counts were **R12/F44/P14/O7**. No product source changed in this rehearsal, no
exhaustive suite was repeated and no release qualification was performed.

## Managed maintenance with three authenticated clients — 2026-10-12

M06 now has a complete bounded CLI/native-client rehearsal on a fresh TLS
PostgreSQL deployment with the real ID application in its independent namespace.
The permanent regression is
`tests/integration/governance/managed_service/test_maintenance_journey.py`.
It uses the normal captain CLI, native HTTPS service, actual authorization-code
and PKCE login, and three independently authenticated clients. HTTP drives the
sign-in/consent pages; this is not a rendered browser interaction test.

The successful run completed these transitions in **83.43 seconds**, with one
scenario passing and no failures, errors or skips:

- Three users create distinct private conversations. Unsupported older/future
  metadata contracts and an unsupported execution contract receive bounded 426
  responses without private content. A duplicate service using a separate
  available listener is refused while the original service remains usable.
- The captain drains the live service. All three clients lose new disclosure
  and mutation admission. A fresh ID login still succeeds but cannot reopen
  Core access. The designated service then stops normally.
- A disposable next Core artifact adds a real native migration and marker row.
  The maintenance process exits immediately after DDL and its checksum receipt
  commit, before provider admission or local binding publication. Native
  inspection proves `migrating`, one migration receipt, one marker row and no
  new provider-admission event. Both old/current service starts remain closed;
  a different recovery artifact is rejected.
- Explicit maintenance with the exact target repairs the interrupted transition.
  Repeating that command preserves the result: one native migration, one marker
  and one provider-admission event, unchanged store/history identity, and an
  advanced selection revision/generation. The previous binary is refused while
  the service is stopped, so duplicate ownership cannot mask this check.
- After restart, existing v1 clients retain their private conversations; fresh
  sign-ins resolve the same principals and private spaces. Foreign IDs remain
  denied, unsupported contracts still receive 426, and an authorized new write
  succeeds without becoming visible to another teammate.

The review strengthened the duplicate-service check to use a different port and
the old-binary check to run before restarting the new service. These remove two
ways an unrelated refusal could satisfy the intended assertion. No material
implementation defect was found in this reviewed transition. The rehearsal helper
now omits `--configuration` for the existing `maintain` command, matching its
actual CLI. The first two runs exposed only test expectations: clients return
immutable tuples, and native Uvicorn shutdown may return SIGTERM. Their failure
records remain available.

The exact runner was
`.venv/bin/python -B /private/tmp/run_managed_maintenance_journey.py`.
Its protected stage is named by `/private/tmp/current-managed-maintenance-journey-stage`;
the successful result, five completed stages and cleanup receipt are under
`run-3`. Each run used and removed its own bounded disposable PostgreSQL container.
Existing databases and application servers were untouched. The ordinary regression
module requires explicitly supplied TLS PostgreSQL, ID and Engine source fixtures.

Ruff, formatting, affected structure and whitespace checks pass. The updated test
inventory discovers **18,341 tests in 1,585 modules** and uses **1,627 lines** within
the approved exception; discovery does not run that suite. M06 is **rehearsed**
for the currently supported v1 wire profile across this storage-artifact upgrade.
This does not claim compatibility with unspecified released clients, live
executor continuation through an upgrade, other engines' composed maintenance
journeys, or production qualification. M13 and the complete fresh managed/ID
rehearsal remain separate requirements.

## MySQL and SQL Server implementation batch — 2026-10-12

**Both provider implementations and their focused native R&D verification are
complete.** They are selectable through CLI and HTTP database setup for personal
Core and the bounded managed model-service profile. SQLite remains bundled and
default; personal use requires no braneID registration. The managed topology
continues to use the designated Core service and separate operator authority.

The implementations were accumulated before native verification, as requested.
Each adapter has 164 Python modules and an 89-table native schema. MySQL packages
519 initialization statements across 36 SQL resources; SQL Server packages 408
statements across 98 SQL resources. Native SQL, drivers, locks, grants, constraints
and recovery remain inside the respective adapters. Neither adapter imports or
inspects another database engine. Host changes are limited to provider admission,
factory selection and adapter-owned setup fields.

The supported first native profiles are MySQL 8.4 with PyMySQL 1.2.3, and SQL
Server 2025 (observed 17.0.5005.3) with pyodbc 5.3.0 and Microsoft ODBC 18.7.1.1.
Both were tested over verified TLS on separate disposable Docker servers. SQL
Server requires registered ODBC 18.1 or later, host CA trust and enabled snapshot
isolation. MySQL uses an exact dedicated database; SQL Server uses a dedicated
schema and restricted login/database-user pairs. The
[setup guide](managed-core-storage-rd.md#mysql-destination) records prerequisites,
credential references and native namespace differences. This does not qualify
these engines as ID's own database adapters.

The reconciled results contain **227 passing MySQL and 231 passing SQL Server
contract/setup cases**, without unresolved cases or skips. They are a union of
the initial runs and focused corrected reruns, not a single frozen final-suite
execution. They cover queues, domain records, computer-operation custody, catalog
history, OAuth authorization stores, Relevance, memory cutover, history and
same-deployment recovery. Fresh startup, uncertain migration repair, browser
binding lifecycle and statistics also pass.

Real pre-Core HTTP setup passes for both personal and managed profiles: inspect
the catalog, prepare exact coordinates, enter both passwords, initialize and
reopen with only the runtime credential available. These tests use an isolated
backend behind the owned-vault API; they do not claim a new OS-Keychain or full
browser/model rehearsal. Wrong TLS trust/name is rejected before initialization,
and unused owned credentials can be explicitly removed. Missing optional drivers
preserve SQLite setup and its default selection.

Native repairs included MySQL alias/binding rules, mutation metadata visibility,
JSON boolean guards, self-update syntax and literal-dot timestamp constraints.
SQL Server repairs included scalar/nested JSON keys, unbounded Unicode identity
lookups, native alias visibility, event-writer lock conversion, snapshot cursor
lifetime and decoding the eight-byte counter within padded `CONTEXT_INFO`.
Triggers explicitly preserve the store's savepoint semantics; SQL Server defaults
`XACT_ABORT` to ON inside triggers even when the caller uses OFF.
[Microsoft's native semantics](https://learn.microsoft.com/en-us/sql/t-sql/statements/set-xact-abort-transact-sql?view=sql-server-ver17)
and a disposable experiment support that choice; rejection, rollback and retained
outer work are tested through the actual interfaces.

The adversarial pass tested missing/altered mutation guards, excessive runtime
privileges, rollback/change-back observations, nested and typed JSON identities,
concurrent writers, uncertain migration outcomes and restore failures. It found
that secondary SQL Server cleanup failure could replace an unknown replacement
result with a generic admission error. The correction preserves the unknown
result, retires failed custody and leaves the namespace closed to service starts;
the native double-failure regression passes. No material finding remains in this
reviewed adapter slice. Broader enterprise scale, topology and full browser/ID
workflows remain outside this evidence.

The source audit found all required bodies, call shapes and participant fields in
its **95 explicitly mapped contracts / 583 method slots** for each new adapter.
Tuple-bound handle fields were inspected separately from simple AST assignments.
This scoped map is not a completion percentage or the historical 96-contract
SQLite/PostgreSQL inventory below. All 328 adapter modules import. A disposable
wheel contains both complete SQL inventories and matching catalog fingerprints.
The two pinned Python package license texts and dependency metadata were retained;
native Microsoft/driver-manager/server distribution remains a separate concern.

Verification also includes **44 SQLite/shared-setup checks, four PostgreSQL
fixture regressions, nine Oracle memory-authorization regressions and 76
architecture checks**. The Oracle tests cover a truncated cutover predicate fixed
while implementing the batch. Oracle's first attempt could not connect: the
existing container reported an OOM kill and its instance was stopped. After
removing the two completed disposable test containers and restarting the existing
Oracle container, FREEPDB1 reopened and all nine checks passed. Existing Oracle
data and volumes were retained.

Ruff, formatting, scoped structure, diff and inventory checks pass. The inventory
contains **18,340 tests / 1,584 modules**, using **1,626 lines** within the approved
1,700-line exception. Inventory validation imports/discovers tests; it does not
execute that full suite. Unrelated baseline source hashes are preserved.

Protected evidence lives under the stage named by
`/private/tmp/current-branespace-mysql-stage`: `mysql-distinct-contracts.json`,
`sqlserver-distinct-contracts.json`, the numbered `*-contract-run-*` reports/logs,
`native-provider-interfaces.json`, `native-wheel-resources.json`,
`native-driver-licenses.json`, `native-adapter-verification.json` and
`native-adapter-closeout.json`. Exact selected test IDs accompany the reports.
The native commands were `.venv/bin/python /private/tmp/mysql_contract_run.py`
and `.venv/bin/python /private/tmp/sqlserver_contract_run.py` followed by the
recorded module/class/test IDs. The Oracle follow-up used
`.venv/bin/python /private/tmp/oracle_consolidated_tests.py OracleMemoryAuthorizationContractTests`.
Original failures remain available, including an incorrect runner test name that
was corrected before the successful recovery check.

E02 and E03 are **focused**. No release qualification, public deployment,
production migration or whole-goal completion is claimed.

## Oracle implementation batch in progress — 2026-10-11

**Batch implementation and focused R&D verification completed on 2026-10-12.**
Oracle is now selectable for personal Core and the bounded managed model-service
profile. SQLite remains bundled and default. Personal Oracle needs no braneID
account; managed teammates still connect to their designated Core service.

At the owner's request, the remaining implementations were accumulated before
consolidated native verification. The batch adds **474 public method bodies across
87 classes**, including composition, preparation, browser bindings, statistics,
startup, maintenance and same-deployment recovery. These include operational/value
classes and are not a contract-completion percentage. Engine-specific driver,
SQL, locking and schema behavior remains inside the Oracle adapter. The host
selects its factory and adapter-owned setup fields at the composition boundary.

The **89-table schema and all 309 packaged statements** install on the owner's
existing `oracle-free` container through `localhost:1521/FREEPDB1`. The observed
server is **23.26.3.0.0**, with **python-oracledb 26.0.1**. Fixtures create random
dedicated owner/runtime users and clean only their users. The container, existing
data and primary listener are retained. Real Core setup requires verified TCPS,
a dedicated schema owner and a separate restricted runtime account; the ordinary
TCP listener is used only by explicitly configured disposable native tests.

The first consolidated **388-test run** exposed native defects. Corrections and
additional application checks now give **481 distinct passing Oracle/setup tests**,
with no unresolved failure or skipped case in the reconciled set. This is the
union of that pass and focused corrected reruns, not one frozen final-suite run.
Coverage includes transaction ordering, coherent reads, private ownership and
paging, queues, conversations, Relevance, browser authority, statistics, catalog
and OAuth authorization history, maintenance and restore. All ten shared history
and seven native recovery cases pass. **78 SQLite and 78 PostgreSQL checks**, plus
14 existing shared setup checks, verify the affected common fixtures and selection
behavior. These counts do not claim every application workflow is rehearsed.

Native failures corrected in this batch included JSON lifecycle filtering,
reserved column/bind/alias names, tuple encoding at the strict JSON boundary,
a browser-schema width mismatch, numeric comparison sentinels and nine SELECT
queries incorrectly using an affected-row-count helper. Those queries now consume
managed streaming cursors. Test-only corruption hooks retain actual canonical
validation and rollback assertions. Catalog guards prohibit remote resolution and
credential access while permitting the selected native database connection.

Availability evidence now checks the complete installed mutation-trigger body
through the restricted runtime's visible catalog. It also rejects DML followed by
savepoint rollback and an intervening rolled-back writer: a reverted clock value
alone is insufficient evidence of an unchanged transaction. No broad catalog
privileges or cross-engine knowledge were introduced.

Fresh factory composition has **eight passing native TLS/factory checks**. A
separate **six-check setup rehearsal** enters the actual pre-Core HTTP API, selects
Oracle, submits both passwords, initializes personal and managed stores, and
reopens their selected providers. Personal Continue retires setup authority;
runtime-only reopen works without the operator credential. The rehearsal uses an
isolated in-memory backend behind the owned-vault contract; it is not an Oracle
browser/OS-Keychain rehearsal. Hostname mismatch, untrusted certificates and
changed CA pins fail. Temporary TCPS listeners, wallets and users were removed.

Oracle recovery retains one connection and a typed Core-only logical archive;
archive contents cannot supply executable SQL or rewind a cohosted ID namespace.
The exact catalog/deployment, retained tail, explicit history transition and
external admission custody remain required. Encoded rows are bounded at 64 MiB
and each archive operation at 300 seconds. Restored triggers are recompiled before
verification. Both fresh DDL and restore can encounter
[ORA-01466](https://docs.oracle.com/en/error-help/db/ora-01466/); only a read snapshot
may restart within the bounded settling interval. DDL/replacement is never retried
when its outcome is uncertain. Interrupted native DDL requires explicit repair.

The adversarial pass covered provider selection, credential isolation, private
counts, transaction/rollback evidence, native migration/recovery and installed
resources. It found a packaging omission: the wheel did not include nested Oracle
migrations or its catalog fingerprint. Both are now packaged; an extracted
disposable wheel loads all 309 statements and the matching fingerprint. Driver
absence leaves SQLite setup/defaults working and all five Oracle regression
modules discoverable. No material finding remains in this reviewed slice.

Ruff, formatting, imports of all **164 Oracle modules**, scoped call-shape and
query-result audits, and affected structure checks pass. **76 architecture checks**
pass for package boundaries, backup composition and governing identity/storage
ADRs. Baseline hashes preserve unrelated work. Inventory validation records
**17,873 tests across 1,569 modules**, at **1,611 inventory lines** within the
approved 1,700-line exception. Inventory validation does not execute that suite.

Exact test IDs, original failures, corrected reruns and the final review are in
`oracle-distinct-passing.json`, `oracle-consolidated-*.json/.log`,
`native-factory-*.json`, `native-onboarding-*.json`, `oracle-wheel-resources.json`
and `oracle-closeout.json` under `/private/tmp/current-branespace-oracle-stage`'s
private stage. The consolidated command was
`.venv/bin/python -B /private/tmp/oracle_consolidated_tests.py`; subsequent runs
selected failed IDs and the newly added contract classes. The stage retains the
three PostgreSQL regression scripts/results and exact source hashes as well.

E01 is now **focused**. A full Oracle browser/model journey and the combined
current-source managed/ID rehearsal are not established here. SQL Server and
MySQL were still open at this Oracle closeout; their subsequent batch is recorded
above. The broader goal remains active. No release qualification or public
deployment was run.

## Oracle personal turn custody — 2026-10-11

Oracle implements **143 named store-interface methods**, plus the existing
activation-schema callable. This slice adds all fourteen `PersonalTurnStore`
methods on the existing 30-table native schema. The existing application claim
writer exercises private queue selection, claimed generation, cancellation,
restart recovery with an unknown outcome, retained remote-work inspection,
conversation history and sealed attachment first-appearance reads. These are
native persistence/owner proofs with synthetic model input; they do not admit a
complete Oracle Core process, model execution or managed HTTP/OIDC deployment.

The implementation validates the selected local identity, exact writer/snapshot,
private conversation ownership, canonical lifecycle and history before excluding
work by profile or origin. The conversation busy check spans profiles. Streaming
cursors retain malformed identities and bounded lifecycle groups, including valid
terminal histories with no mutable projection. With 101 such histories present,
selection still returns the earliest live work and rejects later invalid evidence
rather than stopping at its result limit. Missing, forged or contradictory
terminal facts cannot hide work. Cursor close is checked on early exit and decode
failure; history windows retain canonical acceptance order. Oracle's existing
cohort trigger rejects attempted sequence demotion with native error 20012.

The existing adapter-local idle-proof mechanism is composed without turning it
into dispatch authority. Its witness covers history, principal/profile scope,
canonical head and exact projection-presence/state inputs; active custody is read
freshly. Source review found that a normal connection-close failure is logged
without reclassifying an acknowledged commit. A new native cleanup receipt lets
the proof distinguish that outcome: publication requires both a settled snapshot
and confirmed connection close. Failure injection verifies that neither failed
snapshot nor an unconfirmed close publishes reusable idle evidence, while
an already committed claim remains acknowledged and inspectable.

`PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-personal-verification.py`
passes **48 tests, zero failures/errors/skips**, in 106.439s including discovery:
22 Oracle custody cases, two neighboring Oracle turn/profile cases, and twelve
shared cases each on SQLite and PostgreSQL. All selectors were resolved before
execution. Initial focused failures retain two corrected fixture assumptions:
the cancellation call's declared parameters and the native sequence-tampering
constraint. No owner rule or constraint was weakened.

`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passes **43 checks** in 31.955s. Ruff, formatting, diff and four affected structure
scopes pass. Inventory discovery validates **17,656 tests / 1,564 modules / 1,606
lines** under the approved 1,700-line inventory-only cap; it did not run the whole
suite. Exact selections, original failures, adversarial evidence, final scope and
cleanup records are retained in the stage named by
`/private/tmp/current-branespace-oracle-stage`. Owned Oracle/PostgreSQL containers
and generated credentials were removed; unrelated source work is unchanged.

The native personal-turn port is implemented and verified in this composition.
Complete intake and worker-host admission, remaining store contracts, full
schema/startup, TLS, maintenance, recovery and wider enterprise workflows remain
unfinished. E01 stays partial; Oracle is not selectable. No release qualification
or whole-product suite ran.

## Oracle sequential profiles and revision use — 2026-10-11

Oracle implements **129 named store-interface methods**, plus the existing
activation-schema callable. This slice adds the nine saved sequential/full Agent
profile methods and the exact nonterminal-revision-use query. Legacy and full
views configure one implementation and are counted once. Existing kernel owners
exercise current-family creation, no-ops, rename, family transition, defaults,
revision conflicts and tombstones. Historical-family creation remains rejected
by its existing owner. Three additional projection tables bring the implemented
native namespace to 30 tables; Oracle remains a partial, unadmitted provider.

Oracle keeps an exact profile/revision/family foreign key for saved tool bindings.
Because native parent-key updates do not cascade, a savepoint encloses removal of
old children, the guarded parent change and insertion of the new children.
Injected child-write failure restores both parent and bindings even when the
caller catches the failure inside its transaction. Native CLOBs preserve canonical
Unicode binding JSON above 4,000 bytes and exact ordinal order. Canonical facts,
profile rows and binding rows share one owned read snapshot; a concurrent rename
cannot mix their revisions. Two competing replacements admit one change/event.

The revision guard uses real application acceptance and the existing kernel turn
fact validators. A queued turn prevents deletion of its exact profile revision;
valid terminal facts release it even after removal of the mutable turn row.
Wrong source, actor, revision, incomplete closure and failure without dispatch
cannot release it. It also checks later corrupt evidence after finding a live
turn. Typed, complete inventory identities are validated before cursor/limit
filtering; foreign connections, read-only writes, missing projections and changed
binding evidence fail closed. Synthetic input object references are used; this
is not Oracle personal-worker, managed HTTP/OIDC or model-execution admission.

**39 distinct selected tests pass:** 15 Oracle profile cases, two affected Oracle
attachment/embedding cases, and 11 cases each on SQLite and PostgreSQL, including
real HTTP/CLI profile consumers on those two existing adapters. The consolidated
runner completed 38 passing cases and one test-selector load error in 80.932s;
only the omitted attachment case was run after correcting its name (1 pass,
3.815s). Passing cases were not repeated. The corrected repeatable selection is
`PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-sequential-verification.py`;
original selector evidence is retained. Earlier focused failures retain two DDL
translation errors and three corrected fixture assumptions (clock, distinct tool
identities and historical-family creation policy); none relaxed an owner rule.

`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passes **43 checks** in 31.912s. Ruff, format, diff and four affected structural
scopes pass. Inventory discovery validates **17,634 tests / 1,564 modules / 1,606
lines** under the approved inventory-only 1,700-line cap; discovery is not a suite
run. The stage named by `/private/tmp/current-branespace-oracle-stage` retains
exact selections, failures, adversarial checks, scope and cleanup evidence.
The two owned containers and their generated credentials were removed.

No kernel, application or other-engine implementation changed. Intake/worker
admission, remaining contracts, full schema/startup, maintenance, recovery,
TLS and deployment qualification remain unfinished. E01 stays partial; Oracle is
not selectable. No release qualification or whole-product suite ran.

## Oracle direct turns and sealed attachments — 2026-10-11

Oracle implements **119 named store-interface methods**, plus the existing
activation-schema callable. This slice adds all eleven `DirectConversationTurnStore`
methods and native attachment persistence. The existing claim/application writer
and runtime services exercise queued acceptance, competing claims, cancellation,
uncertain outcomes, linked Job/Run/Move and output-graph persistence, and reopened
reads. Sealed attachment selectors and their canonical relations survive reopen;
missing, changed or reordered selectors refuse reads. First-appearance queries
respect earlier turns within the same conversation. These fixtures use synthetic
object references and runtime outcomes; they do not execute a model or establish
Oracle personal-worker, managed HTTP/OIDC or intake admission.

The schema now enforces one active turn per conversation/history, immutable
history attribution backed by canonical acceptance, state-dependent required
fields and attachment bounds. Sessions require all 27 implemented tables in the
selected namespace. An insertion failure rolls back the acceptance, graph and
attachment projections together. Ordinary mutation methods require the owned
writer and reject stale revisions or state. Current-history admission remains
distinct from retained historical evidence.

Adversarial review reproduced two defects in the new candidate: a mutable model
selection could differ from acceptance while event IDs still matched; and a NULL
malformed acceptance candidate matched the absent insertion-exclusion argument
and disappeared from the active inventory. The adapter now reuses the existing
kernel's bounded complete lifecycle validator for canonical reads and guarded
transitions, including selections, custody and output identities. Exclusion
requires an explicit turn ID. Wrong connection/history custody, missing
projections, later conflicting facts and malformed acceptance candidates fail
closed. Initial failures and two corrected test-fixture prerequisites are retained.

`PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-turns-verification.py`
passed **30 tests, zero failures/errors/skips**, in 61.120 seconds including
discovery: 11 Oracle turn cases, three Oracle attachment cases, two affected
Oracle metadata/profile cases, and seven relevant shared cases on each of SQLite
and PostgreSQL. Oracle Free 23.26.3.0.0 uses `oracledb==26.0.1` Thin mode;
PostgreSQL 17.11 uses `psycopg==3.3.6`; SQLite is 3.50.4.
`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passed **43 checks** in 31.769 seconds. Ruff, formatting, diff and five affected
structure checks pass. Inventory discovery validates **17,619 tests / 1,564
modules / 1,606 lines**, within the approved 1,700-line inventory-only cap;
discovery did not run the whole suite.

Exact selections, original failures, final verification, scope and cleanup records
remain in the stage named by `/private/tmp/current-branespace-oracle-stage`.
The owned Oracle/PostgreSQL containers and generated credentials were removed.
No application, kernel or other engine implementation changed. Sequential/full
profiles and their revision guard, private worker selection, intake owners,
startup/maintenance/recovery and complete Oracle deployment remain unfinished.
E01 stays partial; Oracle is not selectable. No release qualification or
whole-product suite ran.

## Oracle saved model and embedding profiles — 2026-10-11

Oracle implements **108 named store-interface methods**, plus the existing
activation-schema callable. This slice adds all ten
`AgentRunCompositionPresetStore` methods and all eight
`ModelEmbeddingTargetPresetStore` methods. Existing application commands and
kernel owners create, reopen, rename, select and delete these profiles, retaining
revision conflicts, pinned defaults, no-op semantics, tombstones and uncertain
commit outcomes. Four native projection tables belong to the selected namespace;
ordinary session admission requires all 26 implemented substrate tables to be
owned there. This is a partial test composition, not an admitted Core provider.

The adversarial pass reproduced and corrected three native-read defects:
standalone model-only default reads could mix the old default with a concurrently
deleted target; both new stores accepted a foreign physical connection while
joining another manager's read snapshot; and a short malformed canonical ID
sorting before the cursor could disappear from inventory. Reads now use a
coherent owned snapshot. Native inventory keys retain invalid typed/format
values as observable malformed candidates before pagination. The original
failures are preserved in `profiles-read-before.json` and
`profiles-inventory-before.json` in the private stage. Other checks cover competing
writers, Unicode byte boundaries, missing projections/defaults, false event
sources, rollback, exact parameter contracts and pagination across tombstones.

`PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-profiles-verification.py`
passed **33 tests, zero failures/errors/skips**, in 46.373 seconds including
discovery: 17 Oracle cases and eight relevant shared lifecycle/application cases
on each of SQLite and PostgreSQL. Oracle Free 23.26.3.0.0 uses `oracledb==26.0.1`
Thin mode; PostgreSQL 17.11 uses `psycopg==3.3.6`; SQLite is 3.50.4.
`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passed **43 checks** in 32.385 seconds. Ruff, formatting, diff and four affected
structure checks pass. Inventory discovery validates **17,605 tests / 1,564
modules / 1,606 lines**, within the approved 1,700-line inventory-only cap;
discovery did not run the whole suite.

Safe evidence is retained under the stage identified by
`/private/tmp/current-branespace-oracle-stage`, including exact selections,
failures, verification, source-scope and cleanup records. The disposable Oracle
and PostgreSQL containers and generated credentials were removed. No application,
kernel or other engine implementation changed. Sequential/full Agent profiles
remain coupled to their existing live-turn revision-use guard and follow the
unfinished turn store; no placeholder guard grants authority. Oracle startup,
managed HTTP/OIDC, maintenance/recovery and scale remain unverified. E01 stays
partial and Oracle is not selectable. No release qualification or whole-product
suite ran.

## Oracle private conversation metadata — 2026-10-11

Oracle now implements **90 named store-interface methods**, plus the existing
activation-schema callable. This slice adds all nine `ConversationMetadataStore`
methods. Existing application services create, reopen, rename, archive and restore
private conversations with canonical ownership, revisions and scoped receipts.
Three concurrent duplicate commands publish one conversation. Native reads apply
ownership, archive state and retained deletion exclusions before pagination, keep
exact activity ordering and preserve one snapshot across a concurrent archive.
Message-to-event candidates retain the port's requirement that callers validate
canonical relation/parent facts before disclosure.

The two added tables contain session metadata and its turn-activity input
projection. Activity fixtures are synthetic projection inputs, not evidence of
turn execution. Turn stores, complete schema constraints and Oracle startup/full
server admission remain unfinished. Ordinary sessions now require both tables to
belong to the selected namespace; a missing table refuses session admission.

The long-input probes reproduced `ORA-01460` for a 42 KB Unicode Job type and an
exclusion list of 1,101 UUIDs. Explicit CLOB sizing still failed on this native
profile. Temporary CLOB locators fixed both queries without truncating data or
adding an interface limit. Their lifecycle follows the pinned driver's
[temporary-LOB documentation](https://python-oracledb.readthedocs.io/en/v26.0.1/user_guide/lob_data.html#temporary-lobs).
The native bind matrix and original failures are retained. Review also changed
the watermark query to use equality predicates on the indexed Job ID/type key,
with strict JSON string matching and full type comparison; a forced key collision
cannot contribute another Job type's event. Scale and latency remain unqualified.

`PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-conversation-verification.py`
passed **48 tests, zero failures/errors/skips**, in 80.336 seconds: 20 Oracle
metadata cases, six affected native cursor/namespace/settings regressions, and
11 shared application/HTTP cases on each of SQLite and PostgreSQL. Oracle uses
the real application-service boundary with synthetic principals; this is not
Oracle managed HTTP, OIDC or complete deployment evidence. The final indexed
watermark refinement passed its exact native regression in 2.627 seconds.
`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passed **43 checks** in 30.662 seconds. Ruff, formatting, diff and affected
structure checks pass. Discovery validates **17,588 tests / 1,564 modules / 1,606
inventory lines**, within the approved 1,700-line inventory-only cap.

Native profiles: Oracle Free 23.26.3.0.0 / `oracledb==26.0.1` Thin mode,
PostgreSQL 17.11 / `psycopg==3.3.6`, SQLite 3.50.4. Safe evidence remains under
the private stage identified by `/private/tmp/current-branespace-oracle-stage`;
the owned containers, generated credentials and raw startup log were removed.
E01 remains partial, and Oracle remains unavailable in onboarding. No kernel,
application or other database implementation changed. No release qualification
or whole-product suite ran.

## Oracle typed policies and captured budgets — 2026-10-11

Oracle now implements **81 named store-interface methods**, plus the existing
activation-schema callable. The eight additions persist Agent Run policy,
computer delegation policy and response-construction selection through their
existing ports. Authenticated HTTP handlers and `RuntimeService` exercise these
native stores. This slice adds no tables, migrations or application/kernel rules;
its partial test composition is not a shipping Oracle Core provider.

Policy reads require an owned coherent snapshot or writer. Exact typed setting
coordinates, canonical source/actor and projection agreement determine the
revision; missing or inconsistent facts fail closed. Writes retain compare-and-set
revisions, no-op semantics, rollback and uncertain commit outcomes. Captured Run
budgets come from the original canonical Job/Run creation facts, never a later
operator policy. Response-selection tests retain absent/null/empty/ordered values.

Adversarial review reproduced a consistency defect in the existing SQLite and
PostgreSQL captured-budget readers: Python mapping equality accepted a projection
containing JSON `true` where the canonical budget contained integer `1`. Both
native counterexamples failed before the fix and pass afterward. The readers now
compare encoded JSON, as the Oracle implementation does. No expansion of the
canonical budget was demonstrated. Additional Oracle checks cover a concurrent
replacement between projection/fact reads, ambient transaction refusal, wrong
actor and neighboring non-string or differently cased coordinates.

`PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-policy-verification.py`
ran **134 tests** in 186.406 seconds with no skips. Three PostgreSQL test cases
failed because their fault wrappers did not forward the current `defer_unstarted`
transaction argument; a direct diagnostic proved the transaction body never
started. After correcting those wrappers,
`PYTHONPATH=. .venv/bin/python -B <private-stage>/policy-fault-regressions.py`
passed all **nine affected cases across Oracle, PostgreSQL and SQLite** in
12.446 seconds. All 134 selected tests therefore have passing evidence after the
targeted repair; this was not a single green frozen-source run. The initial
failures and exact runners remain in the private stage identified by
`/private/tmp/current-branespace-oracle-stage`.

Native profiles were Oracle Free 23.26.3.0.0 / `oracledb==26.0.1` Thin mode and
PostgreSQL 17.11 / `psycopg==3.3.6`, alongside bundled SQLite.
`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passed **43 checks** in 30.472 seconds. Ruff, formatting, diff and affected
structure checks pass. Discovery validates **17,568 tests / 1,564 modules / 1,606
inventory lines** under the approved 1,700-line inventory-only cap; it is not a
whole-suite execution. E01 remains partial. Oracle startup/full-server admission,
remaining stores, migrations, TLS, maintenance and native backup/restore remain
unfinished; Oracle is not selectable. The owned databases and generated
credentials were removed after verification. No release qualification ran.

## Oracle plugin lifecycle and settings — 2026-10-11

Oracle now implements **73 named store-interface methods**, adding five lifecycle,
four typed plugin-settings/history and three generic Settings methods. Its
activation-schema callable also implements the existing transaction-scoped
resolver boundary. The real `PluginLifecycleService`, `PluginSettingsService`
and `SettingsService` exercise these stores. Release replacement preserves install
time, advances the revision timestamp and requires explicit reenablement; settings
replacement retains compare-and-set revisions and canonical lineage. No kernel,
application, feature plugin or other database implementation changed.

Oracle preserves full identifiers and coordinates in CLOBs. Digest indexes verify
the original values; they do not establish identity by themselves. Because an
unbounded CLOB cannot be a native ordered key, bounded inventory reads scan only
keys, retain the requested smallest candidates and fetch only those payloads in
one coherent snapshot. This preserves exact order for identifiers and coordinates
over 40 KB without truncating them or adding a new interface limit. The key scan
is still linear in the matching inventory; production-scale performance is not
qualified. Canonical plugin-settings history streams the requested event type and
compares complete identifiers, without a limited-width JSON extraction.

The native tests cover closed-schema documents, scalar/empty/null/large Unicode
JSON values, schema drift, forged history branches, wrong event source, secret
refusal, typed-document exclusion before pagination, exact coordinates, concurrent
writes, rollback, retained lost-commit uncertainty and coherent key/payload reads.
The schema resolver rejects an ambient or foreign database transaction, accepts
only its manager's live writer or read snapshot, and retains that snapshot across
a concurrent release-state change. It does not perform activation or discovery.

The first smoke found an adapter key encoder incorrectly sending a Python tuple
to the JSON-value converter; converting that internal coordinate to a list fixed
the exact scenario. A later test used an unsupported open schema and was corrected
to the existing closed-schema contract. Adversarial review reproduced a separate
native defect: a forged inventory key could alias a valid plugin projection and
return it twice. Inventory keys are now verified before selection; both complete
and bounded reads reject that counterexample. The original failures are retained.

`BRANESPACE_TEST_ORACLE_FIXTURE=<private-stage> PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-configuration-verification.py`
passed **42 tests, zero failures/errors/skips**, in 48.030 seconds: 30 new Oracle
configuration tests, two relevant Oracle snapshot regressions and ten shared
SQLite configuration tests. The earlier 105-test native pass is recorded below;
it was not repeated after these additive stores. Native profile: Oracle Free
23.26.3.0.0 ARM64 / `oracledb==26.0.1` Thin mode.
`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passed **43 checks** in 29.583 seconds. Ruff and scoped structure checks pass.
Discovery validates **17,525 tests / 1,564 modules / 1,606 inventory lines** under
the approved 1,700-line inventory-only cap; it does not execute the product suite.

Evidence remains under `/private/tmp/current-branespace-oracle-stage`, including
`configuration-first-smoke.json`, `configuration-first-full.json`,
`configuration-inventory-alias-failure.json`, `configuration-native-verification.json`
and the exact runner. E01 stays partial: the remaining stores, complete migrations,
startup/session composition, TLS, maintenance and native backup/restore are open.
Oracle remains unavailable in onboarding. The owned disposable container,
generated credentials and raw startup log were removed. Baseline comparison
found no unrelated source changes. No release qualification or public deployment
ran; PostgreSQL and the whole product suite were not rerun in this Oracle slice.

## Oracle Job/Run/Move persistence — 2026-10-11

Oracle now implements **61 existing store-interface methods**, adding all seventeen
`RuntimeStore` methods without changing kernel state machines or application
composition. `RuntimeService` writes Jobs, Runs, Moves and canonical events in one
caller-owned transaction. Seven shared adapter scenarios cover completed
lifecycles, rollback, invalid transitions, missing parents, independent writers,
sequence allocation and foreign scopes. Nine Oracle checks add exact port
signatures, coherent bounded reads, typed invocation correlation, large Unicode
payloads, corrupt projections, forced type-index collisions and uncertain commit
readback without replay. This is persistence conformance, not agent execution or
Core startup admission.

The large-payload probe exposed `ORA-01461` in Move creation's `INSERT ... SELECT`.
The adapter now allocates the per-Run sequence and performs `INSERT ... VALUES`
within the same database-serialized transaction, preserving CLOB payloads without
loosening the interface. Its exact regression passes. A separate first-run
snapshot assertion compared the shared fixture's pre-transition Move with its
persisted running state; correcting that test expectation required no production
change. Both initial outcomes are retained in the private evidence directory.

`BRANESPACE_TEST_ORACLE_FIXTURE=<private-stage> PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-runtime-verification.py`
ran the five prior Oracle modules plus
`tests.integration.substrate.runtime.test_runtime_adapters.OracleRuntimeAdapterTests`:
**105 tests, zero failures/errors/skips**, in 102.038 seconds on Oracle Free
23.26.3.0.0 ARM64 / `oracledb==26.0.1` Thin mode.
`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries tests.integration.substrate.runtime.test_runtime_adapters.SQLiteRuntimeAdapterTests`
passed **50 checks** in 35.575 seconds. Ruff, scoped structure checks and discovery
pass; the inventory contains **17,495 tests / 1,563 modules / 1,605 lines**, under
the owner's 1,700-line inventory-only cap. The full product suite was not run.

The adversarial review checked transaction participation, event/projection
atomicity, concurrent allocation, typed correlation before pagination, snapshot
consistency, corrupt-page refusal and retained commit uncertainty. Source changes
are confined to Oracle persistence, its fixtures/tests and inventory. Evidence
under `/private/tmp/current-branespace-oracle-stage` includes
`runtime-large-payload-failure.json`, `runtime-focused-first.json`,
`runtime-native-verification.json` and the exact runner. The disposable container
is retained for the following adapter slice. E01 and the full goal remain open;
remaining stores, migrations, startup/session admission, TLS, maintenance and
native backup/restore are unfinished.

## Oracle connection lifecycle and JSON conversion — 2026-10-11

Oracle implements **44 existing store-interface methods** after adding all eight
`ConnectionStore` methods and `ConnectionCurrentReader`'s canonical revision
read. The real `ConnectionLifecycleService` creates, updates, disables, deletes
and selects defaults atomically with canonical events. No other engine, kernel,
application or surface implementation changed. Oracle remains an incomplete,
unadmitted adapter, unavailable in onboarding.

Connection records store non-secret settings and secret references only. Original
type/name text uses CLOBs; default lookup uses a digest index and verifies the
original type before returning or replacing it. A forced collision is rejected.
The complete inventory port sorts full text exactly, without prefix truncation
or linguistic collation. Native tests cover long identifiers, large Unicode
values, null/empty JSON distinctions, snapshot coherence across concurrent
disablement, concurrent default commands, canonical revision fences, malformed
projection refusal, all five command rollback paths and uncertain commit readback
without automatic replay. The partial fixture now installs fifteen owned tables.

The first real create failed after its initial absent-record lookup. Safe native
diagnostics showed JSON fields arriving as dictionaries, with cached metadata
`DB_TYPE_LONG`, `is_json=True`. The old handler recognized only `DB_TYPE_CLOB`.
The pinned driver's [fetch-conversion implementation](https://github.com/oracle/python-oracledb/blob/v26.0.1/src/oracledb/impl/base/var.pyx#L176-L183)
changes CLOB fetch metadata to LONG. The Oracle handler now preserves original
JSON text for both representations. Duplicate keys still reach Core validation;
no driver-global switch, dialect translation or mutation retry was introduced.

Two regressions exercise absent-read/insert/read on the event table and the real
connection lifecycle. A test-process intervention restoring the exact previous
handler produces **one error and one failure**; both pass with the fix. This
establishes the cached-conversion defect rather than inferring it from a green
rerun. It explains a concrete route to the earlier event JSON error; that original
failure did not retain its returned value type, so exact historical attribution
cannot be proved. The original evidence remains intact. The demonstrated
conversion defect is fixed and the subsequent combined identity/history run passes.

The focused command
`BRANESPACE_TEST_ORACLE_FIXTURE=<private-stage> .venv/bin/python -B -m unittest -v tests.integration.connections.test_connections_oracle tests.integration.substrate.events.test_oracle_substrate.OracleSubstrateTests.test_empty_cached_lookup_preserves_raw_json_after_insert`
passed **20 tests** in 6.335 seconds. The consolidated diagnostic runner
`BRANESPACE_TEST_ORACLE_FIXTURE=<private-stage> PYTHONPATH=. .venv/bin/python -B <private-stage>/oracle-connections-verification.py`
loaded the four identity-slice modules below plus the new connection module and
passed **89 tests, zero failures/errors/skips**, in 72.594 seconds. The unchanged
native profile is Oracle Free 23.26.3.0.0 ARM64 / `oracledb==26.0.1` Thin mode.

`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passed **43 checks** in 29.918 seconds. Ruff check/format, nine port-signature
comparisons, scoped structure checks and inventory discovery passed. The current
inventory has **17,479 tests / 1,563 modules / 1,605 lines**, below the approved
1,700-line inventory-only cap. The complete product suite was not executed.

Evidence is retained under `/private/tmp/current-branespace-oracle-stage`, including
`connections-first-read.json`, `connections-json-counterfactual.json`,
`connections-native-verification.json` and the exact runner. The owned container,
generated credentials and raw startup log were removed; no unrelated source
changes were found in the baseline comparison. Remaining stores,
complete migrations/schema admission, startup/session composition, TLS,
maintenance and native backup/restore are still open. E01 stays partial; no
release qualification or public deployment occurred.

## Oracle identity, ownership and history slice — 2026-10-11

This slice implemented **35 existing store-interface methods**: the prior 24
event/brane/relation/command-receipt methods plus two local identity, three managed
identity, three resource ownership and three history-reader methods. Exact
parameter names, kinds and defaults match those four existing ports. Native SQL,
types and transaction implementation remain inside the Oracle adapter. No kernel,
application, surface or other engine implementation changed in this slice.
Oracle still has no complete session/startup factory and is not selectable.

The real `LocalIdentityBootstrap`, `ManagedIdentityRegistry`,
`BraneRegistryService` and resource-ownership service exercise this persistence.
Offline initialization retains its principal across fresh connections; personal
and managed identities remain separate. External bindings compare the exact
context/issuer/subject tuple, including case, decomposed Unicode and meaningful
subject spaces. The Oracle-private digest index verifies the original tuple on
read and rejects a deliberately forced collision. Maximum-length Unicode issuer
and subject values pass the native path. No email matching, implicit account
linking, first-login provisioning or ID credential-table access was introduced.

Private reads constrain the resource by principal and private space, then verify
canonical graph provenance. Missing or forged projections fail closed. Membership
revocation/activation uses exact revisions; a concurrent revocation between a
read's projection and canonical-event queries does not mix snapshots, and the next
read sees the revocation. Graph/projection rollback, competing offline bootstrap,
foreign transaction scopes and immutable native identity/history receipts pass.

Operator participants publish exact initial identity, anchor and history receipts
inside their caller's transaction. Repeated exact publication adds no events;
different intent or stale history is refused. Historical intervals cannot cross a
generation, and an old active membership cannot regain current authority through
a no-op activation. Retained deletion exclusions block restored private resources
even while an older ownership projection remains. These tests supply synthetic,
already-verified retention input: they do **not** exercise native backup creation,
physical restore, retained-tail capture or full deployment admission.

The adversarial pass found that a constant native savepoint name let a nested
relation write replace an outer operation's rollback position. Savepoints now
have unique names within the transaction. A native injected post-write failure
proves that the outer rollback removes the event, brane and nested relation and
permits a subsequent successful publication. Adapter-owned coherent reads join
only their live writer/read snapshot; independent callers acquire a fresh snapshot.

The first history run passed 12 of 13 tests but failed once in fresh-store setup:
a newly written event raised `EventValidationError` during JSON readback, before
the test's synthetic lost-commit fault ran. Its cause was then unresolved; the
[subsequent connection slice](#oracle-connection-lifecycle-and-json-conversion--2026-10-11)
records the demonstrated cached-conversion defect and its correction.
Twenty fresh-schema probes and three instrumented history repetitions (39 tests)
did not reproduce it. A regression now alternates small/large Unicode payloads
through cached single-row and inventory queries, preserving exact values after
reopen. No speculative JSON conversion change or automatic mutation retry was
added. Passing later runs does not close this reliability finding; it must be
resolved before Oracle admission.

The final native runner, `/private/tmp/oracle-identity-verification.py`, ran with
`BRANESPACE_TEST_ORACLE_FIXTURE=<private-stage> PYTHONPATH=. .venv/bin/python -B`
and loaded exactly these four modules through `unittest`:

- `tests.integration.substrate.events.test_oracle_substrate`
- `tests.integration.substrate.idempotency.test_command_idempotency_oracle`
- `tests.integration.governance.identity.test_oracle_identity`
- `tests.integration.governance.identity.test_oracle_history`

It passed **69 tests, zero failures/errors/skips**, in 48.232 seconds on Oracle
Free 23.26.3.0.0 ARM64 with `oracledb==26.0.1`. Its error recorder only captures
types/parse positions, never event content. The fixture now installs thirteen
owned tables, retaining separate runtime and schema-owner credentials and its
bounded post-DDL read-only readiness check. This is still a partial schema.

`.venv/bin/python -B -m unittest -q tests.architecture.repository.test_import_and_core_boundaries`
passed **43 checks** in 28.946 seconds. Ruff check/format, all eleven new method
signature comparisons and structural checks over the Oracle adapter, new identity
tests, substrate event tests, substrate test support and repository tools passed.
Discovery validates **17,459 tests / 1,562 modules / 1,604 inventory lines** under
the owner's 1,700-line inventory-only exception; it does not execute that suite.
Non-secret diagnostics, exact runner source and cleanup evidence are retained in
the directory named by `/private/tmp/current-branespace-oracle-stage`.
The owned container, generated database credentials and raw startup log were
removed; a separate successful container listing confirmed its absence.

E01 remains partial. The later slice above supersedes this readback investigation;
remaining stores, complete schema and
checksummed migrations, startup/session admission, native TLS, maintenance,
backup/restore and deployment workflows remain open. No whole-product suite,
production qualification or distribution of the Oracle image was performed.

## Oracle native substrate slice — 2026-10-11

The initial Oracle slices implemented the existing event, brane, relation and command receipt
store ports (24 methods), with database-serialized transactions and coherent read snapshots.
The real `BraneRegistryService` creates canonical events and normalized graph
projections through those interfaces. All implementation, SQL and native types
remain under `branespace/data_layer/oracle`; no application, surface or kernel
engine branch was added. This is an incomplete adapter, with no admitted factory
or onboarding selection. E01 moves to partial; SQL Server and MySQL remain open.

The disposable native proof used Oracle Free **23.26.3.0.0**, its cached ARM64
image, Python 3.14 and `oracledb==26.0.1` Thin mode. Ordinary test connections used
separate runtime credentials without DDL authority. The initial 3 GiB fixture
hit OOM with the image's memory defaults. A 1 GiB SGA / 256 MiB PGA target worked;
reducing its process limit to 100 failed, so its original 200 was retained.
Docker's global settings were unchanged. Immediate post-DDL read-only inspection
also produced ORA-01466. The original 1.1-second fixture delay proved insufficient
when the real application command immediately read its receipt. The fixture now
checks all six owned tables in one fresh read-only snapshot, with a five-second
deadline and retries limited to that setup probe's ORA-01466. An independent
probe distinguished initial DDL readiness from first-insert segment creation;
both deferred and immediate segment tables became readable after 1.377 seconds
and remained readable immediately after their first commit. Production
migration/readiness handling remains unfinished; application commands gain no retries.

Real execution exposed the driver's automatic decoding of JSON-constrained CLOBs.
The adapter now fetches their original text, preserving duplicate keys for Core's
canonical validator. Empty strings inside JSON and large Unicode payloads round
trip. Oracle's ordinary empty `VARCHAR2` value becomes null; later stores whose
contracts distinguish those values still need explicit Oracle encoding.
Adversarial review also identified synonym fallback after `CURRENT_SCHEMA`
selection. Connection admission now requires owned substrate tables; a namespace
containing only synonyms is refused before any store query.

`BRANESPACE_TEST_ORACLE_FIXTURE=<private-stage> .venv/bin/python -B -m unittest -v tests.integration.substrate.events.test_oracle_substrate`
passed **21 tests, zero failures/skips**, in 4.536 s. Coverage includes fresh
connections, atomic graph rollback, operation savepoints, append-only native
enforcement, runtime DDL refusal, exact JSON correlations before pagination,
writer contention, committed ordering, multi-query snapshots, foreign/stale/thread
scopes, diagnostic page slots and lost commit/rollback acknowledgements without
replay.

The command receipt slice preserves all four existing registry methods, exact
scope identity, expiration and terminal compare-and-set behavior. Logical fields
remain separate relational columns. A SHA-256 index of the explicitly framed
scope/key avoids imposing Oracle's index length limit on unbounded interface
fields. Every lookup verifies the complete original scope and key; finalization
compares the entire expected record while retaining its native row lock. Missing
optional values remain null and cannot collide with any supplied string. A
deliberately forced digest collision is rejected before returning another scope's
receipt. No engine-independent contract or other engine implementation changed.

`BRANESPACE_TEST_ORACLE_FIXTURE=<private-stage> .venv/bin/python -B -m unittest -v tests.integration.substrate.idempotency.test_command_idempotency_oracle tests.integration.substrate.events.test_oracle_substrate`
passed **39 tests, zero failures/skips**, in 5.144 seconds. The 18 receipt tests
cover concurrent reservation/finalization, stale replacement, Unicode and long
CLOB metadata, validation without mutation, atomic receipt/event/brane rollback,
and the existing application command wrapper's confirmed/unknown outcomes over
fresh native sessions. Test-only session composition does not admit an Oracle
startup factory. The adversarial pass covered index collisions, absent-value
identity, full-record comparison, database locks, uncertainty and post-DDL reads.
The command-domain and import/Core boundary run passed **64 checks** in 28.991
seconds; lint, formatting, scoped structural checks and exact receipt signatures
also passed. The owned Oracle container, fixture credentials and raw startup
logs were removed after retaining non-secret evidence. No full product suite or
release qualification was run for this slice.

The existing import/Core boundary checks passed. A combined 78-check
boundary/metadata run retained four pre-existing metadata failures: three stale
qualified dependency expectations and one ADR-133 text expectation. They remain
open; release dependency coordinates were not repinned during R&D.

The optional driver wheel's metadata declares `UPL-1.0 OR Apache-2.0`; its own
license, notice and Cython third-party notice were inspected. Its required
dependencies are cryptography and typing_extensions. The exact wheel hash and
native findings are in the directory named by
`/private/tmp/current-branespace-oracle-stage`. This does not establish a complete
redistribution inventory or qualify the Oracle database image for distribution.
The owner approved a **1,700-line inventory-only** exception; at this substrate
slice the registered inventory contained 17,429 tests / 1,560 modules / 1,602
lines. The identity slice above records the current inventory. Discovery validates
the inventory without executing its full test suite.

Remaining Oracle work includes the other store contracts, full session and
startup composition, recoverable checksummed DDL, complete namespace/history
admission, verified TLS deployment, maintenance and backup/restore. Only the
native substrate slice above was tested; no Oracle Core or ID deployment is
claimed. ID retains its independent authentication adapter boundary.

## Real braneID and browser private-file rehearsal — 2026-10-11

Three fresh local Core/Shell instances joined one actual managed PostgreSQL
service through the pinned Better Auth ID application, using three isolated
browser profiles and synthetic accounts. ID and Core used separate PostgreSQL
schemas, roles and migration ownership in the same disposable database. Origin
Cores used bundled SQLite. Each user explicitly uploaded one distinct 28-byte
file; downloaded bytes matched the original files.

The real interfaces exposed two defects that focused fixtures had missed:

- ID's UI assigned the OAuth redirect URL after Better Auth's own redirect
  plugin had already navigated. A single consent click caused an aborted callback
  followed by a rejected duplicate. The UI now lets the pinned SDK own that
  navigation; ordinary non-OAuth sign-in retains its account-page destination.
  Each fresh join produced exactly one successful native callback. ID sign-out
  and ordinary account sign-in also passed in the browser.
- The protected local file read required `Origin` but used a same-origin browser
  GET. Upload succeeded while download returned 401. The local read now uses the
  existing JSON POST convention, preserving exact Origin and Shell authority
  checks. Its binary response retains size bounds and closed error codes.
  Managed human expiry on upload, inspection or download no longer invalidates
  independent Personal Shell authority. An untyped 401 still retires that authority.
  The native client-to-service download remains GET.

After correction, all three users were denied another user's file when only the
non-authoritative saved artifact/version references were substituted. Their own
files downloaded before and after the denial. All three files remained available
after managed-service restart. Explicit sign-out and fresh sign-in retained the
first user's file reference. The second local Core restarted normally, its Shell
reconnected without manual pairing, and fresh human sign-in reopened the same
file. The third user's real five-minute token expired: download returned the
closed authentication-required response, then fresh sign-in restored access.
Independent administrator CLI membership revocation subsequently refused that
still-valid user's download. ID account access remained independent.

Browser HTTP evidence retains exactly **one upload per user**, 12 successful
file reads, three foreign-file refusals and two authentication refusals. No
inspection, restart or login repeated an upload. The fresh positive and negative
sequence is recorded under the directory named by
`/private/tmp/current-branespace-managed-material-browser-stage`. Earlier failure
stages are linked there. Updating a source file inside the initialized earlier
fixture correctly triggered artifact admission refusal on restart; that attempt
was cleaned up and the final rehearsal began with the corrected source from init.

Focused verification after the local HTTP correction:

- `.venv/bin/python -B -m unittest -v tests.integration.governance.managed_service.test_local_conversations`:
  **20 passed** in 0.241 s, including missing/foreign Origin and revoked-result denial.
- `npm run typecheck` in `shell/web`: passed.
- `npx --offline vitest run src/bridge/onboarding/managedConversationClient.test.ts src/bridge/authority/trustedShellSession.test.ts`:
  **106 passed**, including bounded POST binary reads and all three material
  operations preserving Personal authority on human-session expiry.
- In `branespace_web`, `npm run build --workspace @branespace/id` passed;
  `node --experimental-strip-types --test --test-timeout=30000 apps/id/tests/consent.test.ts apps/id/tests/protocol.test.ts`
  passed **7 tests**, with zero failures/skips. ID dependencies were unchanged.

The 43 import/Core boundary and 31 Accepted identity/storage ADR checks also
passed (**74 tests**, 29.394 s). All six affected source directories pass the
structural check; Ruff and scoped whitespace pass. Adversarial review covered
SDK redirect ownership, exact local Origin/bearer checks, closed error-code
classification, bounded binary reads, current private authority and retained
references across restart. No further material finding remained in this slice.
The 13 changed Core files are in scope; the other 6,252 baseline Core files retain
their hashes. Concurrent sibling-web changes outside ID were left untouched.

The owned container, ID/service/origin processes, browser profiles, transient
credentials and private TLS keys were removed. This is bounded R&D evidence;
16 MiB transport limits retain their earlier focused native checks. It does not
exercise managed Agent attachments, tools, Memory, search, streams or the full
enterprise recovery workflow. M08 remains partial and the wider goal remains open.

## Managed private file transfers in the native client and Shell — 2026-10-11

Signed-in managed workspaces now expose **File transfers** through their normal
Shell composition. An explicit upload uses one retained operation UUID; inspection
never retransmits bytes. Downloads require a fresh human lease and the service's
current private ownership/history proof. Sign-out and workspace replacement
discard late responses. Personal startup still requires no ID dependency or login.

The native client verifies deployment identity and `managed-artifacts.v1` before
releasing a bearer or file. Its bounded HTTPS worker has a separate material
budget for a 16 MiB body plus the existing binary metadata envelope. Transport
cancellation preserves uncertain mutations; no redirects, token persistence or
automatic retry were introduced. Local Shell authority and exact Origin checks
precede body consumption, and the human lease is checked again around the remote
exchange. Browser binary reads now stop and cancel at the response byte bound.

Adversarial review found two concrete gaps. A browser tracking only an import
receipt could lose access to a confirmed file reference after receipt expiry.
The journal now retains acknowledged artifact/version UUIDs separately from
ephemeral confirmation; every later download still makes a fresh authorized
request. It persists no bytes, names, digests or credentials. The new binary-error
bound also accidentally narrowed existing execution JSON replies to 128 KiB.
A failing real-HTTPS 200,000-byte regression demonstrated that defect; execution
retains its existing independent 256 KiB budget after correction.

The initial consolidated SQLite/disposable TLS PostgreSQL run passed **159 cases
in 88.990 s**, selecting with `.venv/bin/python -B -m unittest -v`:

- `tests.integration.substrate.artifacts.test_http_artifact_import` (33), including
  the native client sending/reading 16 MiB through real HTTPS on both engines,
  exact duplicate/inspection behavior, membership revocation and sign-out.
- `tests.integration.governance.managed_access.test_managed_client` (27), covering
  contract preflight, no early credential transmission and malformed uploads.
- `tests.integration.governance.managed_service.test_local_conversations` (20),
  including local upload, inspection, bytes, revocation during body reception,
  lost responses and authority revocation after a remote result.
- Import/Core architecture (43), Accepted identity/storage ADRs (31), and managed
  service configuration (5).

`npm run typecheck` passed. The 11-file Shell selection passed **201 tests**;
after the receipt-expiry correction, its two affected modules passed **75 tests**,
including the new recovery case. The exact selections and native transport
regression rerun are retained in the stage logs. This evidence uses synthetic
issuer/accounts, a native HTTPS service, protected local ASGI interfaces, and
Solid component interactions. The corrected client/queue regression selection
passed **37 tests in 33.776 s**, giving **169 distinct backend checks** with passing
outcomes. The Shell selections cover **202 distinct checks** after the new
receipt-expiry case. This is accumulated focused evidence, not a whole-product
run on one frozen revision. It does not assert a combined real-ID/browser
transfer rehearsal. Managed Agent attachments, search/streams and other workflow
exits remain open, so M08 and the full goal remain incomplete.

Evidence, failures, scoped source hashes and disposable cleanup are under the
directory named by `/private/tmp/current-branespace-managed-material-client-stage`.
The application inventory now enumerates 576 entries, including 315 local HTTP
and 30 managed HTTP pairs. Discovery registers 17,390 tests in 1,558 modules;
the approved single inventory remains 1,600 lines. All 12 affected source
directories pass the structural check; Ruff, formatting, scoped whitespace and
the source-link inventory pass. The disposable database stopped and its password
file/private TLS keys were removed. No release qualification or production
deployment ran.

## Managed private artifact import and download — 2026-10-11

The normal managed service now composes `managed-artifacts.v1` over its selected
storage provider and protected object volume. A signed-in member can explicitly
import at most 16 MiB and retrieve an exact owned artifact/version. Join never
uploads Personal data. The bounded ADR-174/ADR-132 clarification records this
material boundary; it grants no model, tool, computer or sharing authority.

Authentication precedes upload-body acceptance and is checked again with current
membership, deployment history and private ownership in the selected transaction.
The existing artifact branes/relations, ownership and a principal-scoped receipt
commit together. A lost acknowledgement is inspectable by the original operation
UUID without resubmitting bytes. Reads establish ownership before graph or object
access and validate canonical relations and bounded content. Conditional headers,
digests, captain membership and earlier responses cannot replace current authority.

The consolidated disposable run selected these modules with
`.venv/bin/python -B -m unittest -v`:

- `tests.integration.substrate.artifacts.test_http_artifact_import`: 33 cases,
  including 13 shared managed cases on each native engine. The two HTTPS cases
  use a private CA and the real managed TLS server. Concurrent imports, exact
  size limits, restart, foreign access, revocation during upload, replaced history,
  drain, damaged graph/object state and unknown commit outcomes are covered.
- `tests.architecture.repository.test_import_and_core_boundaries`: 43 passed.
- `tests.architecture.governance.test_accepted_identity_storage_adrs`: 31 passed.
- `tests.integration.governance.managed_service.test_configuration`: 5 passed.

The 112-case run took 77.770 s. One existing local diagnostic fixture still
fabricated an unadapted native SQLite exception. It now injects the storage port's
`ConversationStorageError` and asserts the closed `storage_unavailable` identity;
the exact failing case passed separately in 0.910 s. All 112 distinct selected
cases therefore have passing outcomes; the original failure is retained. No
production diagnostic was taught about a particular database engine.

Evidence, runner, discovery, source hashes and cleanup are under the directory
named by `/private/tmp/current-branespace-managed-artifacts-stage`. The disposable
PostgreSQL container stopped and its password file/private TLS keys were removed.
Discovery registers 17,383 tests in 1,558 modules; the single inventory remains
within its approved 1,600-line exception. Discovery does not execute that suite.

Adversarial review traced admission-before-body, revalidation at write, private
receipt scope, ownership-before-object access, canonical relation validation,
rollback/orphan behavior and unknown-outcome inspection. The fresh AST scan of
723 Python files across both plugin roots found no runtime imports of Core's
data layer or SQLite; 25 test/tool files retain their legitimate fixture imports.
All eight affected source directories pass the skill's structural check, and
Ruff, formatting, whitespace and the 573-entry source-link inventory pass.
All files outside this slice retain their starting hashes. This scoped result
does not erase the separately recorded pre-existing repository structure findings.

This is an HTTP API slice using synthetic issuer/accounts, not the full native
client/Web Shell upload journey or a real braneID rehearsal. Managed Agent profiles
remain model-only. Search, stream batches, managed artifact attachments and the
remaining workflow exits are open; M08 stays partial and the full goal stays active.

## Managed private disclosure and origin provider contract — 2026-10-11

Managed conversation history already materializes bounded message objects from
the service volume under canonical private ownership and current namespace and
membership admission. Three additional shared native cases verify revocation
committed after token verification, expired proof, and service-generation
replacement. They first read real content, then prove that stale authority cannot
inspect objects or receive a cached success through conditional HTTP headers.
A newly admitted service can read the same retained content. This establishes
only the existing history operation; general artifact, search and streaming
operations remain closed pending their scoped implementations.

The paired run exposed an obsolete SQLite fixture expecting a native `.path`
from selected initialization's provider-independent result. The fixture now
initializes normally and obtains its SQLite test path from the SQLite adapter.
Checking its consumers exposed direct managed-origin callers still supplying
`None`; the ordinary custodied application path already supplied its selected
provider. Managed origin execution now requires an explicit storage port and
rejects `None` before callbacks. Its helpers retain the same supplied port, and
the test origin captures the port from its mounted runtime composition.

The initial failure evidence and corrected native/real-TLS reruns are retained
under the directory named by
`/private/tmp/current-branespace-private-disclosure-stage`. No authority, unknown
outcome, canonical lifecycle or cleanup assertion was relaxed. This remains
focused R&D evidence, not the combined three-user rehearsal or release qualification.

Verification records **146 distinct passing tests**, with no remaining failures
or skips in this selection: 34 paired SQLite/PostgreSQL private-history cases,
34 affected SQLite admission/completion/evidence/deletion cases, 27 real HTTPS
execution cases covering SQLite and PostgreSQL origins/services, eight direct
Engine cases, and 43 architecture checks. The commands were `.venv/bin/python`
with the retained `run.py`, `run-repair.py` and `run-origin-repair.py` runners,
plus `.venv/bin/python -m unittest -v
tests.architecture.repository.test_import_and_core_boundaries` after the origin
signature change. `final-evidence.json` maps each passing ID to its log; initial
failed attempts remain alongside the targeted repairs.

Ruff lint/format and `git diff --check` pass. Test discovery validates 17,357 IDs
in 1,558 modules; that is inventory validation, not an exhaustive test run.
The inventory retains its approved 1,600-line limit. Both changed test directories
and the managed-origin directory retain 15 entries and source files remain under
1,000 lines. All owned containers stopped and their environment/key files were
removed. Source inspection again found no native Core storage imports in runtime
plugins and no imports or references between the two adapter implementations.

The adversarial pass traced authorization before object inspection, current
history/generation admission, stale conditional requests, private canonical graph
checks, exact origin grants and lost-acknowledgement custody. The managed Engine
continues to use the captured provider; there is no new selection or fallback in
that path. M08 moves to partial because this verifies message-object disclosure,
not general artifact downloads, search or streams. The broader completion gaps
remain visible in the workflow checklist.

## Fresh PostgreSQL onboarding and approval polling — 2026-10-11

The complete PostgreSQL P08 journey now has normal CLI/Vite/browser evidence.
On a blank home, the browser selected personal PostgreSQL, reviewed a disposable
TLS destination, entered passwords into real macOS Keychain custody, created
storage and continued into Core. The normal onboarding wizard selected the local
synthetic model and embedding provider, saved the Profile, and reviewed model,
relevance and indexing permissions. No authenticated TestClient configuration or
stored-state repair was used.

One prompt completed as turn `fa2d5606-2d25-4716-8968-7bcdbd0a329c` in conversation
`86714743-c095-438f-9999-f63d5f9c11c8`, displaying 8 input + 8 output tokens. Normal
Core restart retained the same completed turn, reply and usage. The synthetic
model recorded exactly one Agent completion, one separate retention generation
and two embedding requests. Core's artifact digest was unchanged across restart.
The runner confirmed removal of its owned Keychain entries, database namespace
and runtime role, and shutdown of its container and servers. Evidence is retained
at the directory named by `/private/tmp/current-branespace-full-pg-browser-stage`,
including `browser/{turn.result.txt,read-turn.result.txt,model-counts.json,result.json}`.

The browser trace also exposed repeated scheduled-presentation lookups during an
ordinary conversation. The computer-approval observer unconditionally attempted
scheduled custody before every read. It now reads using existing browser custody
first. Only an unavailable, still-live owner attempts the existing scheduled
rendezvous. A fresh canonical absence settles a completion race before that
lookup; `outcome_unknown`, failed reads and aborted requests are not converted
into absence or approval. No API, database contract, or architecture decision
changed.

Seven focused cases cover ordinary absence/pending/unknown observations,
scheduled recovery, pending publication, a terminal-owner race, failed reads and
abort. The focused four-file Shell selection passed **141 tests**, and TypeScript
passed. Its initial run also identified an outdated Spatial route fixture that
returned a permission error for prerequisite catalog reads. The fixture now
provides valid catalog/authority responses before testing the federation refusal;
production authorization was not weakened.

Commands and evidence:

- `npm run test:interaction -- src/bridge/functionTools/execution/scheduledPresentation.test.ts src/bridge/functionTools/execution/queuedFunctionToolTurn.test.ts src/bridge/agents/agenticSessionClient.test.ts src/bridge/authority/trustedShellSession.test.ts`
  from `shell/web`: 141 passed; `/private/tmp/scheduled-custody-final.log`.
- `npm run typecheck` from `shell/web`: passed;
  `/private/tmp/scheduled-custody-typecheck.log`.
- The final SQLite observer rehearsal used the previously completed disposable
  home after normal stopped `storage-maintain` admitted the changed Core artifact
  with zero forward migrations. Two explicit prompts completed with 16 tokens
  each. The final trace has one scheduled discovery during initial unavailable
  handoff, no scheduled lookup during healthy polling, and none at completion.
  Its servers stopped cleanly. Evidence:
  `/private/tmp/current-branespace-approval-polling-stage`.
- The corrected PostgreSQL browser repetition created another fresh home through
  the same native password/onboarding UI. Turn
  `76b30d1d-20fb-4441-80a6-9119c93abb83` completed with 16 tokens; all 27 observed
  computer-approval reads succeeded and no scheduled-presentation request occurred.
  Normal Core restart retained that exact completed reply and count. Agent
  generation stayed at one, with one retention generation and two embedding
  requests; Core's artifact digest stayed unchanged. Evidence:
  `/private/tmp/current-branespace-pg-polling-final-stage`.

Adversarial review followed the changed observer through browser authority,
scheduled publication, unavailable storage, terminal read races, cancellation and
exact decision signing. The correction does not infer ordinary or scheduled
ownership from a failed request, cache a negative claim, widen a presenter scope,
or retry a decision. The existing owner must still validate every returned packet.
The initial SQLite trace exposed the terminal lookup ordering; the corrected
scenario and regression above cover it. No additional authority change was needed.
All three affected source/test directories retain 15 entries, and the changed
files stay below 1,000 lines. `git diff --check` and new evidence-link checks pass.
The start-of-slice hash comparison identifies only these three Shell files and
the three updated storage documents; unrelated source was preserved.

A discarded PostgreSQL test setup let its 60-second native launch grant expire
before browser consumption. Its attempted ordinary restart correctly refused the
nonblank setup home; it did not initialize another store. Its runner cleaned up
the disposable role, namespace and container. The final fresh rehearsal consumed
its link promptly. This automation mistake is retained as failed rehearsal
evidence, not counted as a product recovery proof.

The PostgreSQL P08 exit is now rehearsed, matching SQLite. This does not close
P23/L03: transient Spatial indexing-pending responses were observed, and the
second-conversation related-result journey remains unverified. A pointer attempt
to fork a completed SQLite response was intercepted by its message body; that
separate UI finding remains recorded rather than counted as a passed journey.
These are disposable R&D proofs, not release or deployment qualification.

## Core provider boundary cleanup and verification — 2026-10-11

R&D closeout of the requested remaining direct-SQLite consumer refactor. Core
application consumers now use selected persistence sessions, repositories,
transactions and coherent readers. Native driver handles, statements and Core
repository constructors remain in the adapters and explicit startup composition
roots. The SQL boundary/import checks cover the package and executable repository
plugins; a separate source search covered the standalone plugin catalog. No
direct Core database access remains in those plugin runtime sources. Engine
adapters have no imports of one another.

The final source recheck covers **2,576 Core Python files and 723 plugin Python
files** across both plugin roots, with zero boundary violations. Native driver
imports remain inside adapters; 25 plugin test/tool/script files retain deliberate
fixture imports. The scan also checks executable SQL outside the data layer and
direct concrete Core imports outside the three startup composition roots. Its
record is `final-provider-source-audit.json` in the stage named by
`/private/tmp/current-branespace-managed-material-client-stage`.

The remaining concrete SQLite names represent adapter internals, plugin-private
Memory/Relevance stores and their physical custody, the explicitly SQLite stopped
file-backup format, or filesystem health markers. The standalone Engine smoke
script also deliberately inspects its SQLite test database. These are not Core
selection paths. Their removal would not improve the selected Core interface.
This audit does not claim that every database anywhere in Branespace uses the
Core provider or that private plugin data moves to a remote Core database.

The refactor covers Agent preparation, execution, cancellation and readback,
artifact approval/custody, conversation completion, OAuth journals and discovery,
plugin lifecycle/currentness, and spatial focus/page queries. Protocol-owned
OAuth event validation moved out of persistence into its existing contract owner.
Native-only inspection helpers used by tests moved into test support. A supplied
session retains its exact participants and history; unavailable storage does not
select or create a replacement store. Private scope and canonical evidence
remain checked before disclosure.

The full SQLite onboarding failure below now has a reproduced cause and a
corrected repetition. Terminal readback held a read snapshot, then currentness
opened another reader while a competing writer waited on the first snapshot.
The new reader waited behind that writer, producing unavailable currentness after
the Job/Run had already completed. A diagnostic trace in the real supervised Core
child established this lock cycle. Terminal readback now reacquires the selected
transaction scope using the existing currentness lock order. The admitted
writer exclusion protects independent currentness readers while the complete
terminal fact checks run. This uses ADR-175's existing serialized-write contract,
with no engine-specific application branch. Failed readback still preserves an
unknown outcome and does not replay model or computer effects.

A new shared native regression runs a real bound-Memory Agent workflow, waits a
competing writer behind terminal readback, opens an independent reader, verifies
the completed facts and confirms that the waiting writer proceeds afterward.
It passes on both SQLite and PostgreSQL. Existing cancellation, commit-uncertainty,
revocation, private ownership and terminal-fact rejection tests remain passing.

Verification used one consolidated selection followed by repairs and targeted
reruns, not a claim that the first run was green. The initial 158-module command
recorded 2,137 executed tests and 92 failed modules. Those failures included old
fixtures that initialized only native schema, passed removed connection arguments,
or patched obsolete helpers. Production defects found in the same work included
storage-bound consumption authority and preservation of spatial cursor validation.
The final current inventory for the selected 160 modules contains **2,431 distinct
tests with passing evidence, zero unresolved failures and zero remaining skips**.
This combines unaffected passing cases with their corrected reruns; it is not a
whole-repository run on one frozen revision. Twenty initially skipped acquisition
and registration cases were run with the explicit standalone plugin roots.

Commands and evidence:

- `.venv/bin/python /private/tmp/run-final-storage-pass.py`: consolidated SQLite
  and disposable TLS PostgreSQL pass. Failures retained, then repaired through
  `run-repaired-storage-pass.py`, `run-repaired-storage-cases.py` and
  `run-storage-followup.py`. A timed-out construction module's unfinished cases
  ran individually; an MVCC-horizon test ran without other cluster activity.
- `.venv/bin/python /private/tmp/run-terminal-final.py`: 115 affected tests;
  11 production launch, 43 architecture boundary, 19 cancellation and 21 Memory
  tests passed. Two remaining legacy terminal fixtures were corrected and their
  12 sequential tests and one currentness test passed; the other eight worker
  terminal tests had already passed. No integrity check was relaxed.
- `.venv/bin/python /private/tmp/run-final-unskipped.py` and
  `.venv/bin/python /private/tmp/run-final-fixtures.py`: all 20 previously skipped
  cases passed after correcting the Engine catalog root; two native spatial-page
  checks also passed after consolidating the related PostgreSQL query module.
- Focused `unittest -v` reruns covered the corrected public foreground projection,
  upgrade inventory fixture, terminal fixtures, and
  `MultipleModelProvidersTests.test_prepare_additional_provider_apply_defaults_then_save_exact_profiles`.
  Per-case logs and reconciliation are in `/private/tmp/provider-test-final-evidence.json`.
- Ruff checks/formatting passed for the changed Python files; `git diff --check`
  passed. All 87 affected source/test directories satisfy the 15-entry and layout
  limits; affected Python files are below 1,000 lines. The 1,600-line test inventory
  retains the owner's existing exact exception. The repository-wide architecture
  guard exposed eight unchanged pre-existing violations elsewhere: five directory
  counts and three source-line limits. They were verified against the starting
  snapshot and were not silently exempted or reorganized.

The corrected fresh SQLite rehearsal used normal Core CLI/Vite and the browser
for storage creation, model/embedding setup and permissions. One prompt produced
the visible reply and **8 input + 8 output tokens**. A normal Core restart retained
the exact completed turn `593b5914-2fd7-413d-bbbe-fb390f34490a`, reply and 16-token
display without another Agent generation. The Core source artifact was unchanged
between start and restart. A separate retention generation and one embedding
request were expected. The synthetic model and first-run catalog were local;
no ID account, TestClient configuration or stored-state repair was used.
Evidence: the directory named by `/private/tmp/current-branespace-fresh-browser-stage`,
especially `browser/{turn.result.txt,read-turn.result.txt,model-counts.json,result.json}`.
Owned Core/Vite/model processes and disposable PostgreSQL containers were stopped.

The adversarial pass challenged participant substitution, stale history/private
scope, the waiting-writer lock cycle, uncertain commits and repeated effects,
native SQL imports, and fixture shortcuts. The scope and failure evidence above
are retained. SQLite P08 is now rehearsed; PostgreSQL's earlier normal runtime
count/restart proof remains focused because its model configuration used
TestClient. Spatial/index availability errors and the broader P23/L01–L03 exits
are not closed by one completed response. The requested Core provider-boundary
refactor is complete; the broader managed/ID/recovery/engine checklist remains
explicit. No release qualification, public deployment or compatibility repin ran.

## Full SQLite browser onboarding failure — 2026-10-11

R&D through normal `.venv/bin/branespace serve`, Vite and Playwright CLI, using a
new disposable home, staged first-run plugin catalog and synthetic loopback model.
The clean repetition used the real browser for default Personal SQLite creation,
model and embedding selection, Profile permissions, Relevance authorization and
host-indexing authorization. No authenticated TestClient setup or stored-state
repair substituted for these steps. The wizard finished and the browser sent one
prompt. This is a failed P08 rehearsal, not a completed user journey.

The expected reply did not appear within the bounded observation. An exact
authenticated conversation read returned HTTP 200 and turn
`fc4c274c-9e8f-4ef5-8138-34628cf73d7f` in `outcome_unknown`, with no output and
**8 input + 8 output tokens** from one reported model call. The screenshot agrees:
“Outcome unknown”, 16 tokens and a paused queue. Canonical readback through the
selected storage shows valid model completion at sequence 86, a completed model
Move at 89, successful parent invocation at 90, completed Run/Job at 91–92, then
the unknown turn at 93. No observation claim or generated conversation message
followed that completed Run. The overall publication/coordination result remains
unproven even though these individual terminal facts are known.

The Core log separately records an index-maintenance `SQLITE_BUSY` read and a
writer-admission timeout after approximately five seconds while operational
failure reporting held the writer. These are concurrency evidence, not yet a
proven explanation of the turn outcome. Source inspection identifies terminal
readback/currentness and post-terminal coordination as the next diagnostic
boundaries. Do not reinterpret the turn as success, suppress its uncertainty or
repeat the model effect to repair the display.

After one normal Core restart, selected-storage readback retained the same
terminal turn and the model generation count remained one. The browser restart
assertion stopped on an ambiguous text locator, so this does not establish the
complete restart UI exit. The final fixture counts were nine metadata requests,
one Agent generation and one embedding request; no retention generation occurred.
An earlier exploratory attempt stopped at permission review at its bounded
deadline. Styled-checkbox and confirmation-dialog automation corrections in that
attempt are not product defect findings.

Evidence is retained under the directory named by
`/private/tmp/current-branespace-browser-onboarding-stage`, principally
`rehearsal/browser/{read-turn.result.txt,turn.png,failure-state.json,terminal-evidence.json,failure-classification.json,core.log,result.json}`.
The driver, browser actions, process records, unchanged source artifact digests
and disposable homes remain available for diagnosis. All ten recorded server and
browser process IDs were confirmed absent. No vault credentials were created;
no prompt was resubmitted. No product source was changed. No product suite,
release qualification, user-home reset or public deployment ran in this investigation.

SQLite P08 is now **partial**; PostgreSQL P08 remains **focused**. The checklist
is **54 families / 77 applicable cells: R9, F42, P15, O11**. Earlier focused
successes remain evidence of their bounded scenarios and do not close this failure.

## Queue read admission and PostgreSQL usage — 2026-10-11

R&D, preserving the original unavailable-usage evidence. A fresh normal Core
CLI/Vite browser run reproduced a completed Agent reply with unknown token counts.
The synthetic model supplied 8 input and 8 output tokens, but the optional native
statistics write timed out acquiring Core write admission: PostgreSQL
`LockNotAvailable`, SQLSTATE `55P03`, after 0.112 s. Its configured lock timeout is
100 ms. The separate retention observation succeeded. The application and Shell
correctly represented the missing Agent observation as unknown, not zero. No
model execution was retried. This explains this reproduction; it does not prove
the exact lock holder in the earlier Refresh probe.

A second unmodified-source probe recorded 123 queue-snapshot writer bodies of
at least 50 ms, ranging from 0.134 to 0.950 s. These include unchanged reads that
should not acquire write admission. The controlled shared native regression held
an unrelated writer open and demonstrated that an unchanged queue snapshot waited
for it. This is direct evidence of avoidable contention, not proof that every
missing optional usage observation has this cause. The successful pre-change
count/restart probe remains retained alongside the failure.

`PersonalPendingInputStore.reader` now supplies the existing private queue reads
inside the caller's coherent read snapshot on both adapters. Unchanged snapshots
and captured-command reads use it. A snapshot requiring durable reconciliation
closes the reader, acquires the selected writer, and recomputes all transitions
from current facts before publishing. Explicit Resume, edited intent, ownership,
history and canonical event checks remain in force. Reader lifetime, thread and
participant checks deny escaped or foreign use; mutation requires writer authority.
Background recovery enumeration (`PendingInputs.sessions`) remains writer-bound
because it also validates managed capture custody. This slice does not claim to
remove every polling writer or guarantee optional statistics under contention.

The corrected fresh PostgreSQL count/restart rehearsal used TLS and a restricted
runtime role, the installed first-run catalog, a synthetic model, authenticated
TestClient onboarding configuration, and normal Core CLI/Vite/browser execution.
The browser authorized the Profile, sent one prompt and displayed **16 tokens**.
The exact turn `0e3c4e3b-c499-41c6-9285-50762096512e` retained the same reply and
8 + 8 usage after Core restart. One Agent generation and one retention generation
remained one each; restart added one model-metadata request. The source artifact
digest was unchanged. Both optional writes succeeded, in 0.033 and 0.025 s.
The trace recorded no queue-snapshot writer body of at least 50 ms. Recovery
enumeration still held writer admission; broad spatial errors remain P23/L03.
These unmatched diagnostic samples are not a latency benchmark.

An earlier corrected-source attempt completed its prompt but failed restart
while a concurrently running architecture guard temporarily inserted source
fixtures. Core rejected the changed artifact. That attempt is retained as failed,
not a product restart pass. The stable-source repetition above supersedes its
restart evidence. The final count assertion compares generation requests;
metadata inspection at startup is not a replayed model generation.

Verification commands and outcomes:

```sh
BRANESPACE_TEST_POSTGRES_ENV=<private-fixture-env> BRANESPACE_TEST_POSTGRES_PORT=<loopback-port> .venv/bin/python -B -m unittest -v tests.integration.agents.pending_inputs.test_queue tests.integration.substrate.events.test_postgresql_native_stats.PostgreSQLNativeStatisticsTests.test_writer_contention_is_bounded_and_optional_recorder_never_retries
BRANESPACE_TEST_POSTGRES_ENV=<private-fixture-env> BRANESPACE_TEST_POSTGRES_PORT=<loopback-port> .venv/bin/python -B -m unittest -v tests.integration.agents.pending_inputs.test_queue.SQLitePersonalPendingTests.test_reader_has_no_write_authority_and_expires_with_its_context tests.integration.agents.pending_inputs.test_queue.PostgreSQLPersonalPendingTests.test_reader_has_no_write_authority_and_expires_with_its_context
.venv/bin/python -B -m unittest -q tests.architecture.governance.test_accepted_identity_storage_adrs tests.architecture.repository.test_import_and_core_boundaries
```

The first command passed 51 of 53 checks; two new denial tests supplied an invalid
duplicate creation and received its existing conflict before reaching write
admission. Changing the test to a valid new input exercised the intended boundary;
both corrected checks passed. Thus 53 distinct focused behaviors have passing
evidence across these runs, including nonblocking native reads on both engines,
read-to-write reconciliation after an intervening Resume/edit, reader denials,
and the unchanged bounded optional-recorder/no-retry behavior. The 73 architecture
checks passed. Ruff check/format and structure checks pass for the five affected
source/test directories. Native fixture checks used isolated loopback namespaces;
the browser rehearsal separately used verified TLS and restricted runtime access.

PostgreSQL P08 moves from partial to focused: the usage discrepancy is explained
and its live count/restart subjourney is rehearsed, but complete browser onboarding
is not established by TestClient configuration. SQLite P08 remains focused. L02
remains partial pending the remaining measured latency work. Source inventory is
now **96 mapped contracts / 560 distinct methods**, with no mapped missing body,
placeholder, participant or call-shape finding. The new reader entrypoint adds
one method; inherited reader methods are counted once.

Evidence is under the directory named by
`/private/tmp/current-branespace-pg-usage-stage`: the original failure,
`writer-trace`, `fixed`, `fixed-restart`, `comparison.json`, the source patch and
`coverage-final/coverage.json`. Owned servers, browser and PostgreSQL container
were stopped; fixture password and private keys were removed. No full product
suite, release qualification, user-home reset or public deployment ran. The
adversarial self-review found no remaining defect in this bounded change; optional
observation loss, recovery-enumeration contention and the broader workflow exits
remain explicit limits.

## P08 token usage evidence correction — 2026-10-11

R&D, read-only investigation of the retained Refresh evidence. The previous
summary incorrectly attributed the PostgreSQL **Tokens unavailable** display to
the SQLite probe as well. The SQLite `verified.png` visibly shows **16 tokens**.
The PostgreSQL `before.png` and `refresh-1200.png` do show unavailable usage; that
observation remains unresolved.

Reading the retained SQLite database through its statistics adapter returns
8 input and 8 output tokens for the exact completed Agent Run, with one reported
call and no incomplete calls. Its canonical events contain two observations:
one Agent call and one separate Memory retention call, each reporting 8 + 8.
The daily aggregate is therefore 32 tokens; the Agent turn correctly shows 16.
The real `AgentSessionService` read, explicitly composed with the retained
SQLite conversation and statistics adapters, returns that same completed turn
and its 16-token usage. No model was called and no stored data was repaired.

The retained home deliberately excludes runtime lock files, so saved-home
selection cannot reopen that copy as a live installation. The explicit
read-only composition above verifies the saved application projection; it is
not a restart rehearsal. The daily aggregate uses the supported seven-day
summary period. Neither result establishes a fresh live workflow.

This corrects SQLite P08 from partial to focused. Its complete normal
onboarding/count/restart exit still needs rehearsal; PostgreSQL P08 remains
partial. The current checklist is **54 rows / 77 applicable cells: R9, F42,
P15, O11**. No product source changed, and no product suite or release
qualification ran for this correction. The review checked the screenshots
against canonical observations, exact Run aggregation and the application
projection rather than relying on the prior narrative.

Diagnostic outputs and the before/after documentation comparison are retained
under `/private/tmp/branespace-usage-trace-l6cq291m`. The original browser evidence
remains under `/private/tmp/branespace-spatial-recovery-eikmrcnm`.

## Conversation Refresh and spatial readiness — 2026-10-11

R&D, using fresh personal homes, normal Core CLI/Vite startup, native PostgreSQL
and SQLite, the installed first-run plugin catalog and a synthetic local model.
Profile configuration used authenticated onboarding HTTP through TestClient;
profile authorization, conversation submission and read controls used the live
browser. Temporary content-free observers recorded spatial service outcomes in
the actual Core child. These are bounded diagnostics, not a clean combined
onboarding or release qualification run.

The original Refresh control was present and focusable but clipped with its
parent heading to one pixel. At its center, Chromium hit the empty-state or
transcript element instead of the button, including at 1200×893. The correction
hides only the noninteractive title and retains the existing Refresh action in
the header, aligned to the right. It changes no read handler, storage contract,
authority, database adapter or execution behavior.

The corrected PostgreSQL browser activates the button at 1200×893, 800×600 and
390×844; pointer clicks and keyboard Enter complete successful application reads
while preserving the visible reply. Model counters remain one Agent completion
and one separate retention call. Vite activated the edited presentation during
this probe, so it is not evidence of an uninterrupted whole-workflow recovery.
The broad first response matcher could also observe another session-family GET;
the subsequent SQLite probe verifies exact canonical conversation paths instead.

The fresh SQLite browser started on corrected source. Empty-conversation refresh
at desktop and phone widths retained an unsent draft and returned zero turns.
After one Agent completion, each of the three viewport sizes reread exactly the
same conversation and completed turn through `/api/v1/agent-sessions/{uuid}`.
Keyboard refresh retained the visible reply. Final counters again contain one
Agent completion and one retention call; refresh made no additional model call.
The bounded SQLite driver exited successfully with its workflow marker.

The PostgreSQL trace also reproduced five spatial HTTP 503 responses. Each came
through `presentation_coordinate()` from the explicit `ranking_unavailable`
branch at `resolve_host_local_query_projection()`: it could not prove a usable
promoted projection or an active build. After permission/indexing setup, nine
reads reported indexing pending (425); two accepted query responses then returned
200/empty with no related messages in the one-conversation corpus. No failure was
converted to an empty result. This narrows the former unexplained 503, but does
not establish every setup transition or recovery from storage loss. A second-view
attempt opened a new empty conversation, then timed out while the view menu
intercepted the next click; no second prompt was submitted. Its failure is retained,
and the broad PostgreSQL driver remains `completed: false`. L03 stays partial.

The PostgreSQL probe displayed **Tokens unavailable**, although its synthetic
model responses supplied usage counts. This slice does not determine whether
that discrepancy is in reporting composition or the fixture path. The initial
summary incorrectly made the same claim for SQLite; the
[P08 evidence correction](#p08-token-usage-evidence-correction--2026-10-11)
confirms its visible 16-token result. PostgreSQL P08 remains partial and SQLite
focused pending their full count/restart exits. Prior successful statistics
evidence remains recorded.

Two existing composed recovery tests failed identically with the turn-start
source: they expected the former generic failure banner. Their assertions now
follow the existing quiet details dialog, preserving the original obligations:
five-second presentation grace, no read from inspection alone, a stable failure
through a pending refresh, explicit recovery, and separate indexing authority.
An index review does not include unrelated query diagnostics merely because an
optional lookup failed. An initial assertion update also exposed the supported
fallback placement and a strict TypeScript `hidden` union; those test corrections
are retained in the diagnostic logs. No production recovery semantics changed.

The final focused command, from `shell/web`, passes **61 tests** across five files:

```sh
npm run test:interaction -- src/modules/agentic/workspace/agentic-composer-layout.test.ts src/modules/agentic/workspace/agentic-theme-contract.test.ts src/host/workspace/composition/WorkspaceIndexingRecovery.interaction.test.tsx src/host/indexing/relatedReadStatus.test.ts src/modules/spatial/presentation/sourceNotice.test.ts
npm run typecheck
```

TypeScript passes. The two affected source-directory structure checks and scoped
whitespace checks pass. jsdom prints its existing unimplemented `scrollTo` notice;
the real browser supplies the geometry, pointer and keyboard evidence. The scoped
adversarial review checked clipped ancestors, compact layout, draft retention,
exact read correlation, stable turn identity, absent effect replay and truthful
failure/pending/empty distinctions. Broader spatial recovery and usage reporting
remain open; no latency improvement or complete goal conformance is claimed.

Evidence is under `/private/tmp/branespace-spatial-recovery-eikmrcnm`, including
before/after geometry and screenshots, spatial exception paths, the failed and
corrected response matchers, baseline/final tests and the separate SQLite result.
Owned Core/Vite/model processes, both browser sessions and the named disposable
PostgreSQL container were stopped; temporary database password and TLS key files
were removed. No user home, release artifact, dependency pin or public deployment
was changed.

## Public interface coverage

| Measure | SQLite | PostgreSQL |
| --- | ---: | ---: |
| Mapped Core persistence contracts with required methods present | 96 / 96 | 96 / 96 |
| Distinct required methods with non-placeholder bodies | 560 / 560 | 560 / 560 |
| Missing required method bodies | 0 | 0 |

The audit resolves inherited methods and compares signatures and participant
fields. Its 584 method slots reduce to 560 distinct requirements. The four
base protocols `ConnectionStore`, `PluginSettingsStore`, `ScopedPermissionGrantStore`
and `PersonalPendingInputReader` are covered through their mapped derived contracts.
Adapter-private helpers and plugin-private databases are outside this comparison.
Startup factory composition is tracked separately from this method inventory.
No mapped placeholder, missing participant field or call-shape discrepancy was
found. This is an explicitly mapped contract inventory, not a proof that every
SQLite class needs a PostgreSQL equivalent.

The managed-service profile additionally exposes the seven-method
`ManagedNamespace` and three-method `ManagedStorageMaintenance` contracts. Their
admitted implementation is PostgreSQL; they are tracked separately from the
mapped inventory above. The runtime handle is already in that inventory. These
contracts do not themselves admit a package or qualify another engine. Managed
restoration adds seven owner methods, three lease methods and one prepared
replacement method, all implemented by PostgreSQL and audited separately.

The earlier Settings/bootstrap snapshot consolidated `SettingsReader` into
`SettingsStore`, leaving 87 mapped contracts. Remote startup recovery now exposes
one previously adapter-private read through `PersonalTurnStore`, increasing the
distinct method inventory from 520 to 521. Both adapters implement that contract.
Standard Agent execution now also requires bounded invocation-to-Job and
Run-to-computer-operation reads, bringing the inventory to 523. Both adapters
implement these through their own native queries.
Live Run inspection also exposes the existing coherent database-count requirement
through `RuntimeStore.count_moves_for_run`, bringing the inventory to 524. Each
adapter implements its own aggregate within the supplied session.
Profile debugger history adds a bounded candidate-query contract with two reads,
bringing the inventory to 88 contracts and 526 distinct methods. Both native
implementations return logical coordinates; application inspection retains the
existing canonical lineage and private-ownership checks before disclosure.
Response-construction preferences expose an existing adapter-specific application
boundary through one two-method contract, bringing the inventory to 89 contracts
and 528 distinct methods. Both adapters implement it. This illustrates why counts
can grow while completing composition: the inventory measures the current mapped
interfaces, not an immutable total of every remaining application boundary.
Startup initialization now exposes the policy store's existing validation and
supported conversion responsibility through `ComputerDelegationPolicyStore`.
Both adapters implement the additional method, bringing that inventory to 529.
Captured tool-result storage now exposes its existing capture/read boundary through
`PluginViewResultStore`, bringing the mapped inventory to 90 contracts and 531
distinct required methods. Both native stores implement it; no schema changed.
Remembered consent now exposes six previously adapter-specific operations through
`RememberedToolApprovalStore`; the existing derived-operation creation method is
also explicit in `ToolOperationApprovalStore`. Both adapters implement these seven
requirements, bringing the inventory to 91 contracts and 538 distinct methods.
Finite Run delegation adds five existing operations through `ToolDelegationStore`,
implemented by both adapters, bringing the inventory to 92 contracts and 543 methods.
Native-tool compatibility adds four existing reservation/receipt operations through
`NativeToolCheckStore`; both adapters implement it, bringing the current inventory
to 93 contracts and 547 distinct methods.
Reviewed OAuth client setup adds its three existing journal operations through
`ExternalClientSetupStore`, bringing the current inventory to 94 contracts and
550 distinct required methods. Both native adapters implement the contract.
Terminal provider-failure inspection now exposes its bounded native fact query
through `SequentialDiagnosticReader`; the event-store contract also exposes the
current committed event head used to invalidate diagnostic caches. Both adapters
implement these two requirements, bringing the inventory to 95 contracts and
552 distinct required methods.
Remote-channel approval presentation now reads its exact canonical source event
through `ToolOperationApprovalStore.source_event_id`, replacing an application
call to a private adapter helper. Both native stores implement it, bringing the
current inventory to 553 distinct methods across the same 95 contracts.
Managed startup now makes the runtime handle's existing `close()` responsibility
explicit, bringing the inventory to 554. Both native implementations already
provide it; this adds no missing method backlog.
Conversation CLI integration now exposes two existing relation-read requirements:
bounded diagnostic reads by type and strict adjacency windows within a supplied
snapshot. Both native adapters implement them, bringing the inventory to 556
distinct methods across the same 95 contracts.
Capability-result provenance adds one bounded private relation-candidate query.
Both adapters apply the supplied ownership scope before the limit through native
queries, bringing the current inventory to 557 distinct methods. Application
inspection still validates canonical facts and the message's owned parent before
disclosing any candidate.
Relevance write admission adds one coherent-session method for proven contention
before the caller's transaction body begins. Both adapters implement it, bringing
the inventory to 558 distinct methods. Native locks and failure classification
remain internal to each adapter.
The existing one-shot spatial CLI now exposes its private candidate metadata
read through `SpatialSemanticCandidateReader`. Both adapters implement it in the
supplied coherent session, bringing the inventory to 96 contracts and 559 distinct
methods. The port contains logical metadata; native queries remain in each adapter.
Personal queue read composition adds `PersonalPendingInputStore.reader`, bringing
the inventory to 560 distinct methods across the same 96 contracts. Its six
existing query methods are inherited by the bound writer contract and counted once.

**100% method presence is not whole-goal completion.** Existing methods and
application admission gates can still reject unsupported workflows. Independent
PostgreSQL Core now has normal CLI initialization, startup and maintenance evidence.
Its database-selection form now includes password entry and owned OS-vault
custody; the managed profile remains explicitly bounded. The focused evidence below does not qualify the whole goal.

## Remaining work toward the goal

Historical wider backlog: the [final R&D delivery review](#final-rd-delivery-review--2026-10-12)
and current workflow scope supersede this section's completion requirements.
The original text is retained as the record of the earlier investigation.

The [workflow checklist](core-storage-workflows.md) now breaks these areas into
stable IDs: P01–P24 (personal), M01–M13 (managed), I01–I07 (ID/Registry),
L01–L04 (measured latency/failures), G01–G02 (completion checks) and E01–E03
(further engines). Its states distinguish focused checks from normal-interface
rehearsals. G01 tracks the remaining application-entrypoint audit explicitly.

| Area | Remaining work |
| --- | --- |
| Core behavior and application composition | Standard Agent execution, Memory observation, saved replies, computer approval/presentation, conversation settlement, known worker-launch failure handling and explicit v2 HTTP response construction have selected-store evidence. CLI foreground execution, constructed disclosure, standalone and live Run inspection, function-tool CLI inspection/receipts, Profile debugger history and saved function-tool Profile configuration pass on both native adapters with explicit test startup composition. Assembled server onboarding, restart, plugin lifecycle, Shell inspection, saved response preferences, skill management/provenance and token usage also pass under that R&D admission. Managed queue composition has real HTTPS execution evidence with either native origin store. Startup policy initialization, captured tool-result custody/disclosure and live typed-tool record services pass focused checks. Remembered consent and initially approved finite Run requests now pass on both native stores. Native-tool compatibility reservations, receipts and option readback now pass the same HTTP contract on both native stores. Reviewed OAuth client setup, atomic registration publication and sign-in after runtime remount now pass on both native stores. Terminal provider-failure projection, endpoint reconstruction and history/event-head cache validation now pass on both native stores. Remote-channel tool approvals now pass native review, decision, reservation, receipt and failure checks on both stores. Normal PostgreSQL CLI initialization, independent Core startup, foundation onboarding, restart and explicit maintenance now also pass without substituting a test provider at startup. Ordinary/contextual conversation turns, composite model delegation, capability-result recording and both capability-result provenance readers also have selected-store evidence. Model provenance, model/capability causality, complete turn-step inspection, composite model binding inspection, parent/child delegation inspection and exact terminal-event lookup now also have selected-store evidence. Remaining application consumers still require inspection and integration; method presence does not establish that every workflow uses the supplied interfaces. |
| Onboarding and provider admission | Complete remaining composed performance/error-path verification and independent remote Core backup/restore. The existing personal local-file snapshot now verifies its exact selected-store identity and retains runtime exclusion; it does not capture remote Core data. Native personal and managed package admission, exact adapter selection, credential setup and managed packaged restoration have focused evidence. Preserve offline default SQLite and explicit failure recovery. |
| Managed identity and private data | Close the remaining ownership, disclosure, execution and recovery scenarios across the composed service/client workflows. |
| ID service | Close outstanding operational and deployment work beyond the bounded dual-runtime identity proofs. |
| Whole-system verification | Run a complete fresh-environment rehearsal, resolve regressions found there, and perform the final adversarial review. The four previously tracked model architecture failures are resolved below. Focused slice checks do not substitute for this. |
| Further database engines | Oracle, SQL Server and MySQL have complete provider implementations and focused native admission evidence. The dated implementation batches above record tested versions, prerequisites, failures and remaining deployment limits; broader browser/managed/ID qualification remains separate. |

Method counts do not weight transaction semantics, recovery or integration effort.
They therefore provide no defensible overall completion percentage or time estimate.
There is no missing PostgreSQL method backlog within this mapped inventory.
Responsibilities outside the mapped interfaces and unsupported variants inside an
existing method can still require native implementation. The remaining SQLite/
PostgreSQL work includes that audit, complete application integration and behavioral
proof. Supporting the other three engines requires additional adapter work.

## PostgreSQL live review recovery and scheduled handoff — 2026-10-11

L04 now has a completed normal-startup PostgreSQL browser journey in addition
to the preceding SQLite evidence. A fresh disposable home used the independently
started Core CLI, Vite Shell, verified-TLS PostgreSQL, real registered CRM/computer
plugins and a synthetic local model. Profile setup used authenticated TestClient
HTTP; task creation, conversation opening and all approvals used the live Shell.

The first PostgreSQL attempt exposed a handoff race: turn acceptance had already
committed its exact scheduled occurrence link, but the process-local dispatch
acknowledgement was not yet published. Opening the conversation returned a 409;
the Shell then tried queue custody and stopped observation. Manual Refresh could
recover the review, but investigation consumed its original two-minute deadline.
That attempt is a failure: native history records typed approval expiry, zero
contacts and a later file-read request. Stop was requested; its final captured
turn remained `cancellation_requested`. No success or settled cancellation is
inferred from the fixture's exit code.

The correction keeps that intermediate state explicit. An existing live scheduled
execution reads the already committed occurrence through its selected storage
interface. Only an exact running occurrence/session/turn link can return a
content-free pending handoff. It contains no presenter key, performs no durable
write and does not acknowledge or resubmit work. The Shell continues its existing
bounded read/pause cycle instead of attempting unrelated queue custody. Wrong
identities, retired executions, failed reads and changed browser authority remain
unavailable. The ready handoff and normal approval authority are unchanged.
This implements ADR-172's existing later-presentation rendezvous; it adds no
database-specific branch, durable state or architecture decision.

Two forced HTTP cases, routed and direct, failed with the original 409 and pass
after correction. They hold publication after native acceptance, verify the exact
pending payload and unchanged durable occurrence, reject unauthorized/foreign/
closed-owner reads, release publication and complete the signed approval flow.
Shell cases verify pending-to-ready adoption with GETs only, strict identity and
shape validation, browser changes/abort and retirement without endless retry.
The corrected live browser reached the review without a manual initial Refresh;
that live sample made one successful claim and does not itself prove it happened
inside the forced pending window.

In the corrected journey, native table locks interrupted typed, read and disclose
reviews for **8.10, 8.20 and 8.20 seconds**. All 32 model-counter samples within
each interruption were unchanged. Typed and disclosure reviews stayed visible;
the file-read observer required its normal Refresh and restored the exact review
in **2.815 seconds**, one local observation rather than a latency guarantee.
All decisions were explicit after lock release. The first attempt to acquire the
file-stage test lock timed out before holding it; that failed injection is retained
separately. Content-free wait inspection preceded the successful bounded repeat.

The same page reached completion without reload, restart or a remaining approval
warning. Native inspection confirms exactly one completed occurrence/turn, one
contact, one acquisition intent/terminal pair, one acquired-artifact fact and one
disclosure-admission fact. Typed, read and disclose each have one
`prepared -> approved -> consumed` history with unchanged approval identity,
deadline, request digest and rendering digest. The browser recorded one successful
decision POST per history. Four tool-model calls contain file bytes only in the
last two calls, after disclosure consent. Expected interruption responses and the
separately tracked optional catalog failure are retained in the browser record.

Verification:

```text
.venv/bin/python -B -m unittest tests.integration.agents.pending_inputs.test_scheduled_approval.ScheduledApprovalTests tests.integration.agents.pending_inputs.test_scheduled_tasks
npm run test:interaction -- src/bridge/functionTools/execution/scheduledPresentation.test.ts src/bridge/functionTools/execution/queuedFunctionToolTurn.test.ts src/bridge/functionTools/execution/functionToolRunClient.test.ts src/modules/agentic/functionTools/functionToolControls.test.ts
npm run typecheck
.venv/bin/python -B -m unittest tests.architecture.conversations.test_accepted_scheduling_adr
.venv/bin/ruff check branespace/app/server/features/agents/scheduling/endpoint.py branespace/app/server/features/agents/scheduling/execution.py tests/integration/agents/pending_inputs/test_scheduled_approval.py
.venv/bin/ruff format --check branespace/app/server/features/agents/scheduling/endpoint.py branespace/app/server/features/agents/scheduling/execution.py tests/integration/agents/pending_inputs/test_scheduled_approval.py
.venv/bin/python -B /private/tmp/branespace-pg-live-review-mu721hqv/corrected/run-browser.py postgresql
```

The backend command passed **28 checks**, skipping 15 optional PostgreSQL cases
because its test environment was not configured for them. The separate native
PostgreSQL browser rehearsal is the evidence above. **131 Shell checks**, two
scheduling architecture checks, TypeScript, Ruff and the three affected source
directory structure checks passed. The driver finished inside its eight-minute
window with a verified success marker; owned servers, browser and container were
stopped. Temporary launch handoffs and fixture database credentials were removed.

The adversarial pass checked authority-free pending publication, exact canonical
correlation, terminal/foreign absence versus pending, no state mutation on claim,
unchanged review deadlines/commitments, separate acquisition/disclosure, no
duplicate decisions and no effect during the injected interruptions. Source
changes are confined to the existing scheduling composition, Shell handoff and
their test files. Evidence and both failed attempts are retained under
`/private/tmp/branespace-pg-live-review-mu721hqv`.

L04 moves from partial to rehearsed: **53 rows / 75 cells: R10, F40, P13, O12**.
This bounded R&D result does not close P23/L03, managed tool/scheduling exposure,
the complete consumer audit or the combined final rehearsal. Full product suites
and release qualification did not run.

## Live typed and file approval recovery — 2026-10-11

L04 now has a combined live SQLite journey through a prepared typed-tool review,
file-read consent and separate model-disclosure consent. A fresh home used normal
Core CLI startup and the Vite Shell, actual CRM/computer/Agent plugins and a local
synthetic model. Plugin onboarding, Profile setup and grants used authenticated
application HTTP; task scheduling and every operation approval used the browser.
No existing development home was reset.

The first journey held a native exclusive SQLite transaction for 8.23, 8.22 and
8.19 seconds while each respective review was pending. Model counters stayed
unchanged in all 32 samples of each interruption. The typed and read reviews
required their visible **Refresh status** controls; the disclosure review stayed
visible. Their original fingerprints, deadlines and canonical commitments were
unchanged, and each operation required an explicit decision after lock release.
One contact and one acquired file resulted, with one completed occurrence/turn.
The file's contents appeared only in model requests after disclosure approval.

The browser exposed an unnecessary delay in file-review recovery: explicit
Refresh retained the current revision and requested a 20-second change wait,
although the current review was what the user needed. The original live check
did not redisplay the review within 15 seconds. Two focused regressions reproduced
the same request for both read and disclosure stages. The Shell now requests
the current state immediately on explicit Refresh, preserving its revision,
then resumes normal long polling. Backend authority, deadlines, decisions,
ports and adapter selection are unchanged.

A second fresh-home journey verified that correction. Its two native locks
occurred during file-read consent and left that review visible. To exercise
the Refresh action deterministically, the isolated browser then interrupted
one artifact-observation GET at each file stage. After restoring that transport,
the identical reviews reappeared in **102 ms** and **41 ms** respectively; each
still needed its explicit approval. These are two local observations, not an
engine performance benchmark. The task completed on the same page, without a
restart or lingering approval warning.

Read-only native inspection of both retained homes confirms exactly one contact,
one acquisition intent/terminal pair, one acquired-artifact fact and one
disclosure-admission fact per journey. Each has three separate approval histories:
typed, read and disclose each transition `prepared -> approved -> consumed`.
Each browser recorded exactly one successful decision POST for each history.
Deadlines and request/rendering commitments stay identical within each history.
The four tool-model calls contain no file content in the first two calls and
the synthetic file content in the final two calls after approval.

The initial driver's eight-minute watchdog expired after the durable turn had
completed, before the controller recorded its success marker. Its nonzero result
is retained rather than rewritten. The corrected driver finished inside its
deadline with exit zero. Both sets of owned Core/Vite processes and browsers
are stopped, and their private launch handoffs were removed.

Verification:

```text
npm run test:interaction -- src/modules/agentic/functionTools/computerArtifactApproval.test.ts -t 'explicit refresh restores'
npm run test:interaction -- src/modules/agentic/functionTools/computerArtifactApproval.test.ts src/modules/agentic/functionTools/approvalObservation.test.ts src/modules/agentic/functionTools/functionToolControls.test.ts
npm run typecheck
.venv/bin/python -B /private/tmp/branespace-live-review-s6yjt2oc/corrected/run-browser.py sqlite
.venv/bin/python -B /private/tmp/branespace-live-review-s6yjt2oc/verify-durable.py
```

The first command failed both new cases before correction and passed afterward.
The complete focused frontend run passed **46 checks** in 4.19 seconds;
TypeScript and the affected 15-entry directory's structure check also passed.
The adversarial review covers unchanged revisions/deadlines, separate stages,
no automatic decisions, no duplicate POSTs, inactive/disposed views, late
acknowledgements and bounded subsequent polling. Source changes are confined to
the file-review control and its existing test module. Evidence, initial failures,
browser scripts, native readback and cleanup are retained under
`/private/tmp/branespace-live-review-s6yjt2oc`.

The optional model-catalog failure and spatial/Relevance authorization responses
remain visible in the browser evidence; this does not close P23/L03. At this
SQLite slice, PostgreSQL's combined journey was still open and L04 was partial
(**53 rows / 75 cells: R9, F40, P14, O12**); the later PostgreSQL section above
records its completed rehearsal. Backend
suites, the full managed rehearsal and release qualification did not run in this
slice; preceding native approval-owner checks remain separate evidence.

## Two-stage artifact approval observation recovery — 2026-10-11

L04's artifact-delivery gap now has a correction and focused evidence. A new
selected-store HTTP regression reproduced the original behavior: temporary
currentness-read failure caused the presentation loop to exit, attempted
invalidation, and returned HTTP 503 to the waiting decision request. The failed
run is retained. The same test passes after correction for both native adapters.

The artifact owner keeps a prepared review within its original UTC and monotonic
deadlines while observation is unavailable. Its presenter waits between reads;
an unavailable submitted decision receives a retained unavailable receipt and
is never replayed. Recovery requires fresh verification and a new explicit
command. Both the file-read and model-disclosure stages exercise this sequence
through public presenter observation, real ASGI decision POSTs and the Run owner. Their separate
canonical approvals are consumed independently; the read permission cannot
stand in for disclosure permission. The flow retains exactly six approval
transition events across the two stages.

Refresh also reads back the canonical pending record. A changed record closes
the owner without trying to replace that record or reuse its proof. Confirmed
authority rejection and expiry retain their terminal behavior. Unknown
transaction outcomes close the owner and prevent cleanup from retrying a
mutation. Ordinary proof formats, storage ports, durable state machines and
deadlines are unchanged; this applies ADR-159's existing transport/decision
distinction. No adapter imports or database selection branches were added.

Independent native interventions also pass for **each stage**. SQLite's own
probe holds an exclusive database transaction and bounds its read wait to 30 ms.
PostgreSQL's own probe holds an exclusive lock on its canonical event table and
uses an 80 ms read lock timeout. Each failed observation attempts zero approval
transitions. After lock release, the same review is approved explicitly and
consumed. These probes use disposable state and synthetic artifact metadata;
they establish consent recovery, with no claim of complete live file acquisition
or model transmission.

The adversarial pass covers changed canonical records, unverified presenter
authority, actual retirement, UTC/monotonic expiry, wrong stage/path/version,
restarted owners, duplicate decisions, simultaneous consumption and unknown
commit outcomes. Failure diagnostics retain their private-data exclusions.
There are **98 distinct passing behavior checks**: 42 SQLite/HTTP/observation
checks, 32 matching PostgreSQL lifecycle checks, and 24 shared presenter/typed-tool
regressions. The native interventions are separate probes. Three focused
architecture checks, scoped Ruff lint/format and three affected-directory
structure checks also pass. The redundant PostgreSQL-only test spying on
`sqlite3.connect` was removed; both adapters retain the shared positive lifecycle
and two-stage recovery tests.

```text
.venv/bin/python -B -m unittest -v tests.integration.agents.artifact_approvals.test_selected_storage.SQLiteSelectedArtifactApprovalTests tests.integration.agents.artifact_approvals.test_terminal_wait tests.integration.agents.artifact_approvals.test_http_observation
.venv/bin/python -B /private/tmp/branespace-artifact-review-3uw92349/verify-postgres.py
.venv/bin/python -B -m unittest -v tests.integration.agents.function_tools.admission.test_operation_presenter tests.integration.agents.function_tools.storage.test_review.SQLiteReviewTests.test_signed_web_consent_drives_actual_selected_typed_execution tests.integration.agents.function_tools.storage.test_review.SQLiteReviewTests.test_unavailable_submission_needs_a_new_explicit_command_after_recovery
PYTHONPATH=. .venv/bin/python -B /private/tmp/branespace-artifact-review-3uw92349/probe-native.py
.venv/bin/python -B /private/tmp/branespace-artifact-review-3uw92349/native-postgres/verify-postgres.py
```

The new HTTP regression first failed in 1.864 s and passed after correction in
2.919 s, before the complete focused runs above. The SQLite/HTTP run took 22.493 s;
the PostgreSQL lifecycle run took 22.294 s. These are R&D test durations, not user
latency measurements. Exact snapshots, initial failure, native probe output and
cleanup evidence are under `/private/tmp/branespace-artifact-review-3uw92349`.
Both disposable PostgreSQL containers and their temporary credentials were
removed. Existing development data and unrelated source files were preserved.

The later live SQLite rehearsal above supplies the combined prepared typed-tool
and artifact journey; its PostgreSQL counterpart remains required. This slice composes the actual HTTP
contracts with a controlled owner lookup and synthetic application authority;
it does not establish managed artifact exposure under M09. L04 stays partial,
and the index remains **53 rows / 75 cells: R9, F40, P14, O12**. Full suites,
the complete fresh managed workflow and release qualification did not run.

## Prepared typed-tool review observation recovery — 2026-10-11

The preceding L04 probe's prepared typed-review failure is now corrected.
ADR-159 already distinguishes transport loss from a decision and independently
proved presenter loss. A failed observation of an acknowledged prepared record
does not prove that an approval write had an unknown outcome. The correction
retains the existing private review while observations are unavailable, bounded
by its original UTC and monotonic deadlines. It creates no new durable state,
extends no authority, and never revives a terminal approval.

A native SQLite exclusive-lock probe first reproduced the defect: refresh
attempted zero approval transitions, left the durable record `prepared`, but
raised `FunctionToolOperationApprovalOutcomeUnknown` and permanently closed the
owner. The corrected probe refuses observation without closing that owner; after
release, it returns the same review. Explicit approval then executes the fixture
typed tool once and durably consumes the approval. An independent native
PostgreSQL probe holds an exclusive lock on its approval table and uses an
80 ms read lock timeout. It likewise attempts no transition during failed
observation, recovers the same review, and consumes it after one explicitly
approved invocation. Each intervention belongs to its selected implementation;
neither adapter inspects the other.

The Job-presenter registry now lets a retained review distinguish unverifiable
authority from an absent/retired exact session. Both still deny use. The Run
presenter waits between unsuccessful observations and repeats only those
observations. A decision received during unavailable observation returns an
unavailable receipt; it is not queued for automatic replay. Repeating that
command returns the same receipt. A new explicit command after fresh verification
can approve the unchanged review. Its expiry, fingerprint and private custody
remain unchanged. The observation lifecycle has one small private owner module,
alongside the existing decision module; no kernel abstraction was introduced.

Unknown transaction outcomes and lost mutation acknowledgements still close the
owner permanently. Adversarial checks prevent reuse after expiry, actual
presenter retirement and changed review/history. Native HTTP binding revocation still
retires the Job credential. Signed-proof nonce, exact-Job, parent replacement,
wall-clock/monotonic, concurrent decision and controlling-owner shutdown checks
also pass. A two-thread presenter test exercises public observation/submission
and the actual Run owner, followed by one real fixture-provider invocation. This
is focused application/protocol evidence, not a fresh live browser rehearsal.

There are **77 distinct passing behavior checks**: 51 in the main SQLite,
signed-proof, real MCP-presenter and native-binding run; 24 in its PostgreSQL
counterpart; and one additional unavailable-submission case per engine. The
two-case follow-up on each engine also reran the existing observation-recovery
case after its test helper was shared. The native lock probes are separate
experiments, not additional repository test cases. Three focused architecture
checks, scoped Ruff lint/format and six affected-directory structure checks pass.

```text
.venv/bin/python -B -m unittest -v tests.integration.agents.function_tools.storage.test_review.SQLiteReviewTests tests.integration.agents.function_tools.admission.test_operation_presenter tests.integration.agents.function_tool_approval.review.test_presenter_bridge tests.integration.governance.authority.test_selected_local_shell.SQLiteSelectedShellTests.test_temporary_binding_read_failure_preserves_job_credential_but_denies_use
.venv/bin/python -B /private/tmp/branespace-prepared-review-9rh_8a0s/verify-postgres.py
.venv/bin/python -B -m unittest -v tests.integration.agents.function_tools.storage.test_review.SQLiteReviewTests.test_unavailable_submission_needs_a_new_explicit_command_after_recovery tests.integration.agents.function_tools.storage.test_review.SQLiteReviewTests.test_presenter_waits_for_fresh_observation_and_explicit_decision
.venv/bin/python -B /private/tmp/branespace-prepared-review-9rh_8a0s/decision/verify-postgres.py
PYTHONPATH=. .venv/bin/python -B /private/tmp/branespace-prepared-review-9rh_8a0s/probe-complete.py
.venv/bin/python -B /private/tmp/branespace-prepared-review-9rh_8a0s/native-postgres/verify-postgres.py
```

The initial native probe needed its repository import path supplied; that failed
launch remains in `probe-before.txt`, and `probe-native-before.txt` contains the
actual pre-correction result. Earlier 44-test results and the corrected native
probe are retained, not counted again as new coverage. The controlled-shutdown
test's observation wrapper now forwards the new internal review-observation
option. No public proof, storage port or database schema changed.

Artifact approvals remain unfinished. Their native SQLite owner probe leaves
the durable record prepared when an exclusive lock prevents both currentness
inspection and invalidation; direct refresh works after release. That does not
establish recovery of its delivery loop, which currently exits on the exception.
The prepared typed-tool workflow also still needs its combined live Shell fault
rehearsal. L04 therefore stays partial, and the index remains **53 rows /
75 cells: R9, F40, P14, O12**. Full suites, a combined fresh managed rehearsal
and release qualification did not run. Exact source snapshots, probes and
cleanup evidence are under `/private/tmp/branespace-prepared-review-9rh_8a0s`;
all three disposable PostgreSQL containers and credential files were removed.

The [following artifact slice](#two-stage-artifact-approval-observation-recovery--2026-10-11)
corrects the artifact-delivery observation failure and verifies both consent
stages through HTTP and native lock interventions. The combined live Shell
rehearsal remains outstanding.

## Active computer approval and Job credential recovery — 2026-10-11

L04 now has a fresh SQLite CLI/browser intervention **while a native computer
approval was pending**, rather than after completion. An eight-second exclusive
transaction made database reads unavailable without changing data. The same page
retained the exact command, fingerprint and expiry. After rollback, an explicit
Approve once completed the command and published the reply without a reload or
restart. The intervention did not authorize or retry an effect.

The held interval was 8.206 seconds. All 32 observations retained two inference
calls, one classifier call, one tool-model call and one tool proposal. The final
counts were four inference calls and one proposal. The browser recorded one
successful decision POST and displayed one successful tool result. Queue and
corpus-revision reads each returned one 503 during the intervention and recovered;
the checkpoint includes 178 successful queue reads, 46 scheduled-task reads,
29 result reads and 185 computer-approval reads. The optional account-catalog
503 and two spatial 403 responses remain bounded fixture observations, not proof
that P23 or the broader interactive work is complete. The command was synthetic
`printf` and the model was deterministic. Profile setup used authenticated
TestClient HTTP; scheduling, approval and final inspection used the live Shell.

That browser run used the preceding page-presenter correction. A separate native
test then exposed the corresponding Job-credential defect: a temporary parent
binding-read failure permanently retired the child credential. The SQLite
regression failed before correction. The child registry now refuses unverified
use while retaining its existing key, deadline and nonce history. Expiry, clock
rollback, explicit retirement and exact-parent replacement still retire it.
Fresh verification is required for every later use; recovery neither extends
authority nor follows a replacement parent. No adapter or durable schema changed.

Focused checks cover native SQLite and PostgreSQL binding failure/recovery,
denied callbacks during failure, actual HTTP revocation, signed decisions,
replay rejection, exact Job scope, parent replacement and monotonic deadlines.
The selected typed-tool workflow also verifies that an unavailable observation
**before preparing a review** does not prevent later fresh review, approval and
one actual fixture-provider invocation. Its approval is durably consumed.
The redundant PostgreSQL-only test that spied on `sqlite3.connect` was removed;
both implementations retain the shared positive review/execution contract.

There are 59 distinct passing behavior checks in the following commands:

```text
.venv/bin/python -B -m unittest -v tests.integration.governance.authority.test_selected_local_shell.SQLiteSelectedShellTests.test_temporary_binding_read_failure_preserves_job_credential_but_denies_use tests.integration.agents.function_tools.admission.test_operation_presenter
.venv/bin/python -B -m unittest -v tests.integration.agents.function_tools.admission.test_operation_presenter.JobToolOperationPresenterTests.test_unverified_parent_denies_proof_without_destroying_child_or_consuming_nonce tests.integration.agents.function_tools.admission.test_operation_presenter.JobToolOperationPresenterTests.test_expiry_during_unverified_parent_cannot_be_reversed_after_recovery tests.integration.agents.function_tools.admission.test_operation_presenter.JobToolOperationPresenterTests.test_unverified_read_still_detects_later_monotonic_clock_rollback
.venv/bin/python -B -m unittest -v tests.integration.agents.function_tools.storage.test_review.SQLiteReviewTests
.venv/bin/python -B /private/tmp/branespace-active-approval-srauyb0x/verify-postgres.py
```

The first command ran 22 checks: 19 passed and three new tests errored because
the mock targeted a slotted instance. Correcting those mocks to target their
class produced three passing checks in the second command; these are not three
additional distinct tests. The selected SQLite class passed 18 checks. The
disposable PostgreSQL driver passed 19 checks: the native binding regression and
the same 18 selected review cases. It used cached PostgreSQL 17 and removed its
container and temporary credential. This is focused native-adapter evidence,
not enterprise network/TLS qualification.

The adversarial pass found an important remaining boundary. A disposable SQLite
probe prepared a typed-tool review, made parent verification unavailable while
storage remained readable, and called the actual approval owner's refresh.
The owner durably invalidated the review with `presenter_unavailable`. The child
credential recovered, but the old decision stayed unusable and no tool effect
occurred. This confirms that credential recovery alone does not recover a
prepared approval. Artifact approval refresh likewise attempts invalidation
after currentness failure by source inspection; its complete outage behavior was
not exercised. These terminal states must not be silently revived. L04 remains
partial pending the prepared typed-tool/artifact failure and recovery workflows.

The [subsequent prepared-review slice](#prepared-typed-tool-review-observation-recovery--2026-10-11)
corrects the typed-owner observation failure above. Artifact delivery and the
combined live typed-tool browser intervention remain unverified.

Four focused architecture checks passed: the public tool-presenter descriptor,
browser-binding renewal/revocation, transient-loss composition, and the frozen
binding protocol. The first architecture invocation selected the wrong class for
three names; the corrected selectors passed. Ruff lint/format and the four
affected-directory structure checks pass. Full suites and release qualification
were not run. Source snapshots, exact probe output, browser observations and
cleanup evidence are retained under
`/private/tmp/branespace-active-approval-srauyb0x`. The browser, Core/Vite processes,
native fixture container and launch/database credential files were removed.
The workflow index remains **53 rows / 75 cells: R9, F40, P14, O12**.

## Result-read snapshots and scheduled SQLite recovery — 2026-10-11

L04's contention investigation found a concrete cycle in ordinary tool-result
polling. `ToolViewResultService.list` held a selected read snapshot while its view
catalog opened another session. A concurrent queue-reconciliation writer reached
COMMIT and waited for the first reader. The nested reader then waited behind that
writer, preventing the first reader from finishing. A content-free Core-child
trace captured all three participants, their native operation kinds and source
coordinates. That instrumented run retained an uncertain scheduled outcome before
the Agent model ran; it was not resumed or counted as a successful workflow.
The trace used a native connection subclass, which can alter adapter memoization,
so its timing is diagnostic rather than a performance benchmark.

A deterministic native regression established the same failure without that
tracer. Through the actual HTTP result-list endpoint, it holds the first reader,
starts an unrelated writer and confirms native pending-COMMIT contention. Before
the correction the writer failed with `ConversationStorageError` (one failing
test, 6.446 seconds). After the correction, both the read and the writer finish,
and exactly one new event is present after reopening. No timeout was increased.

Application composition now supplies runtime facts from the existing snapshot to
the view projection. That projection verifies manifests and assets without opening
storage. Captured-result content loading releases its first snapshot, then rereads
the exact capture, private authority, history and renderer together in a fresh
snapshot before disclosure. A real renderer disablement during object loading
commits and prevents HTTP content release on both adapters. These implement the
existing ADR-153/175 boundaries; no persistence contract, adapter or ADR changes.

Focused verification passed **26 distinct behavior checks**, with no skips:

```text
.venv/bin/python -B -m unittest \
  tests.integration.extensions.plugin_views.test_selected_tool_results.SQLiteToolResultTests \
  tests.integration.extensions.plugin_views.test_selected_tool_results.SQLiteCapturedToolResultTests \
  tests.integration.extensions.plugin_views.test_http_tool_results \
  tests.integration.extensions.plugin_views.test_plugin_view_catalog -v
.venv/bin/python -B /private/tmp/branespace-result-snapshot-4uq2j153/verify-postgres.py
```

The first command passed 17 checks in 39.953 seconds. The disposable PostgreSQL
driver passed `PostgreSQLToolResultTests` and `PostgreSQLCapturedToolResultTests`
from the same selected-result module: nine checks in 105.614 seconds. Coverage
includes actual worker capture, reopening, HTTP disclosure, feedback, foreign
scope/history, forged provenance, renderer revocation, atomic rollback and lost
commit acknowledgement without tool replay.

Six selected architecture checks passed in 3.892 seconds:

```text
.venv/bin/python -B -m unittest \
  tests.architecture.plugins.test_accepted_sandboxed_plugin_view_adr.ToolResultStorageBoundaryTests \
  tests.architecture.plugins.test_accepted_sandboxed_plugin_view_adr.AcceptedSandboxedPluginViewAdrTests.test_v4_retains_only_declared_successful_local_results_without_effect_authority \
  tests.architecture.plugins.test_accepted_sandboxed_plugin_view_adr.AcceptedSandboxedPluginViewAdrTests.test_v4_automatic_presentation_preserves_exact_read_and_revocation \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_plugin_lifecycle_uses_selected_core_and_keeps_private_adapter_boundaries \
  tests.architecture.repository.test_import_and_core_boundaries.ArchitectureBoundaryTests.test_runtime_observation_requires_storage_and_history_without_engine_imports \
  tests.architecture.plugins.test_runtime_activation_boundaries.ArchitectureBoundaryTests.test_runtime_loading_imports_are_confined_to_admitted_composition_paths -v
```

The corrected disposable rehearsal used a fresh SQLite home, ordinary CLI
supervisor/Core, Vite and a real browser, with no diagnostic tracer or injected
outage. Authenticated TestClient HTTP prepared the Profiles and grants; the
synthetic model proposed one native `/usr/bin/env /bin/printf` command in the
admitted Run workspace. The browser created the once-only routed schedule and
approved that exact command once. It completed with the reply visible and reads
working before any restart. At the recorded checkpoint, 258 task/queue GETs,
38 result-list GETs, 68 computer-approval GETs and the approval decision POST all
returned 200. The unrelated optional account-catalog 503 and two spatial 403s
remain recorded fixture limits, not passing coverage of L01–L03.

Normal Core restart and launch readback retained one completed occurrence and the
same completed turn and reply. Model counters remained four requests
(one classifier and three Agent requests), with one tool proposal. A preliminary
readback observer timed out because the Refresh action did not yield the expected
GET; its failure is retained. Restart evidence instead comes from actual startup
GET responses, the earlier observed turn coordinate and the Scheduled view. No
effect was resubmitted to obtain that evidence.

P21's SQLite cell is now rehearsed. L04 remains partial for temporary storage loss
while a tool approval is active: its separately held approval credential has not
been qualified by a post-completion outage or a healthy run. The checklist retains
53 rows / 75 cells: **9 rehearsed, 40 focused, 14 partial and 12 open**. This is
bounded R&D evidence, not whole-goal or release completion.

The adversarial pass checked snapshot lifetimes, authority changes during object
I/O, foreign-history rejection, capture failure and replay. Ruff lint/formatting
and the three affected directory structure checks pass. Existing wider failures
listed in the previous slice were not rerun or relabelled. Evidence, initial source
copies and native failure are under
`/private/tmp/branespace-sqlite-reader-trace-v2pbm7xc`; the corrected browser,
PostgreSQL checks and cleanup are under
`/private/tmp/branespace-result-snapshot-4uq2j153`. Owned servers, browsers,
PostgreSQL container and temporary credentials were removed. Existing development
homes, release artifacts and repository history were not reset.

## Presenter recovery after a temporary binding-read failure — 2026-10-11

L04 now has a reproduced and corrected cause of persistent task/queue failures,
without claiming the original SQLite contention trigger is solved. The shared
presenter registry treated an unsuccessful current-binding read as permanent
retirement. Its validator also returns false for unavailable storage. One such
read therefore erased the page credential; later requests stayed unavailable even
after the database recovered. The correction denies that use while retaining an
otherwise unexpired credential. Every later use still requires a fresh positive
binding check. Explicit revocation, page replacement, expiry and coordinator
disablement retain their existing denial/retirement behavior. No adapter, schema,
credential lifetime, automatic effect retry or accepted decision changed.

The causal intervention ran after one routed scheduled native `printf` action had
completed in a fresh live Shell. An owned external connection held the disposable
SQLite database exclusively for eight seconds, then rolled back without data
writes. Before the correction, a content-free Core-child trace captured native
`SQLITE_BUSY` in binding storage and subsequent presenter rejection. The latest
24 task/queue reads remained 503 after release, with the completed reply retained.
The focused native registration/renewal/recovery regression also failed before
the correction. This intervention establishes a persistence mechanism; it does
not establish which reader caused the original terminal COMMIT contention.

The corrected replay used a new home, ordinary CLI supervisor/Core and Vite, and
no diagnostic hook. It again scheduled, approved and completed one native action.
After the same eight-second outage, requests denied during unavailability
recovered on the same page: the latest 24 task/queue reads were 200 without reload
or restart. The reply remained visible and model counters stayed at four calls
(one classifier, three Agent requests), with one tool proposal. Profile/grant
preparation used authenticated TestClient HTTP; the model was synthetic. An
earlier clean run had 136 successful reads but traced only the supervisor; that
run alone was not treated as a correction or causal evidence.

Focused verification records **30 distinct passing behavior checks**:

```text
.venv/bin/python -B -m unittest \
  tests.integration.governance.authority.test_selected_local_shell.SQLiteSelectedShellTests.test_temporary_binding_read_failure_denies_without_retiring_live_presenter \
  tests.integration.governance.authority.test_web_shell_presenter_registry \
  tests.integration.governance.authority.test_local_shell_browser_binding_coordinator
.venv/bin/python -B -m unittest \
  tests.integration.governance.authority.test_web_shell_presenter_registry.WebShellPresenterRegistryIntegrationTests.test_binding_read_outage_cannot_authorize_an_approval_or_extend_expiry
.venv/bin/python -B <stage>/verify-postgres.py
```

The first command passed 26 checks before the additional approval/expiry test
was added; that added test passed separately. The disposable native PostgreSQL
driver passed the shared recovery test, uncertain-revocation check and real HTTP
registration/restart/renewal/revocation journey. No tests were skipped. The
adversarial check proves unavailable binding reads cannot invoke an approval CAS
or extend expiry; the native test proves actual revocation still denies access.

The selected architecture command, `python -B -m unittest
tests.architecture.shell.test_control_boundaries
tests.architecture.http.test_surface_hygiene`, passed 14 of 18 checks. Four failures
remain in unchanged pre-slice files: the module host's `secretRequirements` text
assertion, the Relevance permissions panel rule, the expected frontend dependency
list and a restart-route policy import. Starting hashes confirm the relevant
source and tests were already in that state. These failures are retained, not
counted as passes or silently repaired in this narrow change.

Ruff lint and both affected-directory structural checks pass. Formatting of the
new code conforms; whole-file formatting still reports one unchanged pre-slice
assertion in the presenter test. Inventory validation discovers 17,301 tests in
1,558 modules; the approved inventory exception remains exactly 1,600 lines.
Discovery is not execution. The temporary PostgreSQL container and credentials,
owned browsers and server processes were cleaned up. Exact failures, scripts,
source hashes and verification are retained under
`/private/tmp/branespace-completion-reads-c98kfcjt`.

L04 remains partial: the original contention trigger, other completion/approval
responses and live approval recovery during an outage are not established by this
post-completion intervention. Optional catalog and spatial fixture limits remain.
No full P21 restart rehearsal, combined workflow qualification or user-home reset
is claimed by this slice.

## Routed scheduled native tool browser rehearsal — 2026-10-11

P21 now has a bounded PostgreSQL browser rehearsal. Fresh SQLite and TLS
PostgreSQL homes were independently initialized through the existing test
fixtures. Actual onboarding, router installation/settings, saved function-tool
and routing Profiles, and exact grants used authenticated normal HTTP through
TestClient. Each home then ran the ordinary `branespace serve --shell-url`
supervisor and Vite Shell, with the actual first-party scheduler, router, Agent,
Ollama provider and local computer provider. PostgreSQL Core received only its
restricted runtime credential. No selected provider, classifier, grant or
presenter implementation was replaced. The model service was synthetic.

In each browser, Scheduled → New task created a once-only task against real wall
time. The router classified once. The function-tool Agent proposed the disclosed
`/usr/bin/env /bin/printf scheduled-native-tool-proof` operation in its approved
Run directory, then waited at the normal **Approve once** ceremony. The Shell
showed no recorded tool activity before approval, then one successful computer
action and the completed reply. Model counters recorded one classifier request,
three Agent requests and one tool proposal. These are bounded positive-workflow
observations, not a universal absence-of-effects proof or latency benchmark.
Function-tool token counts remained unavailable in the Shell; this rehearsal
does not close P16's broader statistics coverage.

PostgreSQL's normal Core restart and fresh Shell launch retained one completed
occurrence, the same completed turn, and its reply. Readback through the reopened
Scheduled view and conversation response agreed on those identities. Model
counts stayed unchanged. Task/queue polling remained successful; the optional
account catalog remained unavailable and spatial access correctly returned 403
for this fixture's ungranted sources. Those responses do not qualify P23 or the
remaining spatial workflow. P21's duplicate/stale/revocation negatives retain the
focused evidence in the earlier sections. Managed scheduling remains M11.

SQLite also displayed one successful action and preserved its completed turn and
reply after restart; a fresh CLI `agent-sessions turn` confirmed completion. The
browser journey is still partial: one native writer-admission diagnostic found
terminal publication at `SQLiteUnitOfWork._transaction`'s COMMIT, with about five
seconds of holder residency and a waiting writer. Task/queue and some approval
reads returned 503; task/queue errors continued until the deliberate restart.
The trace identifies a contention observation, not the complete causal explanation
for every response. L04 records the required investigation and replay. Neither
the successful reply nor restart is counted as a correction.

Retained initial fixture failures used a different grant allowance from the
browser's captured submission, then an out-of-plan working directory. Both were
refused before a computer action. Corrected runs used fresh homes, the exact
16-action/1,800-second configuration and the working directory disclosed in the
model request. Separate diagnostic probes include writer contention and an
`outcome_unknown` result; those remain failed/uncertain evidence, not passes.
An attempted extra response capture timed out because the Refresh action did not
emit the expected response; the later normal restart response supplied the actual
turn readback. A CLI read of the retained SQLite copy refused its missing
bootstrap lock; that diagnostic copy is not a tested backup/restore path.

Exact disposable drivers, browser steps, before/after counters, failure logs,
readback and source hashes are retained under
`/private/tmp/branespace-scheduled-tools-khymqz2h`. The drivers ran as
`.venv/bin/python -B <stage>/run-browser.py sqlite` and `... postgresql`, each
bounded to eight minutes of browser observation. Playwright used the named
`scheduled-tools-sqlite` and `scheduled-tools-postgresql` sessions. Before
documentation edits, all 6,254 inventoried Core files matched the starting
hashes. No Core product, test, adapter, schema, ADR or external-provider source
changed in this slice, and no automated product suite was rerun.

The bounded adversarial review withheld SQLite's promotion because a user would
still encounter failed reads, retained uncertain diagnostic outcomes, and kept
fixture setup distinct from browser configuration and whole-goal coverage.
Both owned browsers and server trees stopped. The PostgreSQL fixture dropped its
temporary namespace/role, and the exact disposable container and TLS credentials
were removed; the retained-evidence scan found no fixture operator password.
No existing development home was reset, and no release qualification ran.

## Normal routed scheduling and transport cleanup — 2026-10-11

The next P21 slice completes the first-party router → classifier → scheduled
Basic Inference worker path under normal server composition on both engines.
Fresh homes use actual onboarding. HTTP commands install, enable and activate the
router, save its classifier setting, create its exact candidate Profile and review
and authorize routing disclosure separately from the target's conversation/model
permission. The in-process development server reports the required activation
restart, which the test performs before using the router. The real registered
calendar then admits one due occurrence. One classifier request selects the exact
candidate, and one ordinary model request completes the retained turn. Duplicate
creation is rejected; restarting Core adds neither a classifier request nor an
answer request. PostgreSQL again initializes through the CLI over verified TLS
and operates with its restricted runtime credential only.

Two new cases are in the existing scheduling approval module. Its **eight tests
passed in 96.600 seconds**, including ordinary/routed execution and restart on
both engines, revocation/regrant and the existing MCP approval checks. Separate
bounded disposable probes also completed the routed journey on both engines.
Their first SQLite attempt used the wrong plugin-list response field; correcting
the harness to the actual `entries` schema fixed that probe without product
changes. The probes and committed tests reported no transport resource warning.

The prior warning was a real defect in the standalone Ollama provider. A new test
retains the actual subprocess object after a successful request, so garbage
collection cannot hide its open pipe. It failed specifically for streaming output.
The provider now joins the terminal-frame reader within the original absolute
deadline and explicitly closes stdout before returning. No request, cancellation,
retry, model-selection or database behavior changed. **24 transport checks passed
in 7.132 seconds** from the updated provider checkout, after the same selection
passed on the staged patch. Coverage includes successful output, deadlines,
callback failures, parent loss and portable Windows custody. This is POSIX runtime and
portable Windows contract evidence, not native Windows qualification.

The provider changes are limited to `branespace_ollama_http_transport.py` and
`tests/test_http_transport_process.py`; all other local edits remain intact.
Ruff/format and affected test-directory structure checks pass. The provider root
already mixes source files with its `scripts`/`tests` directories, and its unchanged
`scripts/verify.py` has 1,190 lines. These two pre-existing skill-policy violations
remain recorded; the provider repository is not claimed structurally compliant.
No entries or source-file-limit exceptions were added.

The bounded adversarial review followed activation → mount → captured settings →
permission review → occurrence claim → classification → turn execution → restart.
It checked that target authority remains independent, duplicate creation does not
classify, and the known revocation case remains zero-egress after regrant. The
transport fix preserves the deadline and failure cleanup; no database adapter
knows about another engine. No Core product code, schema or ADR changed.

P21 remains partial pending the combined real routed/tool/browser journey. The
tests use ASGI TestClient and synthetic model responses; full browser custody,
process-crash behavior and managed scheduling are not established by this slice.
Discovery now records 17,298 tests in 1,558 modules, with the inventory still at
its approved 1,600 lines. Exact commands, retained failure, native probes, scope
hashes, review and cleanup evidence are under
`/private/tmp/branespace-routing-workflow-lqn4expz`. No release qualification,
compatibility repin, public deployment or user-home reset ran.

## Normal scheduled workflow — 2026-10-11

Workflow [P21](core-storage-workflows.md#personal-core-workflows) now has a
normal-server scheduling proof on fresh SQLite and PostgreSQL homes. PostgreSQL
initializes through the actual CLI over verified TLS and then runs with its
restricted runtime credential only. Both use `create_server_app`, actual
onboarding, the registered calendar plugin, real HTTP authority/presenter
handoffs and the ordinary registered Basic Inference worker. Only the calendar
clock and loopback model responses are synthetic. HTTP uses TestClient, not a
browser or separate Core process.

Four new tests cover the same two journeys on each engine. A one-shot schedule
rejects duplicate creation, produces one completed turn and reopens with the same
occurrence/turn and no second model request. Revoking Profile authority before an
hourly task becomes due produces a failed turn, pauses the schedule and sends no
model request. Restart, regrant and advancing three more hours retain that pause
and exact failed occurrence. No automatic retry or substitute grant is introduced.

`tests.integration.agents.pending_inputs.test_scheduled_approval` passed **six
tests in 68.103 seconds**, including the existing MCP consent and routed approval
checks. The combined scheduling-store, actual calendar-plugin, mounted-router and
ADR-172 selection initially passed 49 of 50 cases. Its one error was an older
SQLite test fixture passing `None` to the now-required settings storage interface.
The fixture now supplies its selected provider explicitly, including to the
calendar planner; neither application composition nor permission checks changed.
The two calendar-plugin cases passed on their focused rerun. Across these runs,
**54 distinct behavior checks and two architecture checks passed**, with no skips.
Original failures remain retained; the inventory discovers 17,296 tests in 1,558
modules and stays at its approved 1,600 lines. Discovery is not suite execution.

The disposable rehearsal first exposed its own incorrect presenter response
expectation, an unnormalized temporary home and missing Profile permission.
Correcting those inputs made the normal workflow pass on each engine. The
permission failure had zero model calls. An initial assertion printed a synthetic
ephemeral presenter key; that process and home were destroyed and the retained
log was redacted. The committed tests never include authentication reply bodies
in assertion output.

The adversarial pass checked ordinary permission setup, revocation before due
dispatch, restart with fresh browser authority, immutable occurrence/turn identity,
duplicate creation and no retry after regrant. It also traced a `ResourceWarning`
observed on both successful executions to the unchanged Ollama plugin's streaming
transport: its normal return waits for the child but does not explicitly close
the stdout pipe. It was unresolved at this slice's closeout and is resolved by
the [subsequent transport cleanup](#normal-routed-scheduling-and-transport-cleanup--2026-10-11).
No plugin code, adapter internals or architecture
decision changed in this slice.

P21 remains **partial**: real mounted routing-to-acceptance and the composed MCP
approval path have separate focused evidence, but a combined real routed/tool
journey through normal browser startup is still missing. Managed schedules are
separately open in M11. Exact commands, diagnostic checkpoints, failures, review,
scope and cleanup records are under
`/private/tmp/branespace-scheduled-workflow-xabutlau`. No full-suite run, repin,
release qualification or user-home reset occurred.

## Fresh session admission consolidation — 2026-10-11

Workflow [L02](core-storage-workflows.md#latency-and-unresolved-interactive-behavior)
now has a bounded native improvement. PostgreSQL conversation/configuration
admission and revision-pinned preparation reads share one freshly loaded migration
package and one canonical identity/history observation within that admission's
snapshot. The revision check uses the already validated identity; schema receipts,
provider-admission chain and expected history are still checked. No admission
result survives the operation, no migration runs implicitly and no application
port, other adapter, SQL schema or architecture decision changed.

The same real standard-Agent command-owner test ran three times before and three
times after the change against an isolated native PostgreSQL container and
synthetic loopback model. Temporary instrumentation measured only the invocation.
It retained no query arguments, account material or model text. The results are
local instrumented samples, not normal browser or LAN/cloud qualification:

| Measurement | Before | After |
| --- | ---: | ---: |
| Invocation seconds, three samples | 16.753 / 16.099 / 16.103 | 15.019 / 15.069 / 15.181 |
| Median invocation seconds | 16.103 | 15.069 |
| `Connection.execute` calls, total across three samples | 27,810 | 26,604 |
| Migration-package loads, total across three samples | 7,140 | 5,934 |
| Connection openings, total across three samples | 1,233 | 1,233 |
| Canonical history inspections, total across three samples | 5,922 | 5,922 |

All six executions passed without skips. The median difference is about 6.4%;
three instrumented samples do not establish a general latency guarantee. Nested
timings overlap and cannot be summed. The large remaining number of connections
and history observations, actual browser overhead and L01/L03 remain open.

The final regression command passed **51 tests in 100.075 seconds**, without
skips: the 35-case preparation-observer module, ten native history cases and six
normal TLS PostgreSQL startup/maintenance cases. Five new behavior checks cover
changed packaged bytes or a pending migration on the next operation, canonical
provider-revision advancement after a warm read, mismatched store/revision/history,
exact writer-scope invalidation and coherent concurrent snapshots. Existing tests
also cover retained-history rejection, orphan/provenance corruption, rollback,
lost read-cleanup acknowledgements and ordinary startup with restricted credentials.

An initial 35-case run had one test expectation error: the existing foreign-store
guard raises `ConversationStorageError`, while the new test expected
`CoreStorageUnavailable`. The test now expects each exact existing boundary error;
no product validation or assertion of rejection was weakened. Its failure log is
retained. All 84 selected import, storage-governance and composition architecture
checks passed in 30.130 seconds. Ruff and affected structure checks pass.
Discovery registers 17,292 tests in 1,558 modules; it did not execute that suite,
and the inventory remains within its approved 1,600-line limit.

The bounded adversarial review traced the removed identity read to the same
canonical provenance validator retained by history inspection. It checked package
freshness, revision-chain validation, snapshot/writer ownership, restored-history
pins, read-connection cleanup and the unchanged maintenance path. No supported
finding remains in that change. This is not the final whole-goal review.

Exact commands, before/after JSON measurements, retained failure, final logs,
scope hashes, review and cleanup evidence are under
`/private/tmp/branespace-admission-read-lgxj1f1l`. No complete browser replay,
exhaustive suite, repin, public deployment or release qualification ran.

## Background response classification — 2026-10-11

A fresh personal PostgreSQL browser rehearsal completed normal password/vault
setup, model/permission onboarding, a normal Core restart and one standard Agent
reply. Temporary content-free observers ran inside the actual Core child. They
did not replace storage composition or change product source.

- The optional account-catalog request returned unavailable at the missing
  resolver guard, before catalog storage or network reads. This local Ollama
  provider declares model options but no account-catalog resolver; ADR-131 permits
  that combination and the existing client falls back to model options.
- Computer-approval polling returned `none` 23 times. Its two unavailable
  responses came from a lane that was not claimed and then a lane absent from
  the custody manager. Returning `none` for missing custody would erase the
  distinction between proven absence and unavailable observation; no such change
  was made.
- Spatial inspection returned indexing-pending 17 times, rejected a changed
  presentation coordinate, then returned HTTP 200 with an empty result. Both
  completed query executions had accepted provider responses. The previous
  spatial 503 was not reproduced or explained by this run.

The Shell displayed 38 seconds and 16 tokens. The fixture recorded exactly one
Agent completion and one separate retention call. The nine-minute diagnostic
harness deadline expired after these requests completed; its cleanup stopped
Core, and the final browser capture consequently shows reconnection. This is
partial diagnostic evidence, **not a complete integrated rehearsal pass**.

One existing native PostgreSQL standard-Agent test also passed (no skips) under
temporary timing instrumentation. Its invocation took 16.97 seconds, with 411
connection openings, 9,270 `Connection.execute` calls and 1,974 history
inspections. Nested timings overlap and must not be added. This explicit test
composition omits the browser/background workload; the sample identifies repeated
work, not a LAN/cloud latency estimate or a proven optimization. Performance,
the earlier spatial 503 and the Refresh-control observation remain open.

Evidence is in `/private/tmp/branespace-spatial-readiness-i_0ns9q4`:
`rehearsal.json`, `runtime-observations.jsonl`, `browser-final.json`,
`latency-diagnostic.json`, `current-tests.log`, `browser/result.json` and
`cleanup.json`. Owned servers, browser, schema/role, vault entries, container and
temporary TLS credentials were removed. All 6,253 baseline source/configuration
and documentation hashes matched before this documentation update. No product
implementation, public contract, test inventory or architecture decision changed.

## Agent native statistics through selected runtime — 2026-10-11

The missing-count investigation reproduced one completed standard Agent call with
valid invocation/Job/Run identifiers and no recorded usage. The service and HTTP
projection correctly disclosed one unreported call. A captured execution trace
showed that both the Agent's bound model invocation and its independent memory
retention invocation received the conversation storage port without the optional
statistics port. The reporting membrane consequently omitted statistics, as
designed for a composition that supplies no statistics repository.

Host runtime composition now retains the selected `NativeStatsRepository` beside
the existing storage port, preserves it through onboarding expansion, and supplies
it to ordinary, bound inference and embedding invocations. The business logic and
provider reporting contract remain independent of database engines. This adds no
persistence method, migration or adapter cross-dependency. Missing or failed
optional reporting still cannot fail or repeat a model operation.

A new normal PostgreSQL browser setup, including password entry through the OS
vault and first-run model/permission onboarding, completed one standard Agent
prompt. The Shell displayed **16 tokens**; the service and native read projection
agreed on 8 input, 8 output, one reported call and zero unreported calls. A normal
Core restart and browser-binding renewal retained the same store/history, completed
turn and counts. The fixture observed exactly one Agent completion and one separate
retention call. The initial setup still offered bundled SQLite without ID.

There are **110 distinct passing focused checks** across the Agent success and
statistics-failure cases on both engines, runtime expansion, native statistics,
affected embedding paths and architecture boundaries. Two initial unit failures
were outdated expected loader arguments; their corrected checks passed. The
scoped adversarial pass examined retained repository identity, foreign runtime
candidates, stale selections, optional failures and duplicate-effect prevention.
No unresolved defect was found in this reporting change; the whole-goal review
and release qualification remain unrun.

The browser still observed account-catalog and computer-approval 503 responses,
spatial-query 425/503 responses and a 48-second displayed turn duration. Earlier
diagnostics saw spatial indexing eventually settle to zero related results, so
"Calculating relevance" alone does not establish a permanent failure. The earlier
Refresh control's pointer interception also remains unresolved. These observations
need their own focused investigation.

Evidence is in `/private/tmp/branespace-token-observation-mtabn8kh`: `capture.json`,
`statistics-call-stack.log`, `statistics-focused-first.log`,
`statistics-regression.log`, `statistics-embedding-paths.log`, `rehearsal.json`,
browser before/after statistics and `browser-fixed/after-restart.png`. All owned
servers, browser, schema, runtime role, Keychain items, container and temporary TLS
credentials were removed. The renewed source audit still maps 96 contracts and
559 distinct methods for each adapter, without missing or placeholder bodies,
participant-field gaps or call-shape discrepancies. Test discovery is now 17,287
tests in 1,558 modules; the inventory remains 1,600 lines. Discovery is not execution.

## Fresh PostgreSQL Agent queue and restart — 2026-10-11

A new disposable Core completed the normal browser storage-setup form, including
password entry and owned OS-vault custody, then normal first-run model and permission
setup. The initial storage choice remained local SQLite without ID. The rehearsal
selected personal PostgreSQL with verified database TLS and used a synthetic
loopback model with locally staged plugin sources. No test provider replaced
normal startup composition.

The Shell submitted a standard Agent prompt and queued a second while the first
was running. Both completed. A normal Core restart and browser reload retained
the same store/history identity, session and two completed turn IDs. Both replies
were visible, exactly two Assistant articles remained, and the pending-prompt
region was absent. The fixture recorded exactly two Agent model completions and
two separate retention calls. This proves this queued workflow and completed
history readback; it does not prove recovery of a running or pending prompt after
a crash, managed-user execution, arbitrary tools, or the whole onboarding goal.

The rehearsal also retained unresolved observations: both turns displayed
unavailable token usage; model account-catalog and computer-approval reads returned
503; scheduled-presentation polling returned 409 when no scheduled owner existed;
and the spatial pane remained at "Calculating relevance". Displayed turn durations
were 55 and 61 seconds without a deliberate model delay. Their causes and relevance
need focused investigation. Successful replies do not dismiss these observations
or establish acceptable LAN/cloud performance.

Evidence is in `/private/tmp/branespace-fresh-agent-queue-y99bjop3`:
`rehearsal.json`, browser snapshots and redacted request timings,
`browser/before-restart.json`, `browser/after-restart.json`, `browser/result.json`
and `cleanup.json`. Temporary helper errors and the corrected visibility assertion
are recorded separately from product findings. Servers, browser, schema/roles,
owned Keychain items, exact container and temporary TLS credentials were removed.
No product source changed and no product suite or release qualification ran.

`inventory-confirmation.json` verifies that every source hash in the preceding
interface audit is unchanged: both adapters still cover 96 mapped contracts and
559 distinct methods, with no missing bodies, placeholders, participant fields
or audited call-shape discrepancies. This remains method coverage, not an overall
completion percentage.

## PostgreSQL observer connection lifetime — 2026-10-11

The existing preparation observer repeatedly reopened its native connection even
though its interface already has an explicit owner and `close()` lifecycle. It now
retains one serialized read-only connection. Every observation still opens a fresh
snapshot and validates current identity, history, provider revision and events.
It retains no observed authority result. Failure or interruption discards the
connection; only a later explicit call can reopen it. Close waits for the active
observation and permanently prevents reopening. The change is internal to the
PostgreSQL adapter; public contracts, migrations and other adapters are unchanged.

Three before/after samples of the existing real standard Agent command-owner
workflow passed on each native adapter. With the same synthetic loopback model,
the PostgreSQL invocation median fell from 23.62 to 16.08 seconds; sample ranges
were 23.16–23.92 and 16.07–16.16 seconds. SQLite comparison medians were 5.02 and
4.79 seconds. PostgreSQL connection openings within the invocation fell from
1,012 to 409, and instrumented `Connection.execute` calls from 11,053 to 9,244 in
each sample. Diagnostic query plans and call-site timings identified repeated
identity/history observations and connection setup. These measurements cover
explicit R&D composition, not complete browser onboarding, LAN/cloud latency or
production load. The remaining PostgreSQL latency gap is still open.

The final selection has **38 distinct passing checks: 35 behavior and three
architecture checks**. Thirty preparation contract/lifecycle cases include six new
native cases covering fresh observations, failed transport, interruption, lost
snapshot rollback acknowledgement, changed canonical identity and concurrent
close. Two existing Agent workflows passed three times after the change. Three
native boundary checks cover actual TLS initialization and maintenance admitting a
new artifact, restore advancing history while an old observer remains open, and
changed packaged migration resources. The scoped adversarial pass also inspected
the existing observer owners and close paths. It found no unresolved defect in
this connection-lifetime change; this is not the final whole-goal review.

Evidence is in `/private/tmp/branespace-agent-roundtrips-i0c1b3_n`:
`observer-reproduced.log`, `observer-contract-fixed.log`,
`observer-adversarial.log`, `observer-native-boundaries.log`, `architecture.log`,
`baseline-tests.log`, `after-tests.log`, and their measurement JSON files.
`comparison.json` contains the sample values and connection/call counts. Source
inventory remains 96 contracts and 559 distinct methods; test discovery records
17,285 tests in 1,558 modules and the approved 1,600-line inventory. Discovery is
not test execution. Disposable database and credential cleanup is recorded in
`cleanup.json`; no release qualification was run.

## Remote conversation controls — 2026-10-11

Remote `/new` and `/cancel` now use the channel's supplied Core storage provider.
The control admission records through the same session as conversation creation,
route replacement or turn cancellation. The commands reuse the existing private
conversation and cancellation owners; their services do not construct a database
adapter. The old conversation stays private and inspectable after replacement.
This applies ADR-170, ADR-173 and ADR-175 without adding a contract or changing a
schema. The source inventory remains 96 contracts and 559 distinct methods.

The initial native check reproduced both PostgreSQL command failures. Conversion
also exposed a caller using a turn-state method through a conversation-metadata
participant. The caller now uses the existing turn-store port; no PostgreSQL
method or SQLite-internal helper needed to be added or removed for parity.

Twenty native checks now cover successful creation/cancellation, duplicate
cancellation, busy and wrong-conversation targets, paused routes, foreign private
ownership, substituted transaction participants, rollback, lost commit
acknowledgement and response/session-close failure. PostgreSQL checks use ordinary
CLI initialization, verified TLS and the admitted runtime provider, with the
operator credential removed after initialization. Phone transport admission is a
fixture; these checks do not claim real external channel delivery or a complete
managed multi-user channel workflow.

The adversarial pass reproduced a post-commit session-close failure reported as
an unavailable `/new` command. The owner now preserves the committed result and
reports acknowledgement uncertainty without retrying. The exact failure and the
affected success/rollback cases pass after correction. Existing submission,
conversation replacement and local cancellation/settlement uncertainty regressions
also pass. The reconciled selection contains **32 distinct passing checks: 29
behavior and three architecture**. This is focused R&D across the recorded runs,
not whole-system or release qualification.

Evidence is retained in `/private/tmp/branespace-channel-controls-lqmwqedv`.
`test-outcomes.json` records exact commands, latest outcomes and retained failures;
`channel-controls-normal-startup.log` and `channel-close-fixed.log` contain the
normal-startup and final affected native checks. Earlier logs retain corrected
fixture setup, duplicate fixture destination, exception expectation and test
selector errors. `coverage-final/coverage.json` records the current source audit.
Test discovery records 17,279 tests in 1,558 modules; the approved inventory stays
at 1,600 lines. Discovery is not test execution. The exact disposable database
and temporary TLS credentials were removed after verification.

## Native identity and history reads — 2026-10-11

A fresh source audit still reports 96 mapped contracts and 559 distinct required
methods for each native adapter, with no missing bodies, placeholders, participant
fields or audited call-shape discrepancies. This does not count adapter-private
helpers or establish behavior for every variant accepted by an existing method.
It also does not include unfinished application workflows in the denominator.

Profiling the real standard Agent command-owner rehearsal identified repeated
native identity/history observations as one contributor to PostgreSQL overhead.
The PostgreSQL adapter now reads initial identity in one statement instead of two,
and initial history in one instead of three. Its validation still checks fresh
database facts and migration resources; it does not cache authority or history.
Original event payload text retains strict duplicate-key validation. Enrolled and
restored histories retain their additional canonical receipt/graph checks.
No public contract, schema, migration or other adapter changed.

The native read-count regression reproduced the old two/three-statement behavior
before the change. All 55 focused history checks then passed, including added
header corruption cases and the existing provenance, stale-history, rollback,
restore-exclusion and uncertain-acknowledgement cases. Five normal startup,
maintenance, packaged-provider and changed-migration-resource checks also passed.
Both existing SQLite and PostgreSQL standard Agent command-owner workflows pass.
Three focused architecture checks pass, for 65 distinct checks in this selection.

In one unprofiled local sample before and after the change, the PostgreSQL Agent
invocation phase took 21.97 and 21.29 seconds respectively. That is not sufficient
evidence of a stable end-to-end speedup; the broader latency issue remains open.
This synthetic-model command rehearsal uses explicit R&D provider composition.
It does not measure the complete browser workflow or LAN/cloud performance.

Evidence is retained in `/private/tmp/branespace-agent-latency-4qjtiris`:
`native-read-baseline.log`, `native-history-fixed.log`,
`native-startup-regression.log`, and `after-tests.log` retain executed commands
and outcomes; `plain-measurements.json`, `after-measurements.json` and the profile
retain the timing evidence. `coverage-final/coverage.json` records the current
contract mapping and source hashes. Test discovery records 17,259 tests in 1,558
modules; the approved inventory remains 1,600 lines. Discovery is not execution.
The exact disposable database and temporary TLS credentials were removed after
verification. This remains focused R&D, not whole-system or release qualification.

## Plugin binding inspection and lifecycle observations — 2026-10-10

The live `capability-bindings inspect` path now composes the selected Core storage
and pins its current history before loading provider registrations. The assembled
server supplies its existing storage provider to the lifecycle observation
recorder. Recording requires that provider and the captured history; it appends
through the session's event store and transaction. No adapter, persistence port,
schema or migration changed. The inventory remains 96 contracts and 559 distinct
methods. This applies ADR-016 and ADR-175 without introducing a new decision.

The initial native rehearsal reproduced two PostgreSQL failures: CLI inspection
reported a missing database, and the installed startup hook could not record its
observation. Both paths now pass after ordinary fresh CLI initialization on both
engines. Real installed hooks run in the assembled server, and each subsequent
server generation records one additional canonical observation. Inspection does
not mutate canonical events or plugin lifecycle state.

Adversarial checks cover disabled providers, history mismatch, substituted native
transaction participants, rollback after append, and a simulated lost acknowledgement
after a real commit. The last case preserves the unknown outcome and does not
retry. Observation failure stays confined to its hook delivery; HTTP inspection
remains available and excludes private adapter diagnostics. These are native
transaction checks with explicit fault injection, not a network-failure rehearsal.

The reconciled selection contains **64 distinct passing checks: 59 behavior and
five architecture**, including eight PostgreSQL checks. Evidence is retained in
`/private/tmp/branespace-runtime-storage-ook24712`: `runtime-adversarial.log`,
`runtime-failure-and-cli-regression.log` and `cli-and-boundary-final.log` retain
the exact unittest commands and results. `test-outcomes.json` reconciles the latest
outcomes with earlier failures, a corrected test selector, and a renamed CLI check.
That CLI check now asserts the existing startup requirement for an initialized
Core; the application contract was not relaxed. `coverage-final/coverage.json`
records the current mapped contracts and source hashes. Focused Ruff and eight
affected source-directory structure checks pass. Discovery records 17,258 tests
in 1,558 modules; the approved inventory remains 1,600 lines. Discovery is not
test execution. This closes these two workflows, not the remaining consumers,
managed recovery, other engines or whole-system qualification.

## Private one-shot spatial CLI storage — 2026-10-10

The live `spatial neighborhood` CLI now selects Core storage once and supplies
that provider to runtime composition, candidate reads, capability preflight and
invocation. The service requires the provider; it cannot choose an engine or open
a database from the home path. ADR-155 retains this existing v1 interface, while
ADR-173 and ADR-175 govern private ownership and coherent session composition.
This implements those accepted boundaries without adding a new architecture choice.

Both native readers apply private ownership before candidate-session limits and
retain the existing turn windows and deterministic ordering. Application reads
validate canonical message references before loading local content. The snapshot
pins principal and store history. Foreign focus, mismatched history, substituted
session participants and forged message references deny disclosure. SQLite keeps
its native projection internals; PostgreSQL owns an independent implementation.
No schema or migration changed.

Adversarial testing reproduced cached focus disclosure after ownership was lost
during ranking. Every result carrying nodes now rechecks current ownership before
returning content, including provider-failure results. The native success and
failure scenarios both pass with empty nodes and edges after authority loss.

The reconciled selection contains **66 distinct passing checks: 61 behavior and
five architecture**, including 11 PostgreSQL checks. Sixteen native spatial cases
cover fresh CLI initialization, empty and populated queries, reconstruction,
foreign ownership before the session limit, turn windows, archive exclusion,
history/participant mismatch, ownership loss and canonical message provenance.
Six existing native transaction/snapshot checks also pass. The existing spatial
HTTP, pagination, provider lifecycle and v2 unit selections pass. A disposable
standalone-plugin rehearsal passes runtime restart, HTTP and CLI with network I/O
blocked. Stale fixture callback signatures and expectations about the plugin's
current four-provider registration and aggregate-focus output were corrected;
their initial failures remain in the evidence.

Evidence is retained at `/private/tmp/branespace-spatial-storage-uu6p7l28`:
the native selections are in `adversarial-native-fixed.log` and
`focused-final.log`; corrected regression/rehearsal outcomes are in
`spatial-rehearsal-corrected.log`, `staged-provider-current-contract.log` and
`storage-snapshot-regression.log`. `test-outcomes.json` reconciles the 66 latest
outcomes and retains the command/log references. `coverage-final/coverage.json`
records the 96-contract mapping and source hashes. Focused Ruff and all 11 affected
directory structure checks pass. Test discovery records 17,241 tests in 1,558
modules; the approved inventory remains 1,600 lines. Discovery is not test execution.

The native spatial fixtures use synthetic completed-turn facts and real ranking,
CLI and persistence; they do not claim model execution. The assembled HTTP server
uses the newer Relevance path, not this legacy endpoint. Remaining v2/record
application readers, managed workflows and the whole-system rehearsal still need
their own evidence. These checks do not qualify the entire feature or release.

## Implicit plugin lifecycle storage selection — 2026-10-10

Plugin installation, enable/disable, activation, listing and preflight now use the
initialized Core selection when no provider is supplied. Removed the duplicated
SQLite Core activation path and the migration helpers' optional raw-path fallback;
those helpers require a supplied runtime provider. Plugin-private migration SQL,
its ledger and Memory generation fences retain their legitimate SQLite adapter.

A fresh TLS PostgreSQL instance passes real CLI initialization, followed by plugin
preflight, activation, OAuth registration readback, repeated activation and
disable/re-enable with only the runtime credential available. One private migration
and its Core receipt remain intact. The declared runtime artifact is staged without
execution. The initial SQLite-file checks and the incomplete runtime selection were
reproduced before correction; invalid fixture manifests and source-root setup are
also retained in the evidence.

The reconciled selection has **149 distinct passing checks: 145 behavior and four
architecture**, including 35 PostgreSQL checks. Migration checksum drift, failed
private transactions, missing/uncertain Core receipts, concurrent lifecycle changes,
registration retirement and lost publication acknowledgements retain their existing
closed outcomes. Four initially skipped standalone-plugin checks pass after supplying
the correct source root. Older HTTP fixtures now initialize the selected binding,
include the installed-plugin root and assert the existing typed startup rejection
for corrupt activation facts. No runtime admission or corruption check was weakened.

The source inventory remains **95 mapped contracts / 558 distinct methods per
adapter**. Commands, preserved failures, corrected runs and scoped review are under
`/private/tmp/current-plugin-lifecycle-stage`. Remaining legacy readers and the
other whole-goal work above are still open. This is focused R&D evidence, not a
complete fresh-environment rehearsal or release qualification.

## Recovery boundary review and current-schema rehearsal — 2026-10-10

The independent personal remote-Core recovery gap is now traced to concrete
startup, browser-authority, permission and queue boundaries, not missing native
dump commands. The [personal recovery proposal](managed-core-restore-rd.md#independent-personal-recovery-extension--review-pending-2026-10-10)
records the required selected-history composition and complete local/remote
domain capture. Its personal pairing/permission rule is awaiting owner choice;
Accepted ADRs and runtime behavior have not been changed to assume an answer.
The already approved same-deployment, new-history, retained-review and no-retry
requirements remain the basis of the proposal.

The current managed implementation passed **nine focused integration checks in
63.211 seconds** against a fresh TLS PostgreSQL instance with the current schema.
Actual native backup/replacement and captain CLI tests cover authenticated private
reads after reconfirmation, completed-turn inspection, preservation of the separate
ID namespace, permanent deletion exclusions, corrupt archives, unavailable tools,
unadmitted preparation, lost native acknowledgement and interrupted object
publication. An admitted packaged provider also reconciles from a fresh CLI
process without a native replacement utility.

Native utilities used the explicit disposable-container test transport. Identity
tokens and account data came from the synthetic protocol fixture. This does not
qualify production host utilities, real ID recovery, personal remote restoration
or the complete goal. Exact commands, bounded review and source-scope evidence are
under `/private/tmp/current-personal-restore-stage`. No product source or test
inventory changed in this review.

## Selected standard Agent work projection — 2026-10-10

PostgreSQL now includes the existing standard Agent Profiles in its work reader
and resolves their exact command-receipt/delegation link before conversation
settlement. An authenticated HTTP read shows one running item with its actual
turn, Job and Run, retains it while conversation publication is pending, and
removes it after settlement. The implementation uses native PostgreSQL queries
and its supplied session participants; no persistence interface or schema changed.

The focused selection has **55 distinct passing checks: 51 behavior and four
architecture**, including 26 PostgreSQL checks. Real standard workers run against
both adapters with a synthetic local model. Adversarial cases preserve uncertain
turns with unfinished Jobs, refuse invented linkage when an exact receipt is
missing, and verify read-only observation. Existing privacy, pagination, debugger
history and contextual attachment-intake checks also pass. The native reader
rejects command/delegation participants from another session. Initial fixture and
PostgreSQL failures are retained alongside the corrected runs.

The bounded review found no further material defect in this changed path. The
shared fixture no longer stages the same bundled artifact plugin twice. The audit
remains **95 mapped contracts / 558 distinct methods per adapter**; all 2,570
audited source hashes match. Discovery registers 17,222 tests in 1,558 modules,
without executing the whole inventory; its approved 1,600-line limit is unchanged.
Exact commands, reviewed diff and verification records are retained under
`/private/tmp/current-standard-work-stage`. This is focused R&D evidence; the
remaining-work table above still applies.

## Selected function-tool launch and operational reporting — 2026-10-10

Function-tool launch now always composes its callbacks and terminal publication
from the mounted provider's coherent session and captured history. Operational
observations and uncertain-tool inspection require supplied persistence interfaces;
their raw-connection alternatives have been removed. Concrete SQL, transaction
mechanics and legitimate plugin-private stores remain inside their adapters.

The adversarial pass found that the existing mandatory-attachment v1 Profile was
missing from selected launch/model admission and PostgreSQL turn/work validation.
Its real CLI and native-worker scenarios now pass. A forward PostgreSQL migration
adds that Profile to the existing constraints, preserving the other accepted
values and all earlier migration bytes. Fresh initialization and upgrade from
0053 produce the same catalog; the upgrade preserves canonical events and storage
identity, and a repeated migration applies nothing. Only the migration/catalog
digests in the snapshot profile changed; the archive object roster is unchanged.

The reconciled evidence has **123 distinct passing behavior/resource checks and
2 architecture checks**, with no unresolved selected failures or skips. Real worker
and MCP scenarios cover normal, contextual and OAuth execution, saved replies,
uncertain effects, operational recovery, and failed reporting without retry or
false healthy status. Initial failures and corrected reruns are retained. Models,
issuer/vault and user answers are synthetic; these cases do not qualify complete
managed workflows or browser sign-in.

Ruff, formatting, scoped whitespace, 16 affected-directory structure checks and
inventory validation pass. Discovery records 17,216 tests in 1,558 modules; it
does not execute that suite. The inventory remains at its approved 1,600-line
limit. The refreshed source audit remains **95 contracts and 558 distinct methods
per adapter**. Exact selections, failure evidence, native schema rehearsal and
scoped review are under `/private/tmp/current-operational-composition-stage`.
The remaining-work table above still applies; this is focused R&D evidence.

## Selected Relevance recovery validation — 2026-10-10

Canonical source revision, promotion validation and operational indexing resolution
now require their supplied selected storage. Removed unused application readers and
raw-connection alternatives; resolution reads the same source, Job and abandonment
interfaces within the existing owner transaction. No adapter, persistence port,
schema or Accepted decision changed. SQLite internals and plugin-private stores
remain separate responsibilities.

The focused selection has **36 distinct passing checks: 34 behavior and two
architecture**, including nine PostgreSQL scenarios. Real HTTP recovery covers
exact known-failure retry, receipt inspection without another model call, explicit
retirement preserving historical uncertainty, lost commit acknowledgement, atomic
retirement/Job rollback and foreign-history rejection. Source and observation
changes prevent stale resolution. Record-worker receipt recovery passes on both
engines. The SQLite canonical-source fixture also verifies uncommitted writer
visibility and the distinction between corpus revision and event sequence.

The new architecture check first failed on the optional connection paths and now
passes. Bounded adversarial review found no further material defect in this changed
path; current authority, exact evidence, failure revision and unknown outcomes stay
with their existing owners. Exact commands, original baseline, reviewed diff and
outcomes are retained under `/private/tmp/current-relevance-currentness-stage`.

The refreshed inventory remains 95 contracts / 558 distinct methods per adapter.
Discovery registers 17,210 tests in 1,558 modules without executing that whole suite.
Scoped Ruff, structure and whitespace checks pass, and the disposable PostgreSQL
fixture is removed after verification. Other operational observation/tool-recovery
composition and the broader goal remain open. This is focused R&D evidence.

## Selected Relevance sessions and write admission — 2026-10-10

Relevance source, projection, query and operational storage now require a selected
session. Removed their raw-connection alternatives and concrete-store construction;
planner configuration and message-image reads consume the same supplied interfaces.
The session's new `admission_transaction` contract lets each adapter prove that
contention prevented caller-body entry. Application maintenance handles that
neutral outcome; commit, rollback and external-effect uncertainty remain distinct.
This implements ADR-175's coherent-session boundary without changing a schema or
Accepted decision. Legitimate SQLite adapter and plugin-private internals remain.

The reconciled selection has **96 distinct passing checks: 94 behavior and two
architecture**, including 14 PostgreSQL scenarios. Real Local Vector workers on
both engines wait behind a held writer without dispatching an embedding, preserve
the exact Job and projection, and finish after contention clears. Lost checkpoint
acknowledgement preserves receipt recovery without repeating an embedding. Native
transaction checks cover commit, confirmed rollback, lost acknowledgements and
contention whose rollback cannot be confirmed. Selected private image and query
workflows retain ownership and canonical-source checks.

Adversarial review reproduced a classification defect on both engines: a busy
marker raised inside an already-started body could escape as pre-body deferral.
Both adapters now reject that classification; the new shared scenario passes.
One SQLite fault fixture initially used an incompatible connection proxy and was
corrected to a real SQLite connection subclass. An existing checkpoint fixture now
injects failure at the current admission entrypoint. Original failures, exact
commands, final outcomes and the scoped diff are retained under
`/private/tmp/current-relevance-session-stage`.

The refreshed audit records 95 contracts, 582 inherited slots and 558 distinct
methods per adapter, with no mapped body, participant-field or call-shape gaps.
Discovery registers 17,209 tests in 1,558 modules without executing that suite;
the approved inventory remains 1,600 lines. Scoped Ruff, structure and whitespace
checks pass. The disposable PostgreSQL fixture is removed after verification.
Remaining application composition, independent remote backup/restore, managed
workflows, ID operations, other engines and whole-system rehearsal remain open.
This is focused R&D evidence, not whole-goal or release qualification.

## Selected Relevance read composition — 2026-10-10

Source-coordinate resolution, projection snapshots, query preparation and worker
handoff now require their supplied storage owner. The duplicate raw database-reader
arguments and `RelevanceSQLiteReadSessions` bridge are removed from production
composition. Existing selected sessions provide the logical source, projection,
Job and grant interfaces. No persistence port, adapter, schema or Accepted ADR
changed; this completes a composition boundary already governed by ADR-175.

The reconciled selection has **89 distinct passing checks: 88 behavior and one
architecture**, including ten PostgreSQL scenarios. Paired real Local Vector
workflows cover message and record indexing/querying, model-upgrade vector reuse,
history rejection, incremental generations, worker restart and lost-response
receipt recovery without re-embedding. Focused SQLite regressions also cover
promotion/readiness races, source changes, grant revocation and writer ordering.
The new architecture check requires selected storage at the affected entrypoints.

Four initial failures came from older fixtures: one authorization callback still
required a removed argument, and three message-growth cases initialized only
tables rather than selected Core identity. Their corrected setups preserve the
original authority and disclosure assertions. The writer-order fixture now traces
the actual selected session instead of an unused raw-reader field. Original logs,
exact commands and final outcomes are retained under
`/private/tmp/current-relevance-readers-stage`.

The bounded adversarial review traced captured provider/history through coherent
source and projection snapshots, snapshot closure before provider callbacks, and
current authority/receipt checks. No further material finding remains in this
changed read path. Separate direct-connection compatibility branches and native
write-admission handling remain to inspect; plugin-private SQLite is independent
of Core selection and is not removed by this slice.

The method inventory remains 95 contracts / 557 distinct requirements per adapter.
Discovery records 17,193 tests in 1,558 modules without executing the whole suite;
the approved inventory remains 1,600 lines. Scoped structure, Ruff and whitespace
checks pass. The disposable PostgreSQL fixture is removed after verification.
This is focused R&D evidence, not full-system or release qualification.

## Selected historical embedding compatibility — 2026-10-10

Historical embedding compatibility now requires the supplied runtime publication.
Its captured provider and store/history cursor supply the existing preparation
reader contract. An unmounted lookup closes its own reader before inspecting
artifact bytes; a mounted lookup retains the existing generation-owned reader
and currentness checks. Text, profile-scoped and multimodal binding composition
pass the runtime explicitly. The descriptor algorithm and native queries are
unchanged, and this helper no longer imports a concrete database adapter.

The native reproduction first failed to reuse a valid historical vector space on
PostgreSQL. SQLite also accepted historical compatibility without publication
evidence. Seven scenarios now pass on each native adapter, including actual bound
execution after an artifact-only provider upgrade, absent publication, foreign
history, missing historical bytes, failed reads/cleanup and publication loss
during readback. These failures withhold compatibility and start no embedding
effect. A valid upgrade retains the exact old vector descriptor and current code.

The reconciled slice has **90 distinct passing checks: 85 behavior and five
architecture**, with no remaining failures or skips. All 12 real Local Vector
release-reuse workflows pass with disposable SQLite homes and network disabled,
including restart, semantic changes, revoked maintenance and uncertain work.
Mounted transport ownership, concurrent writes, candidate bounds and multimodal
dispatch regressions pass. The large-history fixtures now arrange their past
activations before loading the current runtime, so their 4,096-candidate assertions
exercise history limits independently of runtime invalidation overflow. Native
fault fixtures were corrected to respect frozen providers and immutable stages.

No adapter, persistence port, schema or Accepted ADR changed. The refreshed source
audit remains 95 contracts / 557 distinct methods per adapter with no mapped gaps.
Discovery records 17,192 tests in 1,558 modules; it does not execute that suite.
The approved inventory stays at 1,600 lines. Exact commands, original failures,
corrected outcomes and the bounded adversarial review are retained under
`/private/tmp/current-embedding-history-stage`. The disposable PostgreSQL container
and synthetic credentials were removed with no password in retained evidence.

This closes the historical fallback named in the preceding execution slice. It
does not qualify every Relevance workflow on PostgreSQL, the full managed
deployment, remote recovery or other engines. The remaining-work table still
applies; no full-system rehearsal or release qualification ran.

## Selected embedding execution and fact persistence — 2026-10-10

Direct embedding invocation now retains its admitted storage provider through
binding, exact grant checks, revalidation, canonical facts and optional trace
recording. Bound embedding uses the same exact authority reader. Fact writers
require runtime publication and use a coherent native session and read snapshot;
there is no implicit SQLite opener in these execution helpers. Missing publication
stops direct execution as unavailable before any provider call or durable fact.

The initial native experiments reproduced unavailable direct PostgreSQL invocation,
lost SQLite trace custody, missing-publication writes and an ordinary error after a
committed fact's session cleanup failed. Failed or missing readback and cleanup
after commit now preserve unknown outcomes. An unconfirmed started fact prevents
dispatch; an unconfirmed terminal fact withholds vectors without repeating the
provider call. The adversarial pass also reproduced and corrected missing runtime
publication being misreported as denied permission.

Ten new scenarios pass on each native adapter. The focused selection reconciles
**93 distinct passing checks: 88 behavior and five architecture**. It includes
actual direct/bound execution, revoked grants, metadata-only facts, acknowledgement
faults, mounted dispatch checkpoints and multimodal embedding. Two real standalone
Local Vector plugin workflows also pass: compatible release reuse with growth and
restart, and preserved uncertain work across a provider upgrade. Those workflows
use disposable copies and prohibit network access. Ten other release-reuse cases
were skipped in the earlier run without its explicit plugin root and were not run
in the bounded real-plugin selection.

Existing recorder and effect-ordering tests now inject acknowledgement faults only
after the relevant event append in the supplied native session. Their assertions
are retained; they no longer depend on the ordinal of unrelated startup reads.
The optional-trace contention check targets the current writer and still proves a
successful child result, no trace write and bounded lock waiting. Original failures,
exact commands, reconciled outcomes and scoped review are retained under
`/private/tmp/current-embedding-storage-stage`. The disposable PostgreSQL container
and synthetic TLS credentials were removed with no fixture password in evidence.

No adapter, migration, kernel persistence port or Accepted ADR changed. The audit
remains at 95 mapped contracts and 557 distinct required methods per adapter with
no mapped gaps. Discovery records 17,178 tests in 1,558 modules; the approved
inventory remains 1,600 lines. Historical embedding artifact compatibility still
has a concrete SQLite fallback and remains a separate integration task. Remote
recovery, composed managed workflows, ID operations, additional engines and the
complete fresh-environment rehearsal/final review remain open. No release
qualification ran.

## Selected model authority and fact persistence — 2026-10-10

Model authority readers now require supplied storage and runtime interfaces. Exact
child-grant reads use the existing coherent runtime-authority snapshot. Model fact
writers require the admitted runtime publication and use its provider and history;
missing runtime or publication cannot select or open a default database. Bound
inference, sequential model callbacks and function-tool execution supply their
current prepared runtime. Optional trace recording uses the same prepared context.

The initial experiments reproduced missing-publication fact writes, missing-provider
grant reads and an ordinary storage error after a committed fact's session cleanup
failed. The writers now preserve an unknown outcome for failed readback or cleanup
after commit, without repeating the write. Five new native checks pass on each
engine, covering actual composite model execution, missing authority inputs and
both acknowledgement failures. PostgreSQL used verified TLS and disposable runtime
credentials. The architecture check requires these inputs and rejects concrete
storage or provider-selection imports in the two persistence helpers.

The reconciled focused selection records **135 distinct passing checks: 125
behavior and ten architecture**. Twenty-one PostgreSQL function-tool variants were
skipped in the local caller regression run; the five new PostgreSQL model checks
ran separately and passed. Legacy fixtures now supply normal startup publication,
and optional-trace fault checks target the current helper. The old global
second-event-read fault was replaced by the native post-append readback cases,
which preserve legitimate startup identity reads. Original failures, exact commands,
final outcomes and scoped review are retained under
`/private/tmp/current-model-storage-stage`.

The adversarial pass checked publication absence, exact child grant handling,
effect ordering, canonical metadata-only facts and uncertainty after commit. The
disposable PostgreSQL container and synthetic TLS credentials were removed; no
fixture password remained in retained evidence. No adapter, schema, kernel port or
Accepted ADR changed. The refreshed audit still covers 95 mapped contracts and
557 distinct required methods on each adapter without mapped body, field or
call-shape gaps. Discovery records 17,157 tests in 1,558 modules, and the approved
inventory remains 1,600 lines. No full-system rehearsal or release qualification
ran; the whole-goal backlog above remains open.

## Model architecture guard reconciliation — 2026-10-10

The four previously tracked model architecture failures were reproduced and
reconciled with current Accepted decisions. The host-binding inventory now includes
existing contract validation and detached Profile/Memory preparation. The exact
provider-context inventory includes the accepted scoped channel receiver and
host-only storage/connection-validation construction inputs. No public database,
generic invoker or new provider-selection authority was introduced.

The canonical-fact guard now distinguishes read-only model-fact inspection and
ADR-168 statistics joins from a new invocation store. Both native adapters are
checked; the two existing lineage migrations may only create indexes on canonical
events. Six negative cases reject extra tables, other index targets, appended
mutations, CTE mutations and model writes outside the permitted reader. The event
content guard exempts only ADR-079's exact fixed structured-result reason
declaration, preserving all other content checks.

The focused selection records **115 distinct passing checks: 87 behavior and 28
architecture**. Five Memory tests initially could not bind a loopback fixture under
the sandbox; all five passed with local socket access. Seven PostgreSQL channel
variants were skipped because no disposable PostgreSQL fixture was supplied.
Four additional in-memory source mutations were rejected by the actual guards.
Commands, original failures, final outcomes and scoped review are retained under
`/private/tmp/current-model-boundaries-stage`.

Only architecture tests, their inventory and this progress record changed. No
runtime, database adapter, migration or Accepted ADR changed. The interface audit
still matches all 2,570 Core source files: 95 mapped contracts and 557 distinct
required methods, with no mapped body, field or call-shape gaps on either adapter.
Discovery now records 17,147 tests in 1,558 modules; the approved inventory remains
1,600 lines. No full-system rehearsal or release qualification ran. The whole-goal
backlog above remains open.

## Selected model binding and delegation inspection — 2026-10-10

The exported model binding inspector, both parent/child delegation inspectors and
terminal-event lookup now require supplied storage interfaces. Their event helpers
consume the session's event port. The inspection APIs have no concrete database or
provider-selection imports. The existing application API remains the interface;
this slice adds no model CLI, HTTP or Shell route.

Each delegation inspector reads the anchor, typed relation candidates, canonical
relation events and endpoint facts in one native snapshot. It validates canonical
relations before traversing peers, and malformed shapes cannot authorize peer
traversal. Relation type filtering precedes the bounded result limit. Terminal
lookup retains exact invocation/sequence filtering and rejects contradictory
terminal type/state pairs. Typed storage, projection-validation and uncertain
snapshot-cleanup failures produce bounded unavailable results; uncertain terminal
lookup raises a content-free read error rather than reporting absence.

Eighteen new native checks pass, nine on each engine, using facts produced by actual
composite model execution. They cover binding inspection, both provenance directions,
terminal lookup, metadata-only disclosure, concurrent writes, native result limits,
canonical substitution, malformed shapes, cleanup failures and rejection of caller
requirements before runtime/storage access. Inspection does not re-invoke either
model. Native PostgreSQL uses verified TLS and runtime-only disposable credentials.

The original PostgreSQL reproduction succeeded at model execution while all three
inspection paths reported a missing database. The adversarial pass also reproduced
an uncaught projection-validation error, now bounded by the application reader.
The concurrency test initially waited for writer commit while retaining a reader;
its corrected synchronization admits SQLite's legitimate commit blocking and still
proves a coherent view followed by visibility after commit. A pre-existing binding
fixture failed on the saved starting tree because it omitted normal Core startup
binding; it now uses the shared initialized-home fixture. Endpoint-diagnostic
fixtures now publish canonical relation events, preserving their semantic checks.

The reconciled selection records **52 passing checks: 46 behavior and six
architecture**. The original failures and corrected runs are preserved under
`/private/tmp/current-model-inspection-stage`, along with commands, test identities,
source hashes and scoped review. The disposable PostgreSQL container and synthetic
TLS credentials were removed, with no fixture password retained in evidence. The
four previously documented whole-goal architecture failures were outside this
selection; their later resolution is recorded in the reconciliation above.

Discovery records 17,146 tests in 1,558 modules and retains the approved 1,600-line
inventory; discovery is not execution. The audit remains at 95 mapped contracts and
557 distinct required methods per adapter, with no mapped body, field or call-shape
gaps. No adapter, schema, kernel persistence interface or Accepted ADR changed.
Remaining application integration, remote recovery, composed managed workflows, ID
operations, additional engines and whole-goal verification remain open. This is
focused R&D evidence.

## Selected model provenance, causality and turn-step inspection — 2026-10-10

The CLI now supplies the selected storage provider to model-provenance inspection,
model/capability causality recording and inspection, and complete turn-step
inspection. These services consume persistence interfaces. Complete turn-step
inspection uses one native snapshot for every constituent read. Message disclosure
requires canonical relation facts and a unique privately owned conversation parent;
event-anchored candidate queries apply ownership before the limit. Existing
trusted-local, content-free event inspection adds no managed inspection surface or
new authority.

Causality recording validates the exact model and capability events in one native
transaction, retains the admitted history, and uses the existing exact-participant
lookup for idempotence. Readback confirms the same history, events and canonical
relation before reporting success. Unknown transaction outcomes, unavailable
readback and session cleanup failure after commit report an unconfirmed change;
they never repeat the mutation. No adapter, schema, persistence interface or
Accepted ADR changed.

Forty-two new native checks pass: seven model-provenance, nine causality, four
turn-step and one enrolled-history scenario on each engine. They cover the real
CLI, private filtering under foreign-relation pressure, ordered result limits,
ambiguous ownership, malformed canonical facts, native concurrent writes, coherent
snapshots, rollback, lost acknowledgements and cleanup/readback failures. The real
ordinary and contextual model-turn CLI workflows also inspect their resulting
lineage in both directions on both adapters. PostgreSQL used verified TLS and
runtime-only disposable credentials.

The adversarial pass reproduced duplicate causality recording beyond the old
100-relation search window, and an ordinary error incorrectly reported after a
successful commit followed by session cleanup failure. Exact-pair lookup and
explicit commit acknowledgement correct those cases. The original PostgreSQL
workflow failure and both defect reproductions are retained. Legacy read fixtures
now expect private-scope and canonical-fact enforcement; they do not authorize
malformed or unowned message disclosure.

The reconciled selection records **146 passing checks: 93 behavior and 53
architecture**. The first affected-workflow run had a newly added fixture field
error; its corrected model workflow passed on both engines. That failed aggregate
is retained separately, and only individual checks with a final passing result are
counted. The four previously documented whole-goal architecture failures remain
open and were not part of this selection. Commands, test identities, original
failures, corrections and scoped review are named by
`/private/tmp/current-model-provenance-stage`. The disposable PostgreSQL container
and synthetic TLS credentials were removed; retained evidence has no fixture
password.

Discovery records 17,127 tests in 1,558 modules and retains the approved 1,600-line
inventory; it does not execute that suite. The source audit still reports 95 mapped
contracts and 557 distinct required methods per adapter, with no mapped body,
field or call-shape gaps. Remaining application integration, independent remote
recovery, composed managed workflows, ID operations, additional engines and the
complete fresh-environment rehearsal remain open. This is focused R&D evidence.

## Selected capability-result recording and provenance — 2026-10-10

The CLI now composes capability-result recording and its two provenance readers
with the required storage provider. Recording checks private conversation ownership
and captures the admitted history and exact trace in one snapshot. Before writing,
it rechecks those facts in the native transaction. Message membership, content
reference and capability provenance commit together; successful readback confirms
the canonical facts before the command reports success. Unconfirmed writes withhold
success and never repeat the mutation. Immutable content bytes remain outside the
database transaction; rollback may leave unreferenced bytes.

Both provenance directions use one native snapshot and validate canonical relation
facts and unique owned message parents before disclosure. The event-anchored query
applies the private ownership scope before its result limit. Existing trusted-local,
content-free trace inspection is unchanged; this adds no managed inspection surface
or broader authorization grant. Architecture checks reject concrete database or
provider-selection dependencies in the command, graph writer and readers.

Thirty new native checks pass: 14 shared capability scenarios on each engine plus
the explicitly admitted enrolled-history scenario on each. They exercise the real
CLI, private filtering under foreign-relation pressure, actor spoofing, malformed
traces, atomic rollback, lost acknowledgements, unavailable readback, trace/history
substitution, canonical projection validation and concurrent snapshot reads. Native
PostgreSQL uses verified TLS and runtime-only disposable credentials. Faults are
injected at logical session boundaries while retaining the actual native database.

The adversarial review reproduced two defects and verified their corrections: a
valid enrolled history was rejected by a check against an implicit empty history,
and uncertain read-snapshot cleanup escaped the bounded error path. Recording now
retains the admitted history, and failed cleanup withholds inspection results and
prevents a new write. An older causality fixture used an obsolete failure code; the
same failure was reproduced on the saved starting tree and the fixture now supplies
the current `provider_failed` code without weakening production validation.

The reconciled selection records **144 passing checks: 91 behavior and 53
architecture**. Existing model-turn, causality, model-provenance and turn-step
regressions are included; their passage does not qualify those entire workflows on
PostgreSQL. Exact commands, original failures, corrections and scoped evidence are
named by `/private/tmp/current-capability-message-stage`. The disposable PostgreSQL
container and synthetic TLS credentials were removed; retained evidence contains no
fixture password. The four previously documented whole-goal architecture failures
remain open and were not part of this selection.

Discovery records 17,085 tests in 1,558 modules and retains the approved 1,600-line
inventory; it does not execute that suite. The source audit reports 95 contracts and
557 distinct methods per adapter, with no mapped body, field or call-shape gaps.
No schema or Accepted ADR changed. Model provenance and causality, complete turn-step
inspection, remote recovery, composed managed workflows, ID operations, additional
engines and whole-goal verification remain open. This is focused R&D evidence.

## Selected composite model delegation — 2026-10-10

Composite delegation now receives the selected storage interfaces and captured
history from application composition. Its intent is committed and read back before
child dispatch. Parent settlement atomically writes the terminal event and its
three-party provenance relation, then confirms the committed facts and projection
before returning output. No database transaction spans a provider call. The
controller consumes storage ports; an architecture check rejects concrete storage
imports and adapter-selection dependencies.

Thirty shared native checks (15 per engine) pass on SQLite and PostgreSQL through
the actual model application service, with normal CLI initialization, synthetic
providers and runtime-only PostgreSQL credentials over verified TLS. They cover
success, denied child authority, zero/second attempts, model substitution, changed
child invocation identity, foreign captured history, existing terminal evidence,
confirmed rollback, lost commit/rollback acknowledgements and unavailable readback.
Unconfirmed intent prevents child dispatch. Uncertain parent settlement returns the
existing `outcome_unknown` service result, withholds output and appends no second
terminal or false generic provider trace. Neither provider is replayed.

The original PostgreSQL failure was reproduced. The adversarial review additionally
confirmed that the original child validator accepted a trace belonging to another
invocation; a negative control uses that preserved validator, and both corrected
native checks reject the substitution. A faulty history-test interceptor initially
intercepted leaf setup; its corrected fixture proves the intended history rejection.
Ordinary and context-bound CLI model turns also pass on both stores.

The reconciled selection records **108 passing checks: 58 behavior and 50
architecture**. Four additional architecture checks fail on both the current and
saved starting tree: binding-context consumer inventory, provider-context surface
inventory, model-invocation projection/migration scanning and content-term scanning.
Those failures remain open; they are not counted as passes. Exact commands, original
failures, the negative control, corrected runs and scoped review are named by
`/private/tmp/current-composite-model-stage`. The disposable PostgreSQL container
and synthetic TLS credentials were removed; retained evidence has no fixture password.

Discovery records 17,054 tests in 1,558 modules and retains the approved 1,600-line
inventory. Discovery does not execute that suite. The source audit still reports
95 contracts and 556 distinct methods per adapter, with no mapped body, field or
call-shape gaps. No adapter, schema, persistence interface or Accepted ADR changed.
Capability-result commands and provenance readers, remote recovery, composed managed
workflows, ID operations, further engines and whole-goal verification remain open.
This is focused R&D evidence, not whole-system or release qualification.

## Selected conversation model turns — 2026-10-10

Ordinary and context-bound conversation model turns now require the supplied Core
provider. They capture conversation history, check private ownership before model
preparation and dispatch, and retain that history through message and provenance
writes. Model start and terminal event publication now receive the runtime's
captured storage publication. No database transaction spans model execution.

Sixteen shared native checks pass on SQLite and PostgreSQL through the real CLI
and selected-store failure injection, using synthetic model providers. They cover
ordinary and context-bound success, denied grants, foreign conversations, confirmed
rollback, lost input/output commit acknowledgements, unavailable terminal reads
and duplicate canonical terminal facts. An unconfirmed input write prevents model
dispatch; an unconfirmed output write never repeats the model or reveals output.
Ambiguous or unavailable terminal evidence withholds output. Adversarial review
reproduced an escaping typed read error; the corrected path returns the bounded
unavailable-evidence result with exactly one model call.

The reconciled selection has **169 passing checks: 112 behavior and 57 architecture**,
with no unresolved selected failures or skips. Existing local fixtures explicitly
supply their SQLite provider; the missing-terminal regression targets the logical
reader. Exact runs, initial reproductions and scoped evidence are under
`/private/tmp/current-conversation-model-stage`. The disposable PostgreSQL container
and synthetic TLS credentials were removed. Discovery records 17,023 tests across
1,558 modules and retains the approved 1,600-line inventory; it does not execute
that entire suite. No persistence interface, adapter, schema or ADR changed.

Composite model delegation, capability-result commands and provenance CLI readers
still need selected-store integration. Remote recovery, composed managed workflows,
ID operations, other engines and whole-goal verification also remain open. These
focused R&D results do not qualify all model variants or a release.

## Selected conversation CLI — 2026-10-10

Text creation and append, conversation/message inspection, strict history windows,
local main-conversation selection and context preview now require the supplied
storage interfaces. The CLI composition root binds those services to its selected
provider; presentation receives application callbacks. Reads retain one snapshot
through authorization and content selection. Writes record the graph, private
ownership and session metadata in one transaction. Actor attribution cannot choose
the owner. The original CLI creation-order listing remains scoped before LIMIT;
modern session lists keep their existing update-order default.

Twenty shared native CLI and storage scenarios pass on SQLite and PostgreSQL,
including normal initialization over verified TLS, runtime-only database access,
private-data isolation, concurrent main-conversation creation, strict cursors,
confirmed rollback and a real commit followed by a lost acknowledgement. An
uncertain write reports an unconfirmed result without retrying. Canonical checks
reject ambiguous message parents and changed relation projections before content
disclosure. The adversarial pass reproduced a changed main designation selecting
another conversation; validation against its canonical event now rejects it.

The reconciled selection has **281 passing checks: 183 behavior and 98 architecture**,
with no unresolved failures or skips. Older fixtures now initialize canonical
identity and explicitly supply their SQLite provider. The architecture guard for
duplicate transcript tables now examines table declarations rather than mistaking
an existing execution-custody index for a table. No migration changed. Exact runs,
initial failures and corrected checks are under
`/private/tmp/current-conversation-cli-stage`. The disposable PostgreSQL container
and TLS credentials were removed; retained evidence contains no fixture password.

Discovery records 17,007 tests across 1,558 modules; the inventory remains within
its approved 1,600-line exception. Discovery is not execution of the whole suite.
The refreshed method audit matches all 2,569 current Core Python files and reports
95 contracts, 579 inherited slots and 556 distinct requirements per adapter with
no mapped gaps.

Legacy model-turn, capability-result and provenance commands still have concrete
SQLite helpers and need their own integration slices. Independent remote recovery,
composed managed workflows, ID operations, other engines and the fresh whole-goal
rehearsal remain open. This is focused R&D evidence, not release qualification.

## Explicit plugin settings services — 2026-10-10

Settings reads, schema resolution and replacement now require a supplied storage
interface. They neither inspect a SQLite file nor choose a provider. Onboarding
passes its retained provider into Memory settings reconciliation. Retention reads
require the runtime's captured publication. Domain-record authority selection uses
the supplied store for both its settings and permission transaction, preserving
private ownership, captured history, revision checks and atomic grant revocation.
Related relevance reads pass their supplied session through authority resolution.

The shared native settings and authority checks cover SQLite and PostgreSQL,
including ordinary CLI setup over verified TLS, concurrent settings replacement,
confirmed rollback, stale revisions, changed principals/history and a real commit
with a lost acknowledgement. Review found the HTTP surface erased the distinction
between unavailable storage and an uncertain selection. It now returns a bounded
unconfirmed result; readback proves one committed change and no automatic retry.

The reconciled selection has **231 passing checks: 192 behavior and 39 architecture**.
Older fixtures now use canonical initialization and explicit participants. A
loopback-server test blocked by the sandbox passed when rerun
with local socket permission. Evidence and exact selections are under
`/private/tmp/current-explicit-plugin-settings-stage`; the disposable PostgreSQL
container and credentials were removed. The inventory remains 16,987 tests across
1,558 modules and 1,600 lines; discovery is not execution of that entire suite.

Ruff, formatting and scoped whitespace checks pass. All changed source files stay
below 1,000 lines. All 33 affected directory checks pass after one stale, ignored
bytecode-only directory was moved to the evidence stage. No source layout changed
and no exception was added. The source audit still reports 95 mapped
contracts and 554 distinct required methods per adapter, with no mapped gaps.
This is focused R&D evidence. Remote recovery, remaining composition, managed
workflows, ID operations, other engines and whole-goal verification remain open.

## Selected plugin settings CLI — 2026-10-10

The ordinary settings list, read and replace commands now receive application
callbacks bound to the CLI root's selected Core storage. Presentation receives
no provider. Replacement receives the existing runtime-capable interface for
model selectors and authority-sensitive settings; reads use configuration
storage. Unknown transaction outcomes return an unconfirmed result without
automatic retry or disclosure of native diagnostics.

The real PostgreSQL CLI initially reported unavailable settings after successful
startup and plugin activation. The same workflow now passes on SQLite and
verified-TLS PostgreSQL using runtime credentials. Shared cases cover initial
replacement, later revisions, stale-write rejection, fresh inspection, canonical
events, manual model selectors, secret rejection, confirmed rollback and a real
commit with lost acknowledgement. Missing-home commands leave the home absent.

The focused slice records 25 distinct passing behavior checks and 39 architecture
checks. Two older catalog fixtures now initialize through the public CLI, compare
the same configured source roots and scope their execution-route check to plugin
APIs. Discovery still creates no home, and HTTP catalog inspection appends no
events. Existing browser-binding OpenAPI duplicate-operation-ID warnings were
observed; those unchanged routes were not repaired by this slice.

Exact commands, retained failures, scoped review and cleanup are under
`/private/tmp/current-selected-plugin-settings-stage`. The disposable PostgreSQL
container and credentials were removed. Discovery records 16,987 tests in 1,558
modules; it did not execute that suite. The adapter inventory remains 95 mapped
contracts and 554 distinct required methods per engine. No adapter, schema,
persistence contract or restore policy changed. Remaining legacy service callers,
recovery, composed managed workflows, ID operations, the other engines and final
whole-system verification remain open.

## Selected plugin lifecycle CLI — 2026-10-10

The ordinary plugin list, preflight, install, enable, disable and activate commands
now receive application callbacks composed with the Core storage already selected
by the CLI root. Presentation handlers receive no storage provider. Preflight and
activation receive the existing runtime-capable interface; lifecycle changes use
the narrower configuration interface. No persistence contract or adapter changed.

The original PostgreSQL CLI initialized normally but rejected plugin installation
as an uninitialized home. The same real CLI workflow now passes on SQLite and
verified-TLS PostgreSQL with runtime credentials after initialization. It checks
durable lifecycle events, explicit repeated commands, disabled activation and
inert discovery/activation. Plugin-private migrations retain their own SQLite
store and run once; they do not acquire Core's selected engine. Shared fault cases
verify complete installation rollback and a committed installation with uncertain
acknowledgement, without automatic retry or private diagnostic disclosure.

The focused slice records 36 distinct passing behavior checks and 61 architecture
checks. An initial preflight composition error was corrected and its affected
scenarios rerun. Exact commands, retained failures, review and cleanup evidence are
under `/private/tmp/current-selected-plugin-cli-stage`. The disposable PostgreSQL
container and credentials were removed. Test discovery records 16,978 IDs across
1,558 modules; it does not execute that suite. The refreshed source inventory
remains 95 mapped contracts and 554 distinct required methods per adapter.

This is focused R&D evidence. Remaining plugin-settings CLI composition, other
legacy callers, independent remote recovery, composed managed workflows, ID
operations, the other database engines and whole-goal verification remain open.

## Selected local identity administration — 2026-10-10

The ordinary `identity` CLI now receives application commands composed with the
already selected Core storage. Its presentation handler receives no database
adapter. The application service requires a supplied persistence interface and
resolves the local operator inside the same admitted transaction as its membership
change. Concrete SQLite construction and native-error handling were removed from
that service; both adapters already implement the required persistence behavior.

The original public PostgreSQL CLI failed provisioning after successful ordinary
startup. It now passes provisioning, inspection, revocation and activation using
runtime credentials, with stable private identity and canonical operator
attribution. Shared native scenarios also cover full graph rollback, a foreign
identity participant, and a committed change with lost acknowledgement and no
automatic retry. Existing managed HTTP privacy, captain-command and default
offline startup checks pass.

There are 64 distinct passing behavior checks and 39 architecture checks. Two
older SQLite fixtures were corrected: one had migrations without canonical store
initialization; another expected a native path on the neutral initialization
result. Their affected contract/lifecycle checks were rerun. The original failures,
exact commands, review and cleanup evidence are retained under
`/private/tmp/current-selected-identity-stage`. The TLS PostgreSQL container and
credentials were removed. This remains focused R&D evidence, without whole-goal or
release qualification. No persistence interface, adapter implementation or restore
policy changed. The inventory remains 95 mapped contracts / 554 methods per
adapter; test discovery records 16,972 IDs across 1,558 modules.

## Complete browser revocation for origin changes — 2026-10-10

The installed supervisor now supplies its selected browser-binding store to the
offline origin-rebind operation. That operation requires the interface and has no
implicit home-based storage selection. A real selected SQLite reproduction showed
that seventeen active bindings, admitted by the supported configurable quota,
prevented inventory and therefore origin rebind. The native validation bound now
matches registration's existing 1,024 maximum; returned pages remain bounded at
sixteen. Revocation consumes successive pages and stops on incomplete, repeated or
uncertain outcomes before origin replacement.

Shared SQLite/PostgreSQL scenarios verify all seventeen revocations, preservation
of another installation, reopening, explicit no-op repeat, corrupt active state
beyond the first page and an uncertain acknowledgement after one commit. Supervisor
checks prove exact provider composition and unchanged origin/pairing metadata when
actual selected storage is unavailable. There are 66 distinct passing behavior
checks and 39 architecture checks; one stale fixture assumption about provider
object reuse was corrected without weakening production admission. The disposable
PostgreSQL container and credentials were removed. Exact commands and evidence are
under `/private/tmp/current-browser-authority-stage`.

No browser restore policy changed. ADR-162 currently permits same-machine snapshots
to retain bindings. The owner has been asked whether a recognized new-history
restore should require fresh native pairing or preserve only bindings validated
against retained revocation history. Dependent recovery authority remains closed
pending that decision. The mapped persistence inventory remains 95 contracts and
554 methods per adapter; discovery records 16,965 tests in 1,558 modules.

## Captured statistics history — 2026-10-10

Optional native reporting now validates its captured history in the same read
snapshot or write transaction as its operation. A real-store reproduction showed
PostgreSQL accepting a late observation after anchor enrollment; that path now
rejects the write. Explicitly admitted current histories support recording,
reopening and projection rebuild on both adapters. Stale or foreign histories
cannot disclose counts or append observations, and optional reporting failure
does not retry work or propagate through the invocation recorder.

The slice has 93 distinct passing behavior checks and 41 architecture checks.
Eight new shared cases cover enrollment during deferred reporting, later history
transitions, changed store/transition coordinates and current-history round trips.
Existing optional-statistics, token-usage and callback checks remain passing. Test
fixture errors in the first run were corrected and their eight cases rerun; none
remain unresolved. Exact commands, failures, review and cleanup are recorded under
`/private/tmp/current-statistics-history-stage`. Native PostgreSQL checks used a
disposable loopback service; this slice does not claim TLS qualification.

No interface, migration, normal factory eligibility or recovery authority changed.
The mapped inventory remains 95 contracts / 554 methods per adapter. Discovery now
records 16,958 test IDs across 1,558 modules without executing that whole suite.
Personal recovery still needs an explicit browser-authority policy aligned with
ADR-162 and host composition of the external anchor and operator workflow before
admission.

## Captured session history — 2026-10-10

Native conversation/configuration sessions and retained preparation readers now
retain the admitted history through subsequent reads and transactions. The actual
selected SQLite path reproduced a late-admission defect: a session opened before
anchor enrollment could still commit afterwards. Both native implementations now
reject new work through stale sessions. SQLite preparation cursors name the current
history rather than immutable initialization history; an explicitly admitted new
history invalidates earlier cursors. Native providers that omit an explicit SQLite
identity capture and retain its initial identity at opening.

The shared native scenarios cover configuration round trips, reopening, enrollment
and transition between operations, retained readers and stale publication cursors.
There are 167 distinct passing behavior checks, including 54 native PostgreSQL
checks, plus 72 architecture checks. Two old fixtures needed correction: the
configuration HTTP fixture now initializes an actual selected Core, while malformed
event-parser fixtures explicitly isolate history admission from their deliberately
mutable event log. Production admission was not relaxed. Original failures, exact
commands, scope and review evidence are under `/private/tmp/current-session-history-stage`.
The disposable PostgreSQL process and credentials were removed.

No persistence interface or public restoration eligibility changed. The audit still
finds 95 mapped contracts and 554 required methods per adapter with no mapped gaps.
Discovery records 16,950 test IDs in 1,558 modules; discovery is not suite execution.
Personal restoration still requires host composition of external anchor authority,
remaining history-aware participants and the complete operator recovery workflow.

## SQLite canonical history prerequisite — 2026-10-10

SQLite now implements initial, enrolled and transitioned canonical history through
the existing three-method history-reader contract. Its native operator store
publishes exact receipts, branes and ownership relations in the caller's transaction;
failed publication rolls back its own receipt, and an enclosing rollback removes
the whole operation. Reconciliation returns the same committed receipt without
minting another history. Historical reads validate their event interval and cannot
cross a transition or acquire current authority from old facts.

The forward-only `0111_core_storage_history` migration adds the append-only receipt
projection. Native inspection checks the immutable initialization, anchor, graph,
receipt digest and backup provenance. Review reproduced acceptance of incorrect
operator attribution on SQLite initialization facts; the bootstrap owner now
rejects it. Out-of-range event sequences fail through the storage contract instead
of leaking a native integer-conversion error. The old migration regression's fixed
62-script roster was stale; it now verifies the actual forward set, its full ledger
and preserved representative data.

The slice has 100 distinct passing behavior checks, including 17 SQLite history
cases and 16 native PostgreSQL counterparts, plus 72 passing architecture checks.
SQLite's actual DELETE-journal read/write exclusion is exercised. Default offline
startup, local snapshot round trips and failure paths remain passing. All temporary
PostgreSQL processes and credentials were removed. Exact commands, original failures,
review and source-scope evidence are under `/private/tmp/current-sqlite-history-stage`.

This does not admit personal new-history restoration: ordinary selected revision,
maintenance and v1 local snapshot admission still reject enrolled/restored SQLite
history. The external anchor, operator recovery workflow and runtime history pin
must be composed before that profile can open. No new persistence interface was
added; the mapped inventory remains 95 contracts / 554 distinct methods per adapter.
Personal remote/packaged recovery and the whole-goal rehearsal remain open.

## Personal local-file snapshot admission — 2026-10-10

The fresh default CLI path initializes, captures, verifies, restores and reads its
offline principal successfully. The earlier snapshot fixtures bypassed selected
startup; they now use the real initializer.

Investigation reproduced two defects: capture succeeded while a supported idle
Core runtime retained its home, and a PostgreSQL home containing an unrelated
local SQLite file produced a verified snapshot that omitted the selected Core
database. Restoring that snapshot still selected the original live remote store.

The v1 format now admits only its captured bundled personal local-file profile.
Source capture owns personal maintenance exclusion through publication. Native
inspection compares the recorded revision with canonical identity and admission
facts in the captured database; a matching filename, schema and file hash do not
substitute for that proof. Inert verification reads bootstrap metadata without
loading an archive-named provider, resolving credentials or contacting a database
outside the payload. SQLite's legitimate snapshot internals remain in its adapter.

The focused result comprises 122 distinct passing checks: 83 architecture checks
and 39 behavior checks, including two native TLS PostgreSQL cases. New cases cover
the CLI round trip, live-runtime exclusion and release, failed-copy cleanup,
unsettled maintenance, foreign/unsupported/unproven bindings, read-only verification
and the misleading remote snapshot. The existing managed backup/restore workflow
also passes. The CLI's ordinary shared-runtime wrapper initially conflicted with
capture's exclusive custody; backup now owns its admission. The exact package
layout inventory also records the new admission module. Both corrections pass
their focused reruns.

No persistence interface or migration changed. The refreshed inventory remains
95 contracts / 554 distinct methods per adapter, with no mapped gaps. This repairs
the existing local snapshot boundary; it does not complete independent remote or
packaged personal recovery, add new-history recovery to personal v1 snapshots, or
qualify a release. Those workflows remain in the goal. Commands, failure evidence,
review and cleanup are retained under `/private/tmp/current-personal-snapshot-stage`.

## Managed restoration adapter boundary — 2026-10-10

Managed backup and restoration now consume the selected factory's restoration
ports. The CLI and coordinator no longer construct PostgreSQL destinations,
native tools, snapshots or writers. The adapter owns coherent capture, immutable
replacement preparation, native exclusion, atomic history/deletion-exclusion
publication and database verification. The host retains exact artifact selection,
archive/retention provenance, operator review, object custody and external
history publication. Concrete PostgreSQL internals remain in its adapter.

The native workflow run passes 24 focused cases, including the same capture,
review, replacement and recovery scenarios through bundled and separately
captured PostgreSQL implementations. Damaged archives and unavailable qualified
tools leave replacement unentered; lost acknowledgments and interrupted object
publication reconcile without replay. Deletion exclusions, completed-work reads,
private membership reconfirmation and cohosted ID-schema preservation also pass.
Three further checks pass fresh-process packaged reconciliation without a utility
path, packaged startup/maintenance and bundled managed startup. These use the
synthetic issuer and explicit Docker utility transport; they do not qualify a
production ID deployment or host utility packaging.

The common audit remains 95 mapped contracts / 554 distinct methods per adapter
with no mapped gaps. The managed restoration contracts add 11 methods, complete
in the native implementation and tracked separately. The public factory API
digest changes; old development package pins are not silently adopted.
This is a completed managed restoration slice, not whole-goal completion.
Personal stopped-node snapshots, remaining composed workflows, other engines and
the full fresh-environment/adversarial closeout remain to be verified. Exact
commands, review and source checks are under `/private/tmp/current-managed-restore-stage`.

## Managed package selection — 2026-10-10

The native package path now admits the managed model-service profile explicitly.
The package pin retains its profile alongside artifact and destination identity;
replacement cannot change it. The loader checks the profile's context and result
types. Managed CLI and native password setup pass canonical coordinates through
the selected factory before publishing initialization state. The obsolete
PostgreSQL-specific host input loader has been removed; native destination types
remain inside the adapter and the explicitly bounded restore composition.

The focused proof uses a separately captured PostgreSQL adapter, not a wrapper
around the host's implementation. It covers inert inspection/admission/catalog,
real initialization and identity provisioning, runtime-only data readback,
assembled managed HTTP metadata, service restart, drain and forward maintenance.
Native password setup uses macOS Keychain and reopens storage after removing the
operator credential. Service bootstrap separately retains its existing operator
credential requirement for namespace generation; ordinary runtime SQL stays
restricted. The native service-start test and documentation now state that
distinction explicitly.

Profile changes, mismatched factory/context types, personal initialization of a
managed package, and explicit selection of a different provider are rejected.
Adversarial review reproduced an empty explicit provider ID being treated as an
omitted option; selection now distinguishes those cases before initialization.
Package identity validation also uses the artifact loader's identifier rules.

At the end of that admission slice, packaged backup/restore remained unadmitted,
even for a PostgreSQL-labeled package. The managed restoration boundary above
subsequently supplies its adapter interface and native evidence. The private pin
format is version two; earlier development records are not migrated in this
new-instance scope. Exact commands, failures, checks and review are retained under
`/private/tmp/current-managed-package-stage`. This is R&D evidence, not release
qualification or whole-goal completion.

## Managed startup factory boundary — 2026-10-10

Managed setup, initialization, runtime/operator storage, namespace lifecycle and
maintenance now use one captured factory. Its public context contains the exact
revision, destination bytes, read-only credential resolver and admitted history.
Constructing its services neither resolves credentials nor opens storage. The
host retains bootstrap publication, external history exclusion and package
admission. Restore selections rebuild services with their current history rather
than retaining services from a departed generation.

The native PostgreSQL adapter implemented that factory. At that stage, managed
destination input and native restoration composition still used the bounded
bundled profile, and external managed package admission remained open. This was an intermediate
composition boundary, not a claim that every managed path is already replaceable.

Eighteen native checks pass, covering TLS/CLI setup, runtime-only credential use,
captain maintenance and failure recovery, OS-vault setup, restoration and strict
catalog/archive validation. Another 111 focused architecture, setup and history
checks pass. The restore scenarios use a synthetic issuer and Docker-transported
native utilities; they do not qualify an ID deployment or host utility setup.

The first restore run exposed stale packaged catalog and migration digests. Fresh
databases initialized by the saved pre-change and current source produced identical
catalogs and archive rosters; all 53 migration files were unchanged by this slice.
Only those two packaged fingerprint digests were corrected. The archive roster
and rejection of unexpected schema changes remain intact.

The refreshed inventory is 95 mapped contracts / 554 distinct methods per adapter,
with no mapped body, placeholder, field or call-shape gaps. Exact commands,
retained failures, source comparisons and review are recorded under
`/private/tmp/current-managed-factory-stage`. This is focused R&D evidence; the
whole-goal rehearsal and final adversarial review remain outstanding.

## Managed maintenance adapter boundary — 2026-10-10

Managed upgrade coordination now consumes a captured maintenance port for native
revision proof, migration resources and forward maintenance. The PostgreSQL
adapter retains its exact target revision and owns the database barrier through
DDL, the canonical admission receipt and runtime grants. Application code owns
the local intent/publication and external history exclusion. The coordinator no
longer imports native database mechanics or receives a native migration session.
This implements ADR-174/175's existing ownership; it changes no schema, lifecycle,
authority or engine eligibility.

Six focused real TLS/CLI scenarios pass: initialization with independent captain
and runtime access, explicit drain, forward upgrade, lost binding publication,
interrupted DDL and stale admission. A new fault inside runtime-grant settlement
also proves that another maintenance runner cannot enter the live native barrier,
failed grants leave recovery closed, and explicit recovery settles the existing
canonical receipt once. Focused external-history checks deny native maintenance
after anchor closure and retain exclusion throughout an admitted operation.

At the end of this maintenance slice, managed startup/namespace/restoration
factory composition and external managed package admission remained open. Its
common persistence inventory was
95 contracts / 553 distinct methods per adapter; the separate managed maintenance
port has three methods. This is R&D evidence, not whole-goal qualification. Exact
commands, the initial test-selector typo, corrected results, diff and review are
retained under `/private/tmp/current-managed-maintenance-stage`.

## Native setup for packaged adapters — 2026-10-10

The catalog, setup HTTP boundary and Shell now select a provider ID and artifact
digest. Two adapters for the same engine remain distinct. Bounded inert package
metadata describes non-secret text/integer fields; the adapter owns field meanings,
destination validation and credential probing. The host owns references, password
entry, OS-vault custody, uncertainty and recovery. Packages without form metadata
remain available through the CLI. No persistence method or SQL schema changed;
the mapped inventory remains **95 contracts / 553 distinct methods per adapter**.

A separately packaged full SQLite adapter completed actual CLI admission and a
Chrome / Vite / native Core setup rehearsal: explicit setup launch, selection,
review, Create and Continue. Durable readback confirmed the exact artifact and
local principal; Continue started normal Core. The separate Vite topology prints
a new trusted Shell launch link for the user to follow. Its setup page now says
so without promising automatic browser navigation.

Packaged PostgreSQL completed real TLS setup, failed-credential cleanup, correct
initialization, reopening and Continue through authorized setup HTTP. That test
uses a controlled vault seam. A separate actual macOS Keychain/TLS workflow passes
the shared native credential path and reopening without injected passwords.

The adversarial pass covered stale selection, package replacement during pending
setup, malformed field metadata, fresh-process artifact damage, lost credential
and database acknowledgements, native authority retirement and catalog refresh.
It corrected a blank-home catalog lock race and prevented retained intents from
displaying metadata from a replacement artifact. A damaged-artifact test initially
expected a running process to discard its immutable captured bytes; the corrected
test exercises the required fresh-process revalidation boundary instead.

Reconciled evidence has **59 passing backend behavior checks, 78 architecture
checks and 55 frontend checks**, with no skipped or unresolved current cases.
Three loopback-listener checks first hit sandbox restrictions, then passed with
the required native execution permission. TypeScript, Ruff, formatting, scoped
whitespace/links and 16 affected-directory structure checks pass. Discovery records
16,896 tests in 1,558 modules; the approved inventory remains 1,600 lines. Discovery
is not suite execution. Exact commands, failures, corrected runs, scope snapshots
and review are under `/private/tmp/current-storage-onboarding-stage`.

Task-owned servers, container, test homes/packages, vault entries and private TLS
material were cleaned up. No user development home was reset, release qualified,
public service deployed, dependent repository repinned or commit created. Managed
package admission, composed identity/private-data/recovery workflows, ID operations,
additional engines and whole-goal rehearsal/final review remain outstanding.

## Combined onboarding R&D — 2026-10-10

A fresh native Keychain / TLS PostgreSQL / normal CLI / Vite rehearsal reached
model and plugin setup, explicit permissions, and one standard Agent turn using
a synthetic local model. It exposed two concrete gaps despite complete method
presence: onboarding omitted the existing required artifact contract, and the
PostgreSQL queue reader rejected a standard Agent turn profile.

Onboarding now requires the source-only artifact contract before configuration
changes. The PostgreSQL reader uses the kernel's declared recorded profile sets;
private ownership, history, canonical-turn and new-start checks remain in place.
Neither adapter imports the other. No persistence port, SQL or schema changed.
The current source inventory remains 95 contracts and 553 distinct methods per
adapter with no mapped body, field or signature gaps.

Reconciled focused evidence contains **69 passing behavior checks and 47 passing
architecture checks**, with no skips. Two additional architecture checks still
fail on version assertions already inconsistent in unchanged `HEAD`: conversations
expects 0.2.5 while its manifest is 0.2.6, and models expects 0.1.6 while its
manifest is 0.1.7. They are not counted as passing. One initial command named a
nonexistent test module; that loader error is excluded from the valid case count.
The source-only artifact boundary and the import/package checks pass.

The final browser attempt completed the wizard after explicit permission
refreshes, submitted one Agent prompt, and produced one completed turn. Normal
service readback before and after Core restart preserved the exact store/history/
initialization identity and completed turn. The fixture recorded one actual Agent
completion and one retention inference; its preseeded counters are not model calls.
The browser reload encountered fixture cleanup at the nine-minute rehearsal limit,
so combined-workflow browser reattachment remains unverified.

This is **not a clean integrated onboarding pass**. Initial permission inspection
and later profile/indexing refreshes can exceed their UI deadlines; explicit read
refreshes or browser reload recovered. One quiet profile review measured about
three seconds for profile listing followed by two seconds for authority inspection.
These observations do not establish the latency's cause. Investigate that path
before another full rehearsal. A refresh control was also obscured in the smaller
test viewport; no unrelated Shell layout was changed.

Ruff, formatting, whitespace and the seven affected-directory structure checks
pass. Inventory discovery records 16,873 tests in 1,558 modules, still 1,600 lines;
discovery is not suite execution. Exact selections, failures, corrected reruns,
browser evidence and the bounded causal/adversarial review are under the directory
named by `/private/tmp/current-combined-onboarding-stage`. No release qualification
or user-home reset was performed. The whole-goal review remains outstanding.

## Onboarding read latency R&D — 2026-10-10

The native admission path reread packaged PostgreSQL migration resources three
times within one check. It now shares one freshly loaded immutable tuple among
that check's identity, schema-history and provider-admission validation. The
conversation readiness check uses the same bounded reuse. Nothing is retained
between checks, and database/history observations still execute. No persistence
port, SQL migration, schema, UI timeout or other adapter changed.

A fresh normal CLI/TLS PostgreSQL/assembled HTTP workload ran five concurrent
catalog/onboarding/maintenance reads followed by the selected Profile's authority
inspection. Three unprofiled repetitions before the change took 5.07–5.33 seconds;
the same three repetitions afterward took 4.10–4.29 seconds. All 18 requests in
each variant returned 200 and the selected Agent remained available. These are
local disposable measurements with a synthetic model, not LAN/cloud performance
qualification or proof that the complete browser onboarding timeout is resolved.

Twenty focused migration, startup, recovery and onboarding checks and 70
architecture checks pass. The new native test first reproduced three resource
loads, then verified one load and rejection of changed resource bytes on the next
call. An existing future-schema test patched a helper alias that the new shared
snapshot no longer called; it now supplies a real copied migration package with
an additional script. Both readiness and initialization reject that package
without changing durable state. The initial failure remains in the evidence.

The bounded adversarial review checked resource freshness, live canonical database
evidence, interrupted initialization/maintenance, stale provider rejection and
the absence of implicit migration. Ruff, formatting and five affected structure
roots pass. Inventory discovery records 16,874 tests / 1,558 modules, with the
approved inventory still 1,600 lines. The refreshed contract audit remains 95
mapped interfaces / 553 distinct required methods per adapter, with no mapped
body, participant-field or signature gap.

Exact commands, before/after measurements, failures, corrected checks and the
scoped diff are under the directory named by
`/private/tmp/current-onboarding-latency-stage`. The full browser workflow, known
separate source-catalog version assertions, and whole-goal review remain open;
no exhaustive suite or release qualification ran.

## Shell catalog sharing R&D — 2026-10-10

The next actual browser rehearsal reproduced the permission-review timeout after
the native admission optimization. Agent views, Settings and the indexing monitor
started three equivalent sequential Profile catalog requests together. Their
responses took 6.29, 7.73 and 8.66 seconds, exceeding the wizard's existing
eight-second budget before its authority inspection could finish.

The trusted Shell session now supplies the same bounded in-flight sequential
catalog read to those consumers. Each caller retains independent cancellation;
completed responses are not cached. Commands detach earlier reads so subsequent
inspection starts fresh, including after a rejected command. Session retirement
cancels every retained read, including detached ones, and a new command-side
read checks absolute expiry even when its timer has not run. Other sessions do
not share requests. Existing response parsing, byte limits and UI deadlines stay
unchanged. The basic catalog has different existing consumer validation/bounds
and is not merged by this change. No database adapter or persistence port changed.

The fresh macOS Keychain / TLS PostgreSQL / normal CLI / Vite browser rehearsal
then completed storage setup, model/plugin configuration, initial permission
review, explicit grants and the wizard without a manual permission refresh.
Its initial sequential catalog request count fell from three to one, taking
4.24 seconds. One submitted Agent prompt produced one completed reply, and normal
service readback preserved the exact store/history/initialization identity and
completed turn across a normal Core restart. The paired browser reattached and
displayed that same reply without another launch grant.

**This is still not a clean integrated workflow pass.** The restart screenshot
shows `Run profiles unavailable` in the composer despite the retained reply.
The Agent took 57 seconds in this local synthetic-model rehearsal and the Shell
showed unavailable token usage. Its 45-second observation wait expired; continued
observation found the same completed run, without resubmission. Repeated scheduled
presentation 409 responses, account-catalog 503 responses and Spatial 425/503
responses were retained for classification. The next concrete defect is cold-start
catalog usability. The fixture's completion flag proves its bounded reply and
identity checks, not that the composer is ready after restart.

The seven-file focused frontend selection has **140 passing checks and one
failing Spatial record-lane expectation**. That failure also reproduces with the
unchanged pre-slice source; it is not counted as passing. Eight new checks cover
shared requests, cancellation, command freshness, separate sessions, retirement
and delayed expiry timers. The four-module Shell architecture selection has
23 passes and three failures; all three also reproduce with the exact pre-slice
source (module-credential placement, permission-control scanning and the expected
dependency list). These failures remain open. TypeScript checking, scoped
whitespace and all three affected source/documentation structure checks pass.
A rehearsal helper initially selected Semantic indexing
as a button instead of its actual tab role; correcting that selector continued
from the already-authorized route without repeating its grant.

The bounded adversarial review checked retained-reader cancellation, command
overlap/failure, authority isolation and existing transport/validation boundaries;
the browser's post-restart composer failure remains an explicit rejection of
whole-workflow readiness. The source audit remains 95 mapped contracts / 553
distinct required methods per adapter; its audited Python files are unchanged.
No backend test inventory, schema, plugin package or release evidence changed.

Exact selections, baseline failures, corrected reruns, source diff, browser
evidence and cleanup are under the directory named by
`/private/tmp/current-catalog-coalescing-stage`. Task-owned servers, browser,
database container, roles, OS-vault entries and fixture private keys were removed.

## Restart investigation R&D — 2026-10-10

The interface audit was rechecked against all 2,553 current Python files; their
hashes still match, with 95 mapped contracts and 553 distinct method requirements.
No adapter or application implementation changed during this investigation.

The same six-request HTTP workload completed in 3.05–3.27 seconds with disposable
environment credentials and 3.34–3.54 seconds with owned native Keychain credentials,
including after reopening Core. Each variant ran four concurrent-read cycles.
Neither reproduced the previous browser timeout. A fresh normal CLI/Vite/browser
rehearsal completed onboarding and one synthetic Agent reply; its paired restart
preserved the exact store/history identity and turn and displayed a usable composer.
The earlier failure remains unresolved: an unchanged-source successful repetition
does not establish a fix. The prompt again exceeded the helper's 45-second wait;
continued observation found the same completed run without resubmission.

This rehearsal retained post-restart request timings. Some catalog requests spent
1–3 seconds before transmission; the successful sequential catalog read took
5.74 seconds overall. Two other sequential catalog requests were aborted without
a recorded network start. The trace also retains an aborted session stream, an
account-catalog 503 and a Spatial query 429. These observations narrow further
investigation to the actual page workload and scheduling as well as backend cost;
they do not establish a single cause or a clean whole-workflow pass.

Measurements and cleanup records are under the directories named by
`/private/tmp/current-cold-catalog-stage` and
`/private/tmp/current-cold-browser-stage`. Both fixtures' roles, namespaces,
vault items and homes, the browser, servers, TLS container and private keys were
removed. No exhaustive suite or release qualification ran.
Whole-goal review and release qualification remain outstanding.

## Deferred Settings initialization R&D — 2026-10-10

The browser trace identified queries from Settings panels that had never been
opened. Their tab containers previously mounted every child immediately, even
while Settings was closed. Each panel now creates its contents on first visible
selection and retains them afterward. The menu's inventory owner still loads;
switching tabs or closing Settings preserves existing panel state. No persistence
port, database adapter, authority contract, catalog cache or deadline changed.

A focused regression first reproduced a Profile read while Settings was closed.
The corrected selection has 134 passing frontend checks, including first-use
bindings, retained drafts, authority changes, direct navigation and runtime
recovery. Existing tests now open the relevant panel before inspecting it rather
than depending on hidden eager initialization. Ten restart/display architecture
checks, TypeScript, scoped whitespace and the affected directory's structural
check pass. The directory retains 15 entries; its largest source file is 974 lines.

A fresh native Keychain/TLS PostgreSQL/normal CLI/Vite rehearsal completed the
wizard and one synthetic Agent reply without a manual permission refresh. Three
normal Core restarts retained the exact store/history identity, completed turn
and usable paired composer. Sequential catalog responses took 4.71–6.03 seconds
within the unchanged eight-second deadline. The unopened Settings connection,
registry, data-authority, embedding-catalog and browser-management reads were
absent. Opening Profiles afterward loaded both saved profiles; its unsaved search
text survived close/reopen, with settled browser screenshots inspected.

This verifies the deferred-initialization behavior and those three local restart
samples, not LAN/cloud latency or whole-goal readiness. Each restart still issued
two sequential catalog requests. The synthetic Agent took 61 seconds and displayed
unavailable token usage; the retained traces also contain typed account-catalog
503 and Spatial retry/rate responses. Those observations and the previously
recorded separate regressions remain outside this slice's passing evidence.
The initial 45-second prompt observation expired; continued observation found the
same completed turn without another submission.

The bounded adversarial pass checked hidden first requests, fresh bindings on
first opening, retained state and current props after hiding, dialog navigation,
and runtime-recovery ownership. Exact commands, initial failures, corrected
checks, source diff and browser evidence are under the directory named by
`/private/tmp/current-lazy-settings-stage`. The task-owned browser, servers,
database objects, vault items, home, TLS container and private keys were removed.
No exhaustive suite or release qualification ran; the whole-goal review is open.

## Infrastructure factory boundary R&D — 2026-10-10

The bundled personal adapters now implement the same public infrastructure factory
contract at `branespace.plugin_api.infrastructure.core_storage_v1`. The host
captures the admitted revision, exact local path or verified non-secret destination
bytes, and credential-read interface. Factories receive no bootstrap binding,
home-discovery operation or host selection-file reader. They construct the
existing persistence, initialization and maintenance ports without opening a
database or resolving credentials during composition.

Both concrete factories now live inside their adapters. PostgreSQL's destination
value and connection composition moved with its implementation; reading the
operator's private setup file remains a host responsibility. SQLite initialization
uses the supplied physical path. Its legitimate native types, queries and schema
remain concrete. The bounded ADR-175 clarification and decision spine retain
host admission, credential ownership and maintenance authority.

Focused evidence contains **55 passing behavior checks and 42 passing architecture
checks**. A fresh-process proof blocks all app/bootstrap/surface imports, composes
the public factory, initializes the explicitly supplied SQLite path, reads its
canonical initialization event and reopens it without credentials. Twelve native
TLS PostgreSQL personal checks pass normal CLI initialization, server restart,
runtime-only credentials, changed-target rejection, interrupted publication,
maintenance and foundation onboarding. Three native managed checks preserve
credential probing, captain initialization and destination-digest enforcement.

The initial broader selection passed 77 checks and failed the existing ADR length
limit. Condensing redundant rationale retained its rules and restored the limit;
the final 38-check governance selection passes. Four additional import-boundary
checks pass. Ruff, formatting, scoped whitespace and affected structural checks
pass. Test inventory discovery validates 16,877 tests in 1,558 modules; it remains
1,600 lines under the existing inventory-only exception. Discovery did not execute
the entire suite. The refreshed method audit still maps 95 contracts and 553
distinct requirements per adapter, without mapped body, field or signature gaps.

The scoped adversarial pass examined private host dependencies, exact target
capture, credential-read timing, restart authority, immutable initialization and
explicit forward maintenance. No additional material finding remains in this
delta. The test container and private fixture credentials were removed. Commands,
initial failures, source diff and native evidence are under the directory named by
`/private/tmp/current-storage-factory-stage`.

This completes the personal factory boundary, not external package admission.
Startup still admits the two bundled providers. Installing and verifying external
infrastructure artifacts, loading their exact compatible factory and selecting
them through setup remain required work, alongside the managed and other-engine
work above. No external package, new engine, release or whole goal was qualified.

## Packaged adapter resources R&D — 2026-10-10

A separately captured copy of the complete SQLite adapter reproduced a loader
failure: its factory imported, but `importlib.resources` could not resolve the
package's migration files. The private snapshot loader now supplies read-only
resource traversal over the same verified captured bytes as its Python code.
Logical package resolution belongs to that snapshot; ordinary host module names
and global resource functions stay unchanged. Explicit Python packages remain
required. No adapter implementation, schema or persistence interface changed.

The real packaged factory now initializes an exact destination, retains a
canonical fact, loads a changed artifact, applies one explicit forward migration,
reopens with the new selection and rejects the old selection. Its operations run
after the import scope exits. This is a factory proof, not native installation,
startup admission or normal feature-plugin activation of an external package.

**51 focused behavior checks and 12 architecture checks pass**, with no skips.
Four new resource checks cover import forms and anchors, retained bytes, omitted
files, fresh rejection after artifact tampering, concurrent packages with
colliding names, host-name preservation and read-only traversal. Eleven older
import-isolation fixtures failed against both the old and new loader because
they created raw databases without startup bindings. They now use normal Core
initialization and pass their existing assertions. Original failures are retained.

The bounded review examined captured-byte provenance, resource lifetime,
concurrency, namespace ownership, maintenance and normal feature-loading
regression. No additional material finding remains within this delta. Ruff,
formatting, whitespace and six affected structure roots pass. Inventory discovery
records 16,882 tests in 1,558 modules; the approved inventory remains 1,600 lines.
The refreshed source audit remains 95 mapped contracts and 553 distinct required
methods per adapter, with no mapped body, field or call-shape gaps.

Exact commands, package probes, failures, corrected reruns, source hashes and
review evidence are under the directory named by
`/private/tmp/current-storage-package-stage`. External provider admission and
native selection are still required, along with the other remaining work above.
No new engine, release qualification or whole-goal review was completed.

## Native infrastructure package admission R&D — 2026-10-10

Personal Core now inspects, explicitly admits and selects separately packaged
storage through its normal native CLI. A reviewed artifact digest, exact host API
digest and installed dependency versions precede code loading. Private bootstrap
pins remain outside Core's database; inspection does not execute candidate code.
Selection passes the existing factory contract to the admitted implementation.
The [package guide](core-storage-packages-rd.md) documents this bounded workflow.

Full copies of both native adapters, including their own migration resources,
pass CLI initialization, fresh-process reopening and explicit forward maintenance.
The packaged PostgreSQL scenario uses a real disposable TLS database, preserves
the principal and a canonical fact, and performs authenticated assembled HTTP
readback before and after maintenance with only runtime credentials. SQLite's
package proof preserves its canonical fact and rejects its retired revision.
No adapter imports or observes another engine.

The first TLS selection exposed a real regression: generic coordinate loading
stopped inserting PostgreSQL's optional schema default. PostgreSQL now validates
the canonical supplied object and resolves its own default. Unknown fields,
invalid versions, duplicate keys and noncanonical bytes remain rejected. A second
run hit a source-copy race with a concurrent architecture test's temporary file;
the final sequential run passes all 13 native PostgreSQL scenarios against stable
Core source. Both original failures are retained.

Reconciled evidence contains **62 distinct passing behavior checks and 46 passing
architecture checks**, with no skipped cases in those selections. Adversarial
checks cover stale API/dependencies, wrong digests, private imports, stage
tampering, active runtime exclusion, changed destination contracts, unresolved
maintenance targets and rejection of invalid coordinates before persistence.
The bounded review found no additional material issue in this slice.

Ruff, formatting, scoped whitespace, documentation links and seven affected
structure roots pass. Inventory discovery records 16,891 tests in 1,558 modules;
the approved inventory remains 1,600 lines. The refreshed method audit still has
95 mapped contracts and 553 distinct requirements, with no mapped method, field
or call-shape gaps. Discovery and source coverage do not prove whole-goal behavior.

Exact commands, failure evidence, source hashes, scoped diff and review are under
the directory named by `/private/tmp/current-provider-admission-stage`. External
package selection in the setup UI, managed package admission, other engines and
the remaining whole-goal work above are still open. No release qualification or
user-home reset ran.

## Previous independent PostgreSQL setup evidence

Native database setup now offers bundled personal SQLite, personal PostgreSQL and
the separate managed PostgreSQL profile. Engine and deployment mode are explicit
coordinates; a personal PostgreSQL choice retains the existing personal profile.
Prepared intents and recovery views report the engine from the exact binding.
The normal onboarding wizard no longer describes all personal storage as SQLite.

Password entry reuses recoverable owned OS-vault custody. The selected initializer,
readiness and maintenance keep the setup owner's exact credential resolver. TLS
probing precedes adoption; destination substitution rejects before publication.
Lost password/database acknowledgements retain exact recovery state without
repeating uncertain writes or discarding adopted credentials. Continue admits a
ready personal Core on either engine; managed setup retains its separate service
and rejects personal Continue.

Focused checks pass: **99 backend behavior checks, 39 architecture checks and 79
Shell checks**, plus TypeScript, Ruff, formatting and scoped structure checks.
The 137-test backend/architecture selection passed in 278.66 seconds; the final
nine-case shared setup selection passed in 11.81 seconds. Shell tests passed in
2.54 seconds. The inventory contains 16,869 tests in 1,558 modules and is exactly
1,600 lines within the owner-approved exception; inventory discovery is not a
full-suite run.

A real browser rehearsal used normal CLI/Vite entrypoints, fresh TLS PostgreSQL,
actual macOS Keychain password saves, normal Shell pairing and restart reattachment.
Readback confirmed the same canonical local principal and selected binding after
restart. Task-owned servers, namespace and credential items were cleaned up. The
first one-time grant expired during harness preparation; a fresh explicit native
launch was required. Exact-home enforcement also rejected a noncanonical test
fixture path, which was corrected without weakening production matching.

The bounded causal/adversarial review covered selection substitution, wrong-home
credentials, missing TLS trust, uncertain vault/database outcomes, identity-preserving
maintenance and managed/personal separation. It found and corrected the later
onboarding screen's misleading SQLite label. It is a slice review, not the final
whole-goal review. No native adapter SQL, schema or persistence contract changed;
the preceding 95-contract / 553-method inventory remains applicable.

This proves database setup and normal Shell handoff, not complete model/plugin
onboarding or an installed release. The browser fixture supplied no feature-plugin
roots and accurately displayed their absence. Startup adapter packaging, combined
onboarding, full managed/ID operations, other engines and whole-system rehearsal
remain outstanding. Evidence and exact commands live under the directory named by
`/private/tmp/current-personal-pg-setup-stage`.

## Previous independent PostgreSQL startup evidence

The normal composition root now admits the same personal Core profile on SQLite
or PostgreSQL and supplies bound instances of the existing persistence ports.
Native factories retain each adapter's legitimate concrete types and destination
handling. Foundation and execution admission follows the logical profile rather
than a concrete engine ID. The node CLI has no concrete database imports; `doctor`
and `serve` report and validate the selected provider.

A private destination seals PostgreSQL coordinates, TLS trust and separate runtime
and operator credential references. Explicit initialization creates the canonical
namespace, provisions bounded runtime grants and creates the offline principal
before publishing readiness. Ordinary startup and the full assembled server work
with the operator credential unavailable. Forward maintenance uses the selected
native migration/receipt mechanics under personal home exclusion; both the public
and native personal entrypoints reject managed namespaces. The managed captain,
explicit drain and namespace barrier remain separate.

Reconciled focused evidence contains **100 behavior checks and 39 architecture
checks**, with no unresolved failures, skips or recorded in-run source changes.
The final affected CLI/fixture selection passed 29 checks in 19.44 seconds. Tests
include the public CLI's real HTTP server startup and confirmed shutdown, normal
selected foundation onboarding through the assembled HTTP surface, restart,
private identity continuity, interrupted initialization and forward migration,
retained-session rejection, destination substitution, privileged runtime roles,
and managed maintenance regression. SQLite's offline default remains covered.

The review removed the redundant SQLite-specific CLI preflight and corrected an
explicitly blank engine being mistaken for an omitted choice. A reproduced stale
initialization observation now requires the requested selection to match the final
binding; competing publication cannot satisfy a different engine request. Its four
focused race/default/selection checks passed in 17.04 seconds. Architecture checks
now forbid concrete database imports in node CLI presentation. Runtime grant
validation also rejects table truncation authority; the ledger's existing native
truncate trigger remains intact. An expired old TLS fixture was replaced with an
isolated fresh one. Stale test expectations and fixtures were corrected and rerun,
with their original failures retained. No engine-comparison driver spy was added.

This uses real TLS PostgreSQL, native migrations, CLI subprocesses and Core server
composition. The foundation test uses a disposable model-provider HTTP fixture
and supplied local HTTP authority; the public-server test confirms unauthenticated
requests are refused. It is not a live-model, browser UI, managed multi-user or
whole-system qualification. Independent PostgreSQL selection/password entry in
Web setup, broader managed workflows, ID operations, other engines and the final
integrated rehearsal remain outstanding.

The refreshed map remains **95 contracts / 553 distinct required methods** per
adapter, with no mapped body, participant-field or call-shape gaps. Discovery now
records 16,860 tests in 1,557 modules, without executing the full suite. Its inventory
remains 1,599 lines within the approved exception. Scoped diffs, exact commands,
source hashes, failure reconciliation and the causal/adversarial review are under
the directory named by `/private/tmp/current-personal-pg-startup-stage`.

## Previous personal notification and work-visibility evidence

Notification producers now require their supplied Core storage interface. They
have no home-path argument, driver import, provider selection or database-opening
fallback. Agent completion, index completion and mounted lifecycle callbacks use
that boundary. A callback without supplied storage receives no publisher.

Both adapters now require the same canonical local identity for the personal
inbox. Completion publication also requires the conversation's private ownership.
SQLite's native background-work reader validates that ownership before counts
and pagination, matching the existing PostgreSQL behavior. Its concrete queries
and connections remain inside the SQLite adapter. This remains a personal view,
not a managed deployment's global inventory.

The initial real-store checks reproduced SQLite publication after identity or
ownership loss, and work counts after ownership loss. The corrected shared checks
cover missing identity, lost ownership, another canonical principal, unavailable
storage, history changes, monotonic attention, callback lifetime and cancellation,
and completion without repeated model/index effects. Assembled Core server reads
also pass on both adapters under the existing explicit R&D startup admission.

Reconciled evidence contains **149 passing behavior checks and 38 architecture
checks**, with no unresolved failures, skips or recorded in-run source changes.
The final foreign-principal/relevance selection passed 18 checks in 214.80 seconds;
the missing-provider callback selection passed three checks in 2.86 seconds.
Intermediate test-fixture errors and missing plugin-root skips were corrected and
rerun, with their original evidence retained. Ruff, formatting, whitespace,
affected structure and the contract audit pass. Driver-spy wrappers were removed
from the two affected native notification contracts.

This uses real native persistence, HTTP adapters, workers, callback lifetimes and
the local relevance plugin. Outer HTTP authority, model responses and selected
faults are fixtures. It does not qualify general PostgreSQL startup, managed
multi-user notifications or a complete restore. Those remain broader work.

The map remains **95 contracts / 553 distinct required methods** per adapter,
without mapped body, field or call-shape gaps. Discovery records 16,846 tests in
1,557 modules; it does not execute the full suite. The inventory remains 1,599
lines. The import scan now records 166 SQLite symbols in 135 consumer files and
10 public classes outside the map; these include legitimate native factories and
plugin-private stores, not a missing-method backlog. Exact commands, native
failures, source hashes, causal review and scoped diff are retained under the
directory named by `/private/tmp/current-selected-notification-scope-stage`.

## Previous remote-channel tool-approval evidence

PostgreSQL now stores, transitions and reconstructs the existing remote-channel
approval variant. The original approval owner still verifies the exact route,
presenter, single-use decision, live grants and operation before atomic reservation.
The application obtains the exact revision's canonical source event through the
common interface in its selected snapshot. Native SQL and lineage helpers remain
private to each adapter; no schema or authority rule changed.

The original shared scenario reproduced PostgreSQL's blanket variant rejection.
After removing that gate, both native contracts complete review, exact control
reply, one gateway call and canonical receipt readback through a reopened session.
Challenges cover denial, duplicate decisions, uncertain review delivery, route and
grant revocation before approval, route revocation before and after dispatch,
approval-publication rollback and a reconstructed presenter rejecting old consent.
Native metadata checks also cover exact source-event revision, stale reads and
projection reconstruction without new approval facts or invocation authority.

The native selection passed **20 checks in 127.61 seconds**; adjacent regressions
and architecture passed **104 checks in 80.25 seconds**. Reconciliation records
**85 distinct behavior checks and 37 architecture checks**, with no skips,
unresolved failures or recorded in-run source changes. Ruff, formatting,
whitespace, affected structure and source-audit checks pass.

Route facts, grants, approval owner, journal and native stores are real. Outer Run
admission, phone transport and external MCP responses are fixtures. Reopening a
session and reconstructing a presenter are not a full channel-host restart or a
managed multi-user rehearsal. The obsolete PostgreSQL variant-rejection test was
replaced by the shared metadata contract; its separate cross-engine driver spy
was removed. Each engine is tested against the shared behavior independently.

The refreshed map is **95 contracts / 553 distinct required methods** per adapter,
without mapped body, field or call-shape gaps. Discovery records 16,836 tests in
1,557 modules without executing that suite; the inventory is 1,599 lines within
the approved exception. Exact selections, source hashes, retained failure, review,
scoped diff and method CSVs are in the directory named by
`/private/tmp/current-selected-channel-approvals-stage`.

## Previous terminal provider-failure evidence

The composed Agent session endpoint now supplies its selected storage provider
and mounted history to the optional diagnostic reader. The application consumes
logical facts through the session interface. Each native adapter owns its bounded
failed-tail query and aggregate checks; SQLite's native reader, vocabulary and
connection internals remain intact.

The original HTTP scenario exposed a missing PostgreSQL diagnostic. A separate
adversarial append exposed stale cached diagnostics on both engines. Cache reuse
now requires the same admitted history, committed event head and exact turn
coordinates. Failed reads are not cached as permanent absence. History mismatch
rejects disclosure before a cache hit, and session guards reject foreign native
query participants.

Reconciliation records **47 passing behavior checks and 42 architecture checks**,
without skips, unresolved failures or recorded in-run source edits. The final
history and adjacent regression selection passed **29 checks in 67.59 seconds**,
including the corrected history fixture, existing restart/paging inspection,
model callbacks, cancellation currentness and HTTP projection. The native HTTP
contract also covers endpoint reconstruction, completed computer work before the
failed model tail, transient read recovery and contradictory canonical appends.

Workers, Memory recall, approved local computer work, native persistence and HTTP
composition are real. The known model-provider failure and outer HTTP verifier
are fixtures. A foreign expected history tests rejection; it is not a complete
restore rehearsal. Bounded Move materialization is not a constant-time query
claim. Full managed disclosure and general PostgreSQL admission remain separate.

The source map has **95 contracts / 552 distinct required methods**, with no mapped
body, participant-field or call-shape gaps. Discovery records 16,818 tests in
1,556 modules without running that suite; the inventory is 1,598 lines within
the approved exception. The import scan records 168 absolute SQLite symbols in
137 consumer files and 11 public classes outside the map. These remain review
candidates, including native factories, legacy wrappers and plugin-private stores.
Exact selections, failures, source hashes, causal review, scoped diff and method
CSVs are under the directory named by
`/private/tmp/current-selected-provider-failures-stage`.

## Previous reviewed OAuth client-setup evidence

The three-method setup journal now belongs to the selected storage session. The
application requires that provider and cannot import a concrete storage adapter or
selection mechanism. Native stores retain their own connection, query and
transaction implementation. Successful setup and immutable registration publish
atomically, after exact parent, history, presenter and slot checks.

The focused selection passed **80 checks in 110.51 seconds**: 39 behavior checks
and 41 architecture checks, without skips or unresolved failures. Both native
HTTP contracts complete reviewed registration, reopen/remount the runtime, then
finish the separate callback sign-in. Fault cases cover rollback, lost dispatch
and completion acknowledgements, uncertain remote response without replay,
foreign history/session participants and duplicate canonical revisions.

This uses real HTTP surfaces, native stores and runtime composition with synthetic
provider responses, vault and outer HTTP authentication. It does not qualify a
managed deployment. No schema, dependency or startup eligibility changed.
Exact selections, source hashes, causal review, scoped diff and the method CSVs
are retained under `/private/tmp/current-selected-client-setup-stage`.

The refreshed map has **94 contracts / 550 distinct required methods** on each
engine, with no mapped body, field or call-shape gaps. Discovery records 16,806
tests in 1,555 modules without running the full suite; the inventory is 1,597
lines. The source scan indexes 168 absolute SQLite symbol imports in 138 consumer
files, including 11 public classes outside the contract map. These include native
factories, snapshots, legacy wrappers and plugin-private stores; that count is
not a missing-adapter backlog or a complete runtime-reachability analysis.

## Previous native-tool compatibility evidence

That slice's source inventory had **93 mapped contracts / 547 distinct required
methods** on both engines, with no mapped body, field or call-shape gaps. This
closes the four-method native-check persistence boundary. It does not declare
all 547 method behaviors qualified or close the whole-workflow inventory.

Onboarding now supplies the captured storage provider to compatibility discovery
and checks; preparation reads receipts through its mounted generation's session.
Both native stores own their queries, snapshots and one-use reservation/settlement
transactions. Shared logical validation contains no SQL or driver dependencies.
SQLite's legitimate native connection and transaction internals remain intact.
No schema, general startup eligibility or managed exposure changed.

The shared HTTP contract verifies explicit consent, concurrent duplicate requests,
restart, exact provider/release/connection changes, metadata-only receipts and
absence of synthetic grants. Fault cases cover rollback, lost reservation and
settlement acknowledgements, and foreign transaction/read participants. A causal
review reproduced an early-return defect: an existing receipt could be disclosed
before checking a mismatched runtime history. History validation now precedes
receipt disclosure and account discovery; the same case passes on both engines
without additional catalog calls or effects.

The composed native/store/policy selection passed **56 checks in 68.95 seconds**.
After that correction, HTTP/options/import-boundary checks passed **77 checks in
100.43 seconds**. Reconciliation records **58 distinct behavior checks and 40
architecture checks**, with no skips, unresolved failures or recorded in-run source
changes. This is focused R&D evidence using actual stores, HTTP and plugin runtime;
provider responses and outer HTTP authentication are fixtures, not live model or
managed deployment qualification.

Evidence, retained failures, exact selections, source hashes, the causal review,
and the per-interface/per-method CSVs are under the directory named by
`/private/tmp/current-selected-native-checks-stage`. Inventory discovery records
16,787 tests in 1,554 modules without running the full suite; the inventory remains
1,596 lines within the approved exception. The refreshed source scan indexes 169
absolute SQLite symbol imports across 139 consumer files, with 12 imported public
classes outside the mapped contracts. Those include native factories, snapshots,
legacy wrappers and plugin-private stores; they are review candidates rather than
12 missing Core adapters. At that point, OAuth client setup and terminal
provider-failure inspection remained open.

## Latest finite Run-delegation evidence

Allowance publication now consumes the supplied storage session and its approval
participant. The application no longer constructs a SQLite allowance store. Both
native adapters implement canonical publication/readback, source-challenge joins,
bounded usage reads and availability checks. Derived approval creation and atomic
reservation enforce the exact request, deadline and remaining allowance. Historic
reads retain the original authority without creating new execution custody.

Actual workers on SQLite and PostgreSQL execute one initially approved read,
reject the next call after exhaustion, and refuse requests outside the approved
set without a tool Move or another operation prompt. Focused adversarial checks
cover publication rollback, lost commit acknowledgement before worker start,
foreign history and transaction participants, deadline and identity mismatch,
and reconstruction of a corrupted over-budget ledger. No schema changed.

The native/adversarial selection passed **20 checks in 120.66 seconds**; adjacent
approval, remembered-consent and architecture checks passed **58 checks in 60.62
seconds**. Reconciliation records **30 passing behavior checks and 47 architecture
checks**, no skips, unresolved failures or recorded in-run source changes. Ruff,
formatting, whitespace and affected structure checks pass. Evidence and scoped
causal review are named by `/private/tmp/current-selected-delegations-stage`.
Discovery records 16,764 tests in 1,554 modules without running the full suite;
the inventory remains 1,596 lines within its approved exception.

The source scan at completion of that earlier slice indexed 170 absolute SQLite
symbol imports across
142 consumer files and identifies 13 imported public classes outside the mapped
contracts. These are review candidates, not 13 missing PostgreSQL adapters:
they include legacy wrappers, error/snapshot types, session factories and
plugin-private Memory/Relevance storage. The scan confirmed the three remaining
Core boundaries named in the table above. It is not a full dynamic reachability
proof or a closed list of all remaining workflows. Native SQL/connection details
inside their adapters remain appropriate.

The worker and native stores are real; models and terminal decisions are fixtures.
These are personal CLI/worker proofs, not managed multi-user or browser deployment
qualification. General onboarding, full managed private execution/recovery, ID
operations, the other engines and the complete fresh rehearsal/review remain open.

## Latest remembered-consent evidence

CLI and HTTP consent management now receive the selected persistence provider.
The business service retains deployment history and private principal, checks the
canonical source turn, and exposes only that principal's records. Native adapters
filter private candidates before pagination and direct-ID decoding. Each adapter
owns its own queries, snapshots and transaction participants.

The installed CRM plugin and real foreground worker prove explicit grant, reuse
with new arguments, private inspection, revocation, restart readback and fresh
approval after revocation on SQLite and PostgreSQL. Revocation after deriving an
approval blocks atomic reservation; revocation after dispatch preserves the effect
and settlement. Failed publication rolls back both consent and source approval.
A lost revocation acknowledgement is reported as unknown; an explicit repeat
acknowledges the same revoked identity without replay or another event.

The final native run passed **20 checks in 306.50 seconds**. Adjacent regression and
architecture selection passed **84 checks in 126.11 seconds**. Reconciliation records
**58 passing behavior checks and 46 architecture checks**, with no skips, unresolved
failures or recorded in-run source changes. A subsequent PostgreSQL CLI check passed
after adding the disposable-fixture guard. Ruff, formatting, whitespace and affected
structure checks pass. The scoped causal/adversarial review found no remaining
material issue in this slice.

Evidence, exact command arguments, retained failures, source hashes, the scoped
review and refreshed 91/538 source audit are named by
`/private/tmp/current-selected-consents-stage`. Discovery records 16,749 tests in
1,554 modules without executing the full suite; the inventory has 1,596 lines
within its approved exception. Native database connections and worker behavior
are real; model responses, terminal choices and the outer HTTP bearer verifier
are fixtures. PostgreSQL CLI startup is explicitly composed by the test. These
personal native proofs do not establish general PostgreSQL onboarding, complete
managed per-user execution, OIDC deployment or release qualification.

## Latest live typed-tool record-service evidence

Tool selection, saved Profile preparation, execution and result capture now supply
one explicit persistence provider to host-service preparation. Record source metadata,
settings history and CRUD use that provider through the existing interfaces and
private record owner. The service retains deployment history and personal principal;
no native adapter, schema, migration or persistence method changed. The temporary
selected-storage host-service execution gate is removed; general startup admission
is unchanged.

The installed CRM plugin runs through the real foreground worker on SQLite and
PostgreSQL. Native cases cover creation/readback, update, stale-revision conflict,
tombstone, per-operation approval denial, private-principal/history changes and a
valid false-valued provider. A lost actual commit acknowledgement leaves one record,
an uncertain turn and a dispatched, unsettled invocation, without another model
call or replay. Selected settings history proves exact historical local bindings.
External record services retain their selected connection, egress classification,
grant revocation and mutation uncertainty on both native stores.

The final native run passed **48 checks in 258.23 seconds**. Reconciled native and
adjacent evidence contains **81 passing behavior checks and 54 architecture checks**,
with no skips, unresolved failures or recorded in-run source changes. Existing
CRM/ERP, metadata reuse, concurrent Profile checks and captured-result workflows
pass. Stale fixture patch targets and a missing binding-comparison test double were
corrected; the initial uncertainty test was corrected to require an unsettled
invocation rather than invent a terminal settlement. Ruff, formatting, whitespace
and affected-directory structure checks pass.

Evidence, original failures, exact selections, the scoped causal/adversarial review
and a refreshed 90/531 source audit are named by
`/private/tmp/current-selected-record-tools-stage`. Discovery records 16,728 tests
in 1,553 modules without running the full suite; the inventory has 1,595 lines
within its approved exception. Models, terminal decisions, external RPC and vault
are fixtures. These are personal native worker/service proofs, not managed per-user
execution or production deployment qualification. General onboarding, remaining
composition, full managed workflows/recovery, ID operations, the other engines and
whole-goal rehearsal/review remain open.

## Latest captured tool-result evidence

A required persistence provider now supplies result capture, original invocation and
conversation provenance, message revisions and feedback. The typed executor composes
capture only for declared matching views. The result store participates in its native
session's transaction and read snapshot. Result bytes retain their separate local
object-store custody. No schema, migration or ADR changed.

An installed secretless typed tool with an explicit completion receipt runs through
the actual worker on both engines. Reopened HTTP reads and feedback recover its
captured result. Private parent scope precedes result reads; absent and foreign
conversations retain empty-list semantics, while direct content reads and foreign
capture fail. Historical reads do not prepare a live tool. Duplicate/conflicting
capture, foreign transaction scope, graph-write rollback, forged provenance, renderer
disablement and a lost actual commit acknowledgement are covered. A result-capture
failure preserves successful tool settlement and causes no replay.

Review reproduced and corrected a result-ID alias defect: a different brane pointing
at the same capture event could satisfy the old query. Both stores now require the
queried brane ID to match the canonical capture's result ID. The existing CRM report
regressions also caught an unnecessary change to unknown-conversation listing; its
empty-list behavior is preserved. Failure-injection fixtures now prove the intended
write/commit boundary was reached. An affected redundant cross-engine connection spy
was removed; ordinary host behavior and interface-boundary checks remain.

Reconciled evidence contains **73 passing behavior checks and 42 passing architecture
checks**, with no skips, unresolved failures or recorded in-run source changes. The
final 31-check native/CRM/architecture selection passed in 182.05 seconds. Ruff,
formatting, whitespace and affected-directory structure checks pass. Evidence,
retained failures, exact selections, source hashes and the fresh 90/531 audit are
named by `/private/tmp/current-selected-tool-views-stage`. Discovery records 16,709
tests in 1,552 modules without executing the full suite; the inventory has 1,594
lines within its approved exception.

The paired worker uses an installed synthetic tool and deterministic model. Existing
CRM/ERP regressions use their standalone local sources on SQLite. These are personal
HTTP/custody proofs, not browser-rendering or managed-view deployment qualification.
Live typed-tool host services remain gated on selected storage. General PostgreSQL
onboarding, full managed workflows, ID operations, the other three engines, a fresh
integrated rehearsal and final whole-goal review remain open. The previously recorded
unchanged ADR-159 length-check failure remains outstanding.

## Latest policy startup and composition evidence

Computer-delegation policy services and the HTTP facade now require their composed
storage provider. Startup invokes the policy-store interface in the supplied
transaction. SQLite retains its existing atomic canonical conversion; PostgreSQL
validates current policy and response-selection custody and rejects unsupported
legacy conversion. Neither implementation depends on the other. Existing valid
destinations and historical facts are preserved, and ordinary inspection never
performs conversion. No schema, migration or ADR changed.

Paired native checks cover blank startup, saved values, corruption, foreign scopes,
rollback, concurrent replacement and uncertain commit/close acknowledgements.
The assembled server preserves saved policy and ordered response preferences after
restart. Selected agent-admission checks pass on both engines. The affected channel
setup and host workflows use SQLite, the standalone channel plugin and a synthetic
helper; no live message is sent or new PostgreSQL channel qualification claimed.

Reconciled results contain **80 passing behavior checks and 33 passing architecture
checks**, with no skips, unresolved failures or recorded in-run source changes.
The two final runs passed 66 checks in 57.80 seconds and 49 checks in 23.42 seconds;
two architecture checks occur in both runs. The review covered required dependencies,
transaction custody, destination precedence, corruption, restart and uncertainty.
Ruff, formatting, whitespace and affected-directory structure checks pass.

Evidence is named by `/private/tmp/current-selected-policy-startup-stage`, including
the fresh 89-contract/529-method audit. Discovery records 16,693 tests in 1,551
modules without running the full suite; the inventory has 1,593 lines within its
approved exception. Server tests explicitly supply native R&D startup admission.
General PostgreSQL admission, complete managed workflows, ID operations, fresh
integrated rehearsal and the final whole-goal review remain open. The previously
recorded unchanged ADR-159 length-check failure remains outstanding.

## Latest managed queue composition evidence

The queue endpoint and exact-input preparation now require their composed storage
provider. Node enrollment reads, private attempt inspection and preparation retain
that dependency. No persistence interface, adapter, schema or ADR changed.

The real local HTTP route, human-session owner, managed HTTPS service and standalone
Engine run together in three disposable topologies: SQLite origin/SQLite service,
SQLite origin/PostgreSQL service and PostgreSQL origin/SQLite service. A native
protocol issuer and deterministic model are fixtures; this is not a new Better Auth
or live-model qualification. The vault is an in-memory recording fixture.

The checks cover sign-in followed by explicit Resume, sign-out closing the old arm,
fresh sign-in leaving it closed, FIFO execution, private origin custody, retained
accepted work, lost local commit and remote promotion acknowledgements, and no
automatic retry. Queue text remains in service custody rather than the origin's
canonical events. A valid provider with false boolean value is retained. Focused
owner/HTTP regressions cover shutdown races, exact head/control binding and authority
before request parsing.

The final run passed **27 behavior checks and 31 architecture checks** in 160.14
seconds, with no skips, unresolved slice failures or recorded in-run source changes.
Ruff, formatting, whitespace and affected-directory structure checks pass. Evidence
is named by `/private/tmp/current-selected-managed-queue-stage`; the source audit
remains 89 mapped contracts and 528 distinct required methods per adapter.
Discovery records 16,684 tests in 1,550 modules without running the full suite; the
inventory remains 1,592 lines. General PostgreSQL admission, complete managed
workflows, fresh integrated rehearsal and release qualification remain unproven.

## Latest preferences, skills and token-usage evidence

Saved response preferences now use a required persistence provider and a typed
session participant. Both native stores preserve canonical event/projection
agreement, revision conflicts, ordered duplicates, null versus empty selection,
atomic rollback and uncertain commit acknowledgement. The actual server can save
preferences and read them after reopening. Selection validation and legitimate
SQLite conversion internals remain with their existing owners.

The assembled server supplies its native statistics repository to token-usage
inspection. Skill installation, lifecycle inspection and captured Run resources
receive the selected provider explicitly. Turn acceptance reuses its existing
coherent session; provenance records use its events, branes, relations and history
admission. Updating or disabling a skill preserves already captured bytes. Stale
edits, unavailable catalogs, foreign history and uncertain provenance writes are
covered; recorded provenance excludes skill text.

Reconciled results contain **68 distinct passing behavior checks and 31 passing
architecture checks**, with no skips, unresolved slice failures or recorded in-run
source changes. The final eight-check worker/custody run passed on both native
engines. Ruff, formatting, whitespace and affected-directory structure checks pass.
Discovery records 16,676 tests in 1,550 modules without executing the full suite.
The inventory has 1,592 lines within its owner-approved exception.

Evidence, the scoped diff and the fresh 89/528 source audit are under
`/private/tmp/current-selected-preferences-stage`. The audit compares method
presence, basic call shapes and participant fields; it is not a behavioral or
static-type proof. Native server fixtures explicitly supply R&D startup admission.
These checks do not enable ordinary PostgreSQL onboarding or qualify complete
managed access. No schema, migration or ADR changed, and no release qualification
ran. The previously recorded unchanged ADR-159 length-check failure remains open.

## Latest assembled server evidence

The real local server composition now supplies selected persistence to its identity,
runtime, policy, permission, plugin, settings, artifact and registry endpoints.
Startup Profile reconciliation and optional managed context/session composition
retain the supplied provider. Identity and plugin lifecycle readers/commands now
require it explicitly. Inert plugin catalog inspection still works when storage is
unavailable, with a neutral failure status instead of adapter diagnostics.

Five paired native scenarios exercise the assembled server and lifespan: canonical
event reads, Shell inspection, complete foundation onboarding followed by restart,
HTTP plugin lifecycle with reopened durable reads, and unavailable-storage handling.
Restart verifies actual loaded model, Memory, Relevance and computer plugins.
The failure scenario injects a public storage error after native startup; it checks
identity authentication, sanitized failure, recovery and unchanged durable events.

Reconciled results contain **51 distinct passing behavior checks and 28 passing
architecture checks**, with no skips, unresolved slice failures or recorded in-run
source changes. Adjacent tests now initialize canonical Core state, preserve its
initial events and test identity corruption both during service use and at restart.
Ruff, formatting, whitespace and affected-directory structure checks pass. Evidence
and the unchanged 88/526 inventory are under
`/private/tmp/current-selected-server-stage`.

These tests explicitly supply native startup composition and full-profile permission
inside the disposable fixture. They use a synthetic loopback model service; they do
not change production eligibility, prove normal PostgreSQL onboarding, or qualify
complete managed service/client access. No adapter, schema, persistence contract or
ADR changed. The previously recorded ADR-159 length-check failure remains outside
this slice. No full product suite or release qualification ran.

## Saved Profile configuration evidence

The saved function-tool Profile service now requires its supplied persistence
provider. HTTP, CLI and onboarding composition supply it; the service uses the
logical Profile, event, revision-use and transaction interfaces. No adapter,
persistence contract, migration or startup-eligibility rule changed.

Paired native scenarios cover HTTP choices, create/replace/delete, reopened reads,
concurrent revision conflicts, rollback, uncertain acknowledgement, foreign
history/catalog rejection and saved dependency pagination. CLI reads and deletion
also work after the mounted runtime stops. A result-conversion failure after commit
now reports an unknown outcome requiring refetch, rather than claiming rejection.

The reconciled focused results are **63 behavior checks and 28 architecture
checks**, with no skips or recorded in-run source changes. Source, fixture and
adversarial findings were corrected; retained failures and the final checks are
under `/private/tmp/current-selected-profile-config-stage`. The audit remains
88 contracts and 526 distinct required methods per adapter. These checks do not
enable general PostgreSQL startup or qualify complete managed Profile access.
The previously recorded, unchanged ADR-159 length-check failure remains outstanding
outside this slice. No full product suite or release qualification ran.

## Verified remote-channel slice

Remote text admission, context selection, original consent consumption, worker
execution, private terminal inspection and host reply now use the selected
persistence session on both engines. Computer approval, denial and route
revocation also have native evidence on both. Private fact inspection remains
separate from local worker authority; remote work cannot claim the local steering
queue. Acceptance, permanent delivery receipt and turn claim share one transaction.

Personal-host startup recovery now reads interrupted remote turns through the
same interface on both engines. It records `outcome_unknown` after route revocation
or cancellation, preserves the original claim and permanent admission receipt, and
grants no new execution. Recovery also covers interrupted local foreground
function-tool claims without extending background-worker dispatch authority.
Native tool/Memory and MCP channel regressions in the
preceding slice use their existing SQLite workflows; those results do not qualify
every corresponding PostgreSQL workflow. Models, computer handlers and channel transport
are synthetic fixtures; no live messaging provider or production deployment was
qualified.

## Evidence

The Settings/bootstrap slice has passing evidence for 83 distinct behavior checks
and 22 architecture checks across corrected runs. It includes actual Settings
HTTP reads, atomic event/projection rollback, concurrent writes, both configuration
sessions, read-only bootstrap admission, interrupted initialization, and real
managed CLI setup/maintenance over verified TLS. An expired disposable certificate
prevented the first managed run; all five affected checks passed on a fresh fixture.
No release qualification or full product suite was run.

The complete source inventory, CSV method locations, signatures, source hashes,
commands and retained failures are in the temporary evidence stage named by
`/private/tmp/current-core-foundations-stage`, under `coverage-final` and the
individual run records. The [execution ledger](core-storage-execution.md) records
this slice alongside the preceding work.

The remote-channel slice adds passing evidence for 159 distinct behavior checks
and 22 architecture checks across corrected runs, including actual host dispatch,
private artifact readback, cancellation acknowledgement failure and native binding
restoration. A redundant PostgreSQL test spying on SQLite connection creation was
removed; its shared behavior scenario remains. This avoids treating another
adapter's internals as the selected adapter's contract. The evidence stage is named
by `/private/tmp/current-selected-sequential-custody-stage`; it retains per-run
source hashes, selected test IDs, diagnostic failures and the refreshed 87/520 audit.

The recovery slice has **115 distinct passing behavior checks and 22 architecture
checks** across corrected runs, with no skips. Tests cover selected-service
reconstruction, canonical corruption, private principal/writer scope, managed-work
exclusion, atomic rollback, duplicate delivery and native claim-acknowledgement
loss. The retained failure first reproduced the skipped recovery on both explicitly
selected adapters. Three adjacent fixture errors were corrected without weakening
native adapter validation. The final review reproduced a separate omission of
local function-tool claims on both engines and corrected recovery to use the
complete supported personal profile set. The final 44-check run passed. These are focused R&D results, not a complete
process restart or managed-deployment qualification. Evidence and the refreshed 87/521
audit are under `/private/tmp/current-selected-remote-recovery-stage`.

Plugin-update setup inspection now uses its supplied persistence interfaces for
settings, basic/agent/router profiles and retained relevance dependencies. Its
focused evidence covers **61 distinct behavior checks and 22 architecture checks**,
with no skips or in-run source changes. The real inspection service and HTTP
surface run on temporary SQLite homes and native PostgreSQL, including pagination,
stale settings followed by ordinary save/readback, filtered dependency inventory,
read failures and unchanged database contents after inspection. Permission-owner
answers in the shared relevance scenarios are synthetic; the existing mounted
agent permission-owner check remains SQLite-only. These results do not qualify
index execution or the complete PostgreSQL mounted runtime.

Review also reproduced a missing-provider input boundary and verified that the
inspector rejects `None` while accepting a valid provider with false boolean value.
The evidence stage is named by `/private/tmp/current-selected-update-inspection-stage`.
No persistence interface or adapter changed in that slice; its closeout matched
the previous audit's contract and adapter source hashes and preserved the 87/521 counts.

Background-work inspection now reads native PostgreSQL relevance coordination and
the local principal's remote-channel work. It retains actual revision coverage
and uncertain outcomes, rejects missing owner evidence and foreign session
participants, and withholds managed private work before page counts or pagination.
Actual HTTP reads remain valid after channel-route revocation without granting
execution. The notification endpoint also retains a supplied provider regardless
of its boolean value; work, inbox and attention operations verify that boundary.

This slice has **100 distinct passing behavior checks and 22 architecture checks**,
with no skips or in-run source changes. The main 89-check run and final 33-check
endpoint run passed. Native immutability and owner-state constraints rejected
invalid test setup operations; corrected fixtures preserved those constraints.
Relevance transitions use synthetic canonical fixtures and channel execution uses
synthetic model/transport providers. No production deployment, complete managed
privacy qualification or full PostgreSQL onboarding rehearsal is claimed.
Evidence and the refreshed 87/521 source audit are under
`/private/tmp/current-selected-work-inspection-stage`.

Provider onboarding now carries selected persistence through release review,
activation, connection setup and model discovery. A real HTTP preparation request
expands the mounted runtime and discovers inference and embedding models on both
native engines. Reusing an existing default, reconstructing the runtime, rejecting
unauthorized or unadmitted setup, and reviewing a changed release preserve the
expected durable state. A foreign store is rejected before onboarding writes;
model discovery accepts a reopened provider for the same canonical store/history
and rejects an independently working foreign store.

This slice has **81 distinct passing behavior checks and 22 architecture checks**
across corrected runs, with no skips or in-run source changes. The selected native
tests explicitly compose an R&D onboarding context; they do not enable general
PostgreSQL startup or full foundation onboarding. Model responses are synthetic
loopback HTTP fixtures. Existing SQLite first-run and CLI regressions pass; the
complete PostgreSQL standard Agent workflow still needs verification. No adapter,
persistence interface, schema or production eligibility changed in this slice.
Evidence and the refreshed 87/521 audit are under
`/private/tmp/current-selected-onboarding-provider-stage`.

Complete foundation configuration now has selected-store HTTP evidence on both
engines: inference/embedding defaults, Memory/Relevance settings and the standard
v5 Agent profile with bound Memory and stable computer selection. Canonical reads
survive reopening the provider, onboarding status reports the saved configuration,
and repeating setup with the existing default changes neither records nor events.
The customization check uses the existing combined profile port; a canonical
function-tool customization retains its identity, default, revision and contents
when onboarding refuses to overwrite it. A selected profile-read failure reports
completed setup without leaking native diagnostics; explicit retry completes the
missing profile without duplicating the connection.

This slice has **53 distinct passing behavior checks and 22 architecture checks**
across corrected runs, with no skips or recorded in-run source changes. The obsolete
home-based settings wrapper was removed after its consumers received the selected
provider. Runtime composition options use the captured provider and validate actual
inert Memory routes. The full-profile admission gate remains unchanged. The native
tests use an explicitly admitted R&D context and synthetic loopback model metadata;
they do not prove standard Agent execution or enable general PostgreSQL startup.
The sequential conversation runner and saved-profile availability still contain
unported execution paths. Evidence and the refreshed 87/521 audit are under
`/private/tmp/current-selected-foundation-stage`.

Standard v5 Agent turn acceptance now uses the selected interfaces for preset
reads, private conversation/attachment checks, captured policy, turn facts,
idempotency and linked intake writes. Both engines pass actual HTTP acceptance,
reopened-store replay and native queue claiming. Explicit response-filter order,
omitted policy capture, presenter rejection, concurrent duplicate submissions,
late rollback and private ownership rejection have paired native evidence.
The PostgreSQL migration admits the two current standard conversation profiles;
runtime eligibility remains a separate host decision.

The adversarial pass reproduced receipt-pointer substitution on both engines:
an exact retry could return another turn with identical content. Replay now
requires the exact canonical acceptance trace and request-bound turn fields.
Both corrected cases pass without repairing the corrupted receipt or accepting
new work. Existing queue/routing handoffs and SQLite completion/artifact-publication
scenarios also pass.

This slice has **116 distinct passing behavior checks and 22 architecture checks**
across corrected runs, with no skips or recorded in-run source changes. Its native
HTTP fixtures explicitly admit the existing standard profile for R&D and use a
synthetic presenter-readiness owner. They do not prove standard Agent execution,
enable general PostgreSQL startup or qualify the complete managed service.
Evidence and the unchanged 87/521 interface inventory are under
`/private/tmp/current-selected-sequential-intake-stage`.

The standard conversation runner now takes persistence and history from its
required published runtime. Captured limits, presets, private claimed-turn
currentness, initial consent and invalidation use that selected session. Response
review uses the same provider for private inspection, one-use signed decisions and
durable readback. The retained v4 lineage reader also receives explicit persistence
and reads events and mirrored Jobs in one coherent snapshot; its historical
admission rules remain unchanged.

This slice has **104 distinct passing behavior checks and 22 architecture checks**
across corrected runs, with no skips or detected in-run changes to tracked sources.
Its 30 native checks (15 scenarios on each engine) cover runner request composition, durable implicit
approval, cancellation before approval, response-review invalidation, wrong claim
and history rejection, exact writer ownership, signed HTTP review, presenter
rotation/revocation, expiry and lost commit acknowledgement. Onboarding runtime,
model-authority and lineage regressions also pass. Four stale lineage unit fixtures
were corrected to use the current application boundary.

Preparation and execution owners in the new runner tests are synthetic; challenge
persistence and response-review transactions are real. They do not prove actual
Memory/model/computer preparation or execution, enable general PostgreSQL onboarding,
or qualify the full managed service. The fresh audit remains 87 contracts and 521
distinct required methods per adapter, with no missing bodies, placeholders, fields
or call-shape findings. Evidence is under
`/private/tmp/current-selected-sequential-runtime-stage`.

Actual standard v5 Agent preparation now has paired native evidence after real
HTTP foundation onboarding. The bound Memory embedding resolver, worker settings,
model child, computer resource and consent owner retain the selected persistence.
Worker settings and consent carry the captured history; a published model child
cannot omit storage. Signed approval, preflight, one-use replay and changed-settings
rejection all use the selected store, with durable readback through a reopened
provider. An authority snapshot from a new history cannot renew old preparation.

This slice has **67 distinct passing behavior checks and 22 architecture checks**
across corrected runs, with no skips or tracked in-run source changes. Eight new
native checks cover four scenarios per engine. Existing HTTP/CLI preparation,
model/embedding behavior and native routing consumers also pass. The adversarial
history intervention returns a valid synthetic transition after native authority
inspection; removing the guard in a temporary process makes both regression cases
fail, while the production guard rejects it. This is not an actual restore rehearsal.

Three obsolete embedding checks were replaced with behavior checks for the current
published-runtime contract and generic binding results. Unrelated route entries
remain harmless when present at capture; replacing captured runtime custody is
rejected. No adapter, interface, schema or production eligibility changed. The fresh
audit remains 87 contracts and 521 distinct required methods for each engine.

These tests use actual mounted plugins, a synthetic loopback model-metadata server
and explicitly admitted R&D onboarding/execution contexts. They stop before worker
execution and do not qualify full PostgreSQL startup, managed sharing, production
identity or deployment. Evidence is under
`/private/tmp/current-selected-run-preparation-stage`.

Actual standard v5 Agent execution now uses the captured persistence session for
worker custody, callback currentness, model facts, terminal inspection and ordinary
conversation settlement. The paired native scenario starts with real HTTP
foundation onboarding, runs the installed Agent/Memory/model plugins against a
synthetic loopback model, proves successful Memory observation, saves the reply,
and reads the completed turn and text through the conversation service. Optional
model-input capture retains canonical Profile attribution. The retention fixture
declines new memories; it does not prove every Memory retention strategy.

Malformed model output closes a known failed Run and records the failed turn on
both engines. A cancelled claim settles before worker dispatch. The adversarial
case appends a contradictory model fact outside the requested inspection page;
the complete lifecycle is rejected without repair. A valid supplied provider with
false boolean value remains selected during reply publication and notification.

The shared cancellation regression exposed a thread-affinity defect: cancellation
inspection reread a worker-owned remote-presenter accessor. It now receives the
context already validated by the worker while retaining independent storage,
current history, exact turn-request and reservation checks. The native cancellation
matrix passes, including stale revisions, wrong history/participants, missing
requests, rollback, uncertain acknowledgements and quarantined provider outcomes.

Across corrected runs, this slice has **132 distinct passing behavior checks and
23 architecture checks**, no skips and no tracked in-run source changes. Existing
HTTP metadata, CLI/HTTP projection, currentness, debugging, conversation, function-tool
and blank SQLite onboarding regressions are included. Incorrect fixture field,
envelope and exception assertions and an unnormalized temporary-home fixture were
corrected; diagnostic failures remain in the evidence stage. Ruff, formatting,
scoped whitespace, affected structure and inventory discovery pass. The inventory
contains 16,552 tests in 1,543 modules and remains 1,585 physical lines.

The refreshed audit finds 87 contracts and 523 distinct methods per adapter, with
no missing bodies, placeholders, participant fields or call-shape findings.
Evidence is under `/private/tmp/current-selected-standard-execution-stage`.
These are focused R&D results, not full PostgreSQL startup, the complete standard
computer/response-construction workflow, managed-service qualification, real model
quality, or release evidence. The remaining-work table above still applies.

## Verified Web computer-approval slice

The standard Agent now completes a real computer action through signed Web HTTP
approval on both native databases. The presenter requires a supplied persistence
provider and history; its production factory takes both from retained computer
preparation. Decision writes, coherent readback, replay and cancellation use those
interfaces. HTTP execution and cancellation no longer construct a concrete store
for this boundary. No persistence method or adapter implementation changed.

The paired workflow runs the actual mounted computer provider against an isolated
temporary workspace. It proves no effect before approval, one effect after approval,
saved conversation replies, denial without an operation, and cancellation while
the presenter is waiting. Invalid signatures leave the approval unchanged. A
simulated lost acknowledgement after a real approval commit produces uncertainty,
no effect and no retry; the conversation retains `outcome_unknown`. Models and
local HTTP authority are synthetic fixtures; the signed presenter, HTTP endpoint,
native persistence and computer execution are real.

This slice has **50 distinct passing behavior checks and 23 architecture checks**
across corrected runs, with no skips or tracked in-run source changes. The final
six native conversation-settlement checks pass. Existing Web approval, inspection,
live control and hosted function-tool regressions also pass. Setup corrections
covered test observer timing, engine action budget, exact proof expiry, a missing
fixture dependency and canonical temporary-home spelling. Periodic stack captures
documented progress during slower native runs; they are diagnostic snapshots, not
failed test deadlines.

Ruff, formatting, scoped whitespace, affected structure and inventory discovery
pass. Discovery records 16,560 tests across 1,543 modules and 1,585 inventory lines;
it does not execute that suite. The refreshed audit remains 87 contracts and 523
distinct methods on each engine, with no missing bodies, placeholders, participant
fields or call-shape findings. Evidence is under
`/private/tmp/current-selected-computer-approval-stage`.

General PostgreSQL startup remains gated. Response construction, launch-failure
handling, wider CLI/inspection composition, managed workflows, ID operations,
the full disposable rehearsal and final whole-goal review remain. No public
deployment or release qualification was performed.

Proven worker-launch failure closure now uses the Run's retained persistence and
history for the terminal transaction, coherent readback and Memory observation.
Both native engines close a zero-Move Run, observe once and save a failed
conversation turn. An uncertain spawn preserves the running Run and records no
failure closure or observation. Losing acknowledgement after a committed Memory
claim retains uncertainty without invoking Memory or retrying the claim.

This slice has **36 distinct passing behavior checks and 23 architecture checks**,
with no skips or tracked source changes during a run. It includes the 22 existing
selected-store preparation/execution scenarios after their shared helpers were
extracted for reuse. The initial attempted-spawn fixture incorrectly expected a
known failure; its corrected uncertainty checks pass on both engines, separately
from the proven pre-spawn failure scenario. The refreshed inventory remains
87 contracts and 523 distinct methods, with no mapped method, field or call-shape
gaps. Evidence is under `/private/tmp/current-selected-launch-failure-stage`.
These focused results do not admit general PostgreSQL startup or qualify response
construction, the complete managed deployment, or a release.


## Verified explicit v2 response construction

The original ADR-125 HTTP workflow now uses the supplied storage contracts from
preparation through approval, session initialization, worker handoff, strict
response readback and one-use disclosure. This is distinct from ordinary
conversation filtering. Recovery retains the original provider and history even
after live currentness inputs have been scrubbed. The shared HTTP composition
supplies both command families; metadata classification consumes the selected
inspection interface. No persistence interface, adapter or schema changed.

Eight native SQLite/PostgreSQL scenarios cover the zero-operator path, a real
registered link-filter operator, known launch failure and loss of the release
readback. A successful reply is disclosed once. Duplicates carry no disclosure and
cause no new events or Memory invocation. Raw and filtered reply canaries are
absent from canonical events. Uncertain release readback returns 503 without
content; the already completed Run and consumed release record are preserved.
Known pre-spawn failure closes a zero-Move Run and observes Memory once.

The adversarial failure scenario found a wait cycle: prelaunch custody retained a
Memory read fence while terminal observation requested its exclusive fence. The
terminal path now retires Recall, records that retirement in cleanup custody and
releases the read fence before Observe. The provider's existing generation and
authority rechecks still govern its write. This private Memory fence remains a
legitimate SQLite implementation, independent of the Core database selection.

The reconciled slice has **191 distinct passing behavior checks and 23 architecture
checks**, no skips and no tracked source changes during a run. It includes ordinary
Standard Agent execution on both engines after the shared composition change,
existing public HTTP restart/replay, CLI operation, interrupted cleanup and
content-free failure regressions. Test inventory discovery records 16,574 tests
across 1,543 modules; discovery does not execute that suite. The source audit still
reports 87 mapped contracts, 546 inherited slots and 523 distinct required methods
per adapter, with no mapped method, field or call-shape findings. Detailed evidence
is under `/private/tmp/current-selected-response-construction-stage`.

General PostgreSQL startup remains gated. Wider CLI entrypoints, full onboarding,
composed managed identity/privacy/recovery, ID operations, the fresh-environment
rehearsal and the final whole-goal adversarial review remain. Oracle, SQL Server
and MySQL adapters are still unimplemented. This is focused R&D evidence, not
release qualification or a complete managed-deployment claim.


## Verified CLI foreground execution

The standard and explicit response-construction CLI paths now consume the mounted
runtime's selected provider and captured history for callback facts and terminal
inspection. A shared application reader opens and closes a coherent read snapshot
for each callback query; no database connection is retained through worker execution
or approval waits. The HTTP construction path reuses that reader while preserving
its existing session/thread custody. No persistence port, adapter, schema or ADR
changed.

Twelve native SQLite/PostgreSQL checks enter the real CLI dispatcher with explicit
fixture startup composition and simulated terminal choices. They cover a real
worker/model callback, ordinary response release, one-use constructed disclosure,
a registered link-filter stage, denied approval without a Run, missing final
readback without output or another model call, and fresh callback reads rejecting
foreign history. Models and computer providers are synthetic. These cases do not
admit general PostgreSQL startup or qualify a managed remote CLI.

The reconciled slice has **57 distinct passing behavior checks and 23 architecture
checks**, with no skips, unresolved failures or tracked in-run source changes.
Existing SQLite controlling-terminal/SIGINT, response-construction and bound-Memory
workflows pass, as do native HTTP disclosure/replay and known-launch-failure Memory
settlement on both engines. The older worker-failure CLI fixture now captures and
validates the existing content-free diagnostic instead of assuming silence; it
still rejects private exception text. Native PostgreSQL CLI bound-Memory and the
standalone `agent-runs inspect` command are not qualified by this slice.

The source audit remains 87 contracts, 546 inherited slots and 523 distinct required
methods per engine, with no mapped method, field or signature findings. Inventory
discovery records 16,586 tests across 1,544 modules; the inventory has 1,586 lines
within its approved exception. Discovery is not execution of that suite. Detailed
commands, source hashes, preserved failures and passing reruns are under
`/private/tmp/current-selected-cli-stage`.

The bounded adversarial review covered provider/history retention, fresh callback
reads, failed readback disclosure, approval denial and shutdown custody. No material
finding remains in this slice. General startup/onboarding, remaining CLI inspection,
managed privacy/execution/recovery, ID operations, the integrated fresh-environment
rehearsal, final whole-goal review and the other engine implementations remain open.

## Verified standalone Run inspection

The profile discriminator and legacy fact inspector now require a supplied storage
provider. They open coherent read-only sessions and validate history; the selected
discriminator history also binds the subsequent legacy or sequential inspection.
CLI composition supplies the operation to its presentation handler. HTTP persisted
inspection and conversation construction retain their supplied provider/history;
completion proof no longer has an implicit storage-selection fallback.

The native CLI reproduction first passed on SQLite and failed on PostgreSQL after
successful Run execution. The corrected command inspects both engines through a
reconstructed provider, returns metadata only, appends no events and performs no
additional model call. Paired native checks also cover missing Jobs, unavailable
storage, a changed store between the two reads, and malformed profile values.
Review reproduced an unhandled non-string profile and corrected it to the closed
invalid result. Five older fixtures were corrected to initialize canonical storage
identity/binding; no runtime validation was weakened. Fresh-process SQLite
inspection still treats unowned running work as uncertain and never resumes it.

Inspection now reports unavailable facts through its existing content-free result
when the supplied store cannot be read. It no longer diagnoses missing SQLite files
or SQLite migration state itself; startup and storage setup own that diagnosis.

The slice has **99 distinct passing behavior checks and 24 architecture checks**,
with no skips, unresolved failures or tracked in-run source changes. It includes
SQLite ordinary conversation construction, revocation/shutdown publication and
live HTTP regressions, plus explicit HTTP response construction on both native
engines. Native workers, models and computer providers are synthetic. Fixture
startup admission does not enable the general PostgreSQL profile, and these checks
do not qualify every managed or PostgreSQL conversation workflow.

The source audit still has 87 mapped contracts, 546 inherited slots and 523 distinct
methods per engine, without mapped method, field or signature gaps. Inventory
discovery records 16,596 tests across 1,544 modules; its 1,586-line file remains
within the approved exception. Discovery is not execution. Exact selections,
original failures, corrected runs and final checks are under
`/private/tmp/current-selected-run-inspection-stage`.

Next boundaries include live HTTP inspection and the remaining function-tool CLI
readers. Full runtime/onboarding admission, composed managed access/recovery, ID
operations, other engines, the fresh-environment rehearsal and final whole-goal
review remain open. No release qualification or user-home reset was performed.

## Selected live HTTP Run inspection — 2026-10-09

The authenticated Run-inspection route now receives its persistence provider and
captured deployment history from server composition. It uses the same coherent
logical rows for its durable and live classifications. A live result still needs
the exact current worker owner after the read; another instance reading the same
database has no such authority. SQL, connection creation and physical reader
details remain with the adapters.

The native PostgreSQL HTTP reproduction failed at the previous physical reader.
The corrected scenario passes on both engines while a real worker is blocked at
model invocation, then after terminal settlement. Unauthorized reads fail; metadata
contains no synthetic model response; inspection adds no events or model calls.
The database aggregate, bounded Move validation and history checks share one read
snapshot. Aggregate tests cover separate Runs, rollback and bounded pagination.

The focused slice has **41 distinct passing behavior checks and 24 architecture
checks**, no skips, unresolved failures or tracked in-run source changes. Existing
adversarial checks cover owner loss during a blocked read, stale approval
presenters, identity drift, uncertainty and unowned inspection. Additional native
regressions cover standalone CLI inspection and foreign-history rejection. These
are R&D checks with disposable stores, synthetic providers and explicit fixture
startup composition; general PostgreSQL startup remains gated.

The refreshed audit has **87 mapped contracts, 547 inherited method slots and
524 distinct required methods per adapter**, without mapped body, participant-field
or call-shape gaps. Discovery records 16,600 tests in 1,545 modules; the inventory
is 1,587 lines within the approved exception. Discovery does not execute that suite.
Exact selections, retained failures, source snapshots and final checks are under
`/private/tmp/current-selected-live-inspection-stage`. Ruff, formatting, whitespace
and affected-directory structure checks pass.

Remaining function-tool CLI consumers, full runtime/onboarding admission, composed
managed workflows, ID operations, other engines and whole-system verification
remain open. No release qualification or user-home reset was performed.

## Selected function-tool CLI inspection and receipts — 2026-10-09

The actual CLI reproduced unavailable PostgreSQL results for both function-tool
Run inspection and conversation-turn receipts. CLI composition now binds these
read operations to its selected provider. Presentation only validates arguments
and renders the result. The public inspection services require a provider and
use the same logical evidence reader for both engines. HTTP composition also
passes its captured deployment history to the endpoint. The SQLite adapter's
physical readers remain available to their remaining concrete consumers.

Native checks cover CLI and authenticated HTTP reads, receipt pagination,
content-free results, no event append or model reexecution, unknown dispatch and
foreign-history rejection. The shared reader uses the native count contract in
the same snapshot and rejects an oversized Move chunk or contradictory count.
Redundant PostgreSQL tests that spied on SQLite were removed; their ordinary
behavior scenarios remain in the shared native contract.

The regression review found a real semantic mismatch: shared inspection required
a model-round capture even for historical metadata that ADR-159 explicitly defines
as a fixed limit of 33. Read-only inspection now preserves that defined behavior.
Native checks confirm missing capture still cannot supply live execution authority,
malformed capture never falls back, and mutable policy does not rewrite the
canonical capture. No migration, new compatibility layer or execution fallback
was added.

The slice records **63 distinct passing behavior checks and 25 architecture
checks**, no skips, unresolved failures or tracked in-run source changes. It
includes fresh-process inspection, typed and unified tool workflows, and ordinary
standalone CLI regression checks. Exact commands, selections, original failures,
corrected runs and scoped review evidence are named by
`/private/tmp/current-selected-tool-inspection-stage`. Ruff, formatting,
whitespace and affected-directory structure checks pass. Discovery records
16,602 tests in 1,545 modules; the 1,587-line inventory retains its approved
exception. The source audit remains 87 mapped contracts and 524 distinct required
methods per adapter, without mapped method, field or call-shape gaps.

Normal startup still admits SQLite only; PostgreSQL has its separate bounded
managed profile. Profile debugger history directly constructs SQLite readers,
including the remaining transaction-based function-tool inspection helper. These
are concrete next composition boundaries. An AST candidate list retained in the
stage is investigative material, not a count of proven runtime defects. Full
onboarding, managed workflows, ID operations and whole-goal verification remain
incomplete. No release qualification or user-home reset ran.

## Selected Profile debugger history and capture — 2026-10-09

Server composition now supplies the debugger's storage provider and deployment
history explicitly. Profile lookup, overview, model-round detail and callback
attribution use logical persistence interfaces. A bounded native candidate query
preserves the existing pre-settlement command/delegation link. Canonical lineage,
private conversation ownership and the existing 20-Run/256-Move limits remain
required. Each Run has a coherent read; the overview releases its snapshot between
Runs and does not claim one global instant. SQL stays inside each native adapter.

Real authenticated HTTP checks follow actual function-tool and standard Agent
workers on both engines. Standard execution proves enabled capture and history
before and after the conversation turn acquires its settled Job/Run link. Reads
append no events or extra model calls. Adversarial checks cover missing ownership,
foreign history, substituted session participants, stale revisions, unauthenticated
requests and bounded history. Native models, tools and Memory providers are
synthetic; these are personal-profile fixtures with explicit startup composition,
not a complete managed deployment or PostgreSQL startup qualification.

Reconciled evidence has **53 distinct passing behavior checks and 32 architecture
checks**, with no skips or tracked in-run source changes. One additional architecture
check remains failing: unchanged `HEAD` ADR-159 has 454 lines while its unchanged
test requires fewer than 450. That existing failure is retained and is not counted
as passing. The package inventory was corrected to include four already existing
Memory, routing and scheduling modules. No accepted decision was changed.

Evidence, retained failures, exact test selections, source hashes and final checks
are named by `/private/tmp/current-selected-debugger-stage`. Ruff, formatting,
whitespace and affected-directory structure checks pass. Discovery records 16,615
tests in 1,547 modules; the 1,589-line inventory remains within its approved exception.
Discovery is not execution. The refreshed 88/526 source inventory has no mapped
method, participant-field or signature gaps. General admission, remaining Profile
configuration, managed workflows, ID operations, other engines and whole-goal
verification remain open. No release qualification or user-home reset ran.
