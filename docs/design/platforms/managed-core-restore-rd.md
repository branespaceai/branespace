# Managed Core restoration: first R&D slice

This is an implementation plan, not architecture authority or qualification.
Accepted ADR-173/174/175 and ADR-143 govern identity, custody, lineage and deletion;
ADR-134 governs the current-history work cohort. The bounded captain CLI and
native PostgreSQL path have focused R&D evidence; release qualification remains
unrun. PostgreSQL is the first native proof, not the product's only database engine.

## Observable outcome

Take a real, schema-selective backup of one initialized managed Core and its
owned objects. After additional authorized work, capture the complete current
tail under closed maintenance, restore that exact backup to the same deployment,
and admit a new history. An explicitly reconfirmed private member with newly
issued API proof can read the retained conversation. Original initialization,
principal, ownership and snapshot event facts remain intact. Known later permanent
deletions remain excluded. Old proof, node credentials, pending inputs and attempt
authority cannot start effects. A new-history queue starts paused independently
of old-history pending/running records; historical inspection grants no replay.

The first proof uses the exact current schema/provider artifact. It excludes
transfer, cloning, missing-tail disaster recovery, ID restoration, old-schema
import and general remote-Core eligibility.

## Concrete seams

| Existing seam | Required bounded change |
| --- | --- |
| `bootstrap/storage/binding.py` and `data_layer/postgresql/database/schema.py` | Keep original `CoreStorageBinding.identity`, bootstrap digest, identity header and initialized event immutable. |
| `kernel/domain/substrate/storage.py`, `kernel/ports/substrate/namespace.py` | Keep current-history/restore receipt values and the managed restoration ports here; do not add another substrate leaf. |
| `data_layer/postgresql/runtime/namespace.py` | Validate current canonical history independently of initialization; add a restore lease holding owner, barrier and control exclusion without automatic READY publication. |
| `data_layer/postgresql/runtime/provider_selection.py` | Preserve exact provider-revision admission; history advancement is not provider replacement. |
| PostgreSQL conversation provider and preparation-change reader | Carry expected current history and issue cursors against it, with checks inside the caller's coherent session. |
| `bootstrap/storage/history.py` | Protected external admission custody and exact non-secret boot-history binding; no permission, conversation or job mirror. |
| `app/runtime/storage/managed_restore.py` | Compose offline home exclusion, independently authenticated captain, selected native adapter, archives, retained review and publication. |
| `data_layer/postgresql/runtime/history.py`, `database/native_tools.py` | Native canonical lineage, receipt readback, schema-scoped utilities and bounded process custody. PostgreSQL migrations start at `0011`; `0010` belongs to native statistics. |
| `governance/managed_access/admission.py` and existing membership/grant owners | Enforce immutable token cutover and exact current-history authority; an already-active no-op is not reconfirmation. |
| Pending-input, intake and turn stores | Select current-history active cohorts and controls; retain old exact facts for authorized historical inspection. |
| Private ownership/list/read and deletion cleanup owners | Enforce known deletion exclusions before disclosure; automatic old-history object cleanup stays closed. |

The initial identity and provider binding are not edited to make an old backup
appear current. A new canonical transition binds both the departed current
history/tail and the selected backup history/head. An ancestor backup need not
contain the departed branch's transition. Cross-history references always include
history and exact event identity; sequence numbers alone are insufficient.

## Native and application handoff

`CoreHistoryAdmission` identifies immutable initialization, current history and
the exact transition receipt; the initial case is explicit. A restore transition
binds the fixed intent, archive/manifest digests, selected backup boundary,
departed current boundary, new history, token cutoff, retained review and deletion
exclusion references. No token or credential enters these values.

The native restore owner provides backup, exact replacement inspection,
replacement under its live restore lease, and canonical publication. Once
replacement is entered, reconciliation is readback-only: it may settle the same
receipt but cannot call the restore utility again. A retry with another intent
cannot erase the unresolved first attempt. The application owns external and
boot publication, and cannot report ready from native success alone.

Use explicit qualified `pg_dump`/`pg_restore` executables and versions; absence is
unavailability. This adapter's bounded profile requires PostgreSQL **17.11**
utilities and the exact current catalog/schema artifact. Native utility credentials are transient child-only environment
values, never shell commands, command arguments, diagnostics or password files.
This assumes a trusted operating-system host; environment transport does not
hide the child credential from an operating-system administrator.
The native choices follow PostgreSQL's documented
[schema and exported-snapshot selection](https://www.postgresql.org/docs/17/app-pgdump.html),
[single-transaction restore and ownership/ACL options](https://www.postgresql.org/docs/17/app-pgrestore.html),
and [process-environment visibility limits](https://www.postgresql.org/docs/17/libpq-envars.html).
Schema selection alone does not make an untrusted archive safe to execute;
the protected provenance and fixed native catalog checks remain required.
The admitted archive is custom-format, confined to the exact Core schema, with
no whole-database creation or ID namespace restoration. Runtime privileges are
re-established while admission remains closed. Utility code is not authority.

Archive bytes prove artifact identity, not the live replacement. The accepted
readback mechanism fingerprints the fixed admitted table and sequence inventory
under stable native encodings and exclusion. It stores hashes and provenance,
not another exported data model. Header/event-head equality alone is insufficient.
The roster includes schema, constraints, triggers, rows and sequence state;
missing or extra objects and unsupported encodings keep recovery closed. Backup
provenance is retained outside the archive directory. An editable manifest and a
matching archive hash cannot authenticate themselves. Native replacement also
validates the closed archive table-of-contents roster before executing any
archive-supplied statement as the operator. Validation and execution consume one
private unlinked snapshot of the archive bytes, so an in-place change to the
original file after validation cannot change the executed statements.

The first-backup enrollment explicitly binds a protected admission
directory outside the home and restore payload. It records native enrollment,
boot history and the external anchor under offline exclusion. Only archives made
after enrollment qualify. Thereafter every supported admission requires the
matching anchor and boot receipt; missing records cannot be rediscovered from a
restored database. Startup of an old binary must also fail the schema/artifact
gate. Out-of-band rollback of both the database and operational custody remains
outside the recognized-restore guarantee.

## Selected restoration adapter — 2026-10-10

The managed factory now supplies `ManagedStorageRestoration` for both bundled
and explicitly admitted packaged implementations. The coordinator consumes that
port for enrollment, coherent capture, candidate readback, replacement custody,
atomic history/exclusion publication, verification and finalization. Native
connections, writer scopes, snapshots, executable names and version checks stay
inside the adapter. Retained work and deletion-review values are shared logical
storage contracts; native event queries and encodings remain implementation details.

The CLI passes the optional `--native-tool-directory` to the selected adapter.
PostgreSQL requires its supported directory and still qualifies both 17.11
executables. The host archive retains a bounded tool-version label; exact version
and archive-format compatibility are checked by the adapter before replacement
entry. Another package is never admitted merely because its engine label matches.
The exact provider artifact must still match the backup and current selection.

Focused tests repeat capture, review, apply, private-data reconfirmation, damaged
archive rejection, tool qualification failure, lost replacement acknowledgment
and interrupted object publication through independently captured PostgreSQL code.
A fresh CLI process also reconciles a lost acknowledgment without a utility path
or the fixture's injected utility transport. Database readback settles the same
intent; no second replacement is dispatched. Existing deletion exclusions and
completed-work inspection pass after the refactor. The host still owns operator
admission, complete review, object custody and the external history anchor.

This completes the managed restoration composition boundary. It does not qualify
personal stopped-node snapshots, other engines, production host utility packaging,
ID recovery or missing-tail disaster recovery. Exact current R&D commands and
results are retained under `/private/tmp/current-managed-restore-stage`.

## Current and historical work

The queue's captured history determines its cohort. Its old state is never
rewritten to removed, held or terminal merely to free capacity. Current-history
controls have separate canonical provenance and begin paused. Active-turn
uniqueness, latest failure review, queue capacity and competing intake select the
current cohort. Exact historical readers use the current member/private-owner
gate and verified lineage, with a read-only disposition in their wire contract.
An old proof, node or Resume arm cannot select historical execution.

Restored authority must be retired or explicitly denied until reconfirmed by its
existing owner in the new history. Original events remain unchanged. Token proof
must pass the fixed cutover with the admitted timestamp precision and clock
bounds; it proves new token issuance, not interactive login. Independent local
origin grants are not silently revoked by a service restore.

Capture a native safety archive/current-tail proof before replacement. Retained
work review and deletion exclusions are content-free, while selected backup
object restoration remains a separate owned domain. Newer deleted resources
cannot become visible after membership reconfirmation. Old cleanup does not run
merely because the service starts; later cleanup requires exact owner admission.

## Captain interface

The first supported flow explicitly drains and stops the managed service before
`managed-service backup create`. It supplies a new private archive directory,
qualified native-tool directory and, on first use, an admission directory outside
the home. Repeated backups use the exact saved admission binding.

`restore prepare` fixes the selected backup and captures the complete current
tail and safety archive under exclusion. `restore inspect` pages the complete
content-free retained work and deletion exclusions, with a digest binding the
whole set. `restore apply --review-digest` acknowledges review of that exact set;
it does not claim any attempt stopped or any unknown outcome was resolved.
Newer and unresolved work remains under historical custody with no retry.
`restore reconcile` performs readback after replacement entry or uncertainty and
never reruns the replacement utility. Captain authority comes from independent
local operator configuration and credentials, not restored memberships or grants.

For example, after supplying the service's protected configuration and stopping
its drained process:

```sh
branespace managed-service drain --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG"
# Stop the service process and other users of this Core home.
branespace managed-service backup create --home "$CAPTAIN_HOME" \
  --configuration "$SERVICE_CONFIG" --directory /private/backups/new-core-backup \
  --admission-directory /private/core-history-admission \
  --native-tool-directory /absolute/postgresql-17.11/bin
branespace managed-service resume --home "$CAPTAIN_HOME" --configuration "$SERVICE_CONFIG"
# The service can now be started again using its normal serve command.
```

For a deliberate restore, drain and stop again, then:

```sh
branespace managed-service restore prepare --home "$CAPTAIN_HOME" \
  --configuration "$SERVICE_CONFIG" --backup-directory /private/backups/new-core-backup \
  --safety-directory /private/backups/new-current-safety \
  --native-tool-directory /absolute/postgresql-17.11/bin
branespace managed-service restore inspect --home "$CAPTAIN_HOME" \
  --configuration "$SERVICE_CONFIG" --intent "$RESTORE_ID" --offset 0 --limit 100
# Read every page (next_offset) before acknowledging the complete review digest.
branespace managed-service restore apply --home "$CAPTAIN_HOME" \
  --configuration "$SERVICE_CONFIG" --intent "$RESTORE_ID" \
  --review-digest "$REVIEW_DIGEST" --native-tool-directory /absolute/postgresql-17.11/bin
```

The command output supplies the non-secret restore ID and review digest. If that
response is lost, `restore inspect` without `--intent` discovers saved IDs with
bounded pagination. A prepared record whose admission does not match was never
admitted for replacement; it cannot apply. Make a fresh deliberate prepare with
a new safety directory. Once replacement entered, use `restore reconcile
--intent "$RESTORE_ID"` with the same home/configuration instead of applying again.
Resume cannot reopen recovery or an unresolved admitted restore.

The fixed token cutoff is the whole UTC second recorded at preparation closure,
after complete current-tail capture. Apply and reconciliation never move it.
API tokens issued at or before that second are refused; a newer token alone
does not grant membership and does not prove a fresh interactive sign-in.

The current object profile admits at most 10,000 references, 1 MiB per object
and 64 MiB total body bytes. Retained review admits at most 10,000 work records
and 8 MiB of content-free evidence. Unsupported sizes fail without a success
manifest; no partial review is called complete. Known deletion exclusions remove
only bodies used exclusively by excluded resources. Unrelated newer content and
shared hashes with a retained authorized reference remain intact. Required
objects must pass positive hash/size readback before admission opens. Interrupted
content-addressed puts may be settled by reconciliation under the same intent;
that does not authorize another native database replacement.

Reconfirmation uses the existing captain commands: explicitly revoke then
activate the membership, and revoke then grant each required service permission.
An already-active command no-op remains historical and grants no new authority.
The new canonical facts must follow the exact restored-history transition.

## Crash and causal checks

| Cut point | Required observable behavior |
| --- | --- |
| Before durable closure | No replacement dispatch; a saved but unadmitted preparation is discoverable and cannot change native phase. A fresh explicit prepare captures new evidence. |
| External anchor closed, original DB intact | All ordinary service/captain admission stays closed; resume only the same intent. |
| Utility dispatched, failed or acknowledgement lost | Retain entered custody; never infer abort or repeat replacement. Inspect the exact live fingerprint. |
| Replacement matches, receipt absent | Publish the same intent's canonical new-history receipt under owned writer exclusion. |
| Receipt committed, boot or anchor publication uncertain | Read back and settle the same history/cutoff; do not mint another generation or restore again. |
| Receipt committed, object publication uncertain | Keep ordinary admission closed. Verify or repeat only the same content-addressed puts; never replay native replacement. |
| Anchor READY but native/boot receipt differs | Deny admission. READY alone grants nothing. |
| All admission facts agree | Still deny stale token, unconfirmed membership/grants, old node and old pending work. |
| Missing current tail, conflicting archive or missing anchor | Recovery remains closed; first-slice disaster recovery is unsupported. |

The next native generation exceeds the captured departed generation, not merely
the restored backup's counter. Closure must fence already-open handles and
startup cleanup, not only HTTP login. No held SQL transaction spans model work.
Backup snapshot ownership has its own finite deadline; ordinary connection idle
timeouts cannot silently discard an exported snapshot during `pg_dump`.

Focused evidence includes real selected-home captain commands, verified-TLS
PostgreSQL, actual native archive/replacement, cohosted ID-schema survival,
new-history private reads after explicit membership reconfirmation, unadmitted
closure failure, lost native acknowledgment and interrupted object publication.
The native utilities ran inside the disposable PostgreSQL container through an
explicit test-only Docker transport: this proves native SQL utility behavior,
not production-host executable or utility TLS qualification. JWT checks used the
protocol issuer fixture, not a new Better Auth release proof. Native authority,
cohort, fingerprint and deletion-exclusion checks supply separate focused evidence.
No canonical release evidence, broad engine support, or production backup claim
follows from these R&D checks.

The earlier consolidated custody run passed **30 tests in 41.784 seconds**, with
no skips: six integrated captain/API cases and 24 filesystem/intent/object cases.
The disposable TLS fixture supplies `BRANESPACE_TEST_POSTGRES_TLS_ROOT`,
`BRANESPACE_TEST_POSTGRES_TLS_PORT` and the explicit test-only
`BRANESPACE_TEST_POSTGRES_TLS_CONTAINER`. Its private credential file is consumed
by the fixture, not copied into command arguments or evidence:

```sh
.venv/bin/python -m unittest discover \
  -s tests/integration/substrate/restore/custody -t . -v
```

Native adapter cases reside separately under `tests/integration/substrate/restore/native`;
they use `BRANESPACE_TEST_POSTGRES_ENV`, `BRANESPACE_TEST_POSTGRES_PORT` and, for
the real utility cases, `BRANESPACE_TEST_POSTGRES_CONTAINER`. Their focused runs
are recorded separately and were not represented as one exhaustive qualification.

## Independent personal recovery extension — review pending, 2026-10-10

Owner decision, 2026-10-12: **defer Branespace-managed backup/restore for personal
Core using a remote database**. It is outside this delivery and does not block
completion. The proposal below remains unaccepted future work; the deferral does
not select either restored-authority policy. Existing local SQLite backup behavior
and implemented managed enterprise recovery are unaffected. The personal archive
command continues to reject unsupported remote configurations rather than describe
a local-files-only archive as a coordinated remote Core backup.

This section is a source-backed proposal, not Accepted architecture or implemented
personal remote recovery. It preserves the owner's already selected same-deployment
restore policy: new history, complete review of newer/unresolved work and no replay
of effects. Personal use must remain independent of braneID and the database engine
must not choose the user's identity or authorization policy.

### Current implementation gaps

| Boundary | Current evidence | Required work |
| --- | --- | --- |
| Personal archive entry | `app/services/backups/admission.py` admits only the bundled local-file SQLite snapshot format. | Capture the selected Core plus required local configuration, objects and plugin-private domains under stopped-home custody; a remote Core dump alone is not a whole-home backup. |
| Startup history | `plugin_api/infrastructure/core_storage_v1.py` has no expected-history value; `app/runtime/storage/selection.py` does not compose personal external-anchor admission. | Carry an independently verified exact history through the selected factory and every method-owned session. Missing/conflicting external custody must keep startup closed. |
| Browser authority | `data_layer/postgresql/governance/identity/browser_bindings.py` explicitly rejects noninitial history. ADR-162 permits same-machine legacy snapshots to preserve bindings. | Decide the personal restored-authority policy before enabling fresh-history browser admission; retain canonical registration/revocation facts. |
| Permissions | Generic permission reads verify canonical grants, while the managed service separately enforces post-transition reconfirmation. | Make personal restored effect authority explicit under the existing permission owner; an old active projection alone cannot decide it. |
| Queued work | `data_layer/postgresql/agents/inputs/personal.py` explicitly requires initial history. | Introduce the personal current-history cohort and paused startup without rewriting prior queued/running facts or making them eligible for dispatch. |
| Native replacement | The present restoration factory and lease require the managed namespace and its explicit drain/barrier. | Add the personal stopped-home/native-exclusion implementation through the selected adapter; never manufacture a managed service or bypass its drain for a personal command. |

### Personal authority decision

Recommended: for the new history-based recovery flow on either SQLite or a server
database, require a fresh local browser pairing and explicit reapproval of effect
permissions before new work. Stable local principal, private ownership, historical
attribution and desired configuration survive. The local operating-system user
authorizes recovery and pairing; an online account is unnecessary. A fresh pairing
does not itself restore effect grants. Current-history queues start paused and need
an explicit Resume after authority is established.

Alternative: preserve only pairings and permissions positively proven current at
the captured pre-restore boundary, including later revocations. This needs an
explicit carry-forward authorization record and review; trusting the old backup's
active flags is insufficient. It reduces user reconfiguration at the cost of a
larger authority-transfer mechanism. The current source proves neither alternative
for personal new-history recovery.

This is consequential user-visible recovery behavior. ADR-175 currently limits its
new-history restore profile to managed deployments, and ADR-162 allows the older
same-machine behavior. Record the selected rule as bounded amendments to these
owners and the relevant ADR-173 authority language, with reciprocal metadata and
executable invariants. Do not allocate a new ADR number: ownership already exists.
The legacy snapshot format must not silently acquire new semantics or be presented
as a substitute for remote-Core recovery.

### Dependency order and evidence

1. Resolve the personal authority rule and update the governing decisions. Model
   the exact target identity, admitted history and closed recovery intent before
   adding another CLI or UI path.
2. Prove stopped-home capture of selected Core and local domains, including
   plugin-private consistency obligations and explicit vault exclusions. Publish
   only a complete, verified archive; retain independent provenance.
3. Prove same-deployment replacement, new-history publication and stale-session
   rejection through the selected storage ports on both native engines. Preserve
   missing-tail refusal, deletion exclusions and one entered replacement intent.
4. Complete local pairing, permission review, paused queue and explicit Resume
   through real CLI/HTTP/Shell interfaces. Prove old pairings, old grants, old
   queue entries and already-open handles cannot acquire unintended authority.
5. Exercise crash cuts between database, local payload, boot history and external
   anchor publication. Reconcile exact evidence without repeating database
   replacement or external work; then rehearse the full fresh-home workflow.

The causal dependency is: independent operator custody → closed admission and
complete current-tail capture → reviewed fixed intent → exact replacement and
local-domain verification → canonical/boot/external history agreement → selected
personal authority rule → explicit new-work admission. None of the later facts
can substitute for an earlier one. In particular, successful native restore does
not imply authority, an intact manifest does not prove live database replacement,
and a new browser pairing does not settle an old uncertain operation.
