# Identity and selected Core storage: workflow checklist

Baseline: 2026-10-12. Mode: R&D. This indexes delivery evidence and its broader
follow-up journeys, not architecture authority, a release receipt or an estimate
of engineering effort.
[ADR-173](../../adr/decisions/governance/ADR-173-stable-principals-and-private-resource-authority.md),
[ADR-174](../../adr/decisions/surfaces/ADR-174-managed-core-service-and-maintenance-authority.md)
and [ADR-175](../../adr/decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
remain authoritative. The [handover][handover], [combined plan][plan] and
[causal review][causal] supply the requirements and counterexamples indexed here.

The [coverage report][coverage] records detailed slice evidence; the
[implementation ledger][ledger] records chronology. Neither method presence nor
the number of passing tests measures completion of these user journeys.

Scope correction, 2026-10-12: additional completed-turn file-list, download and
reuse controls in the managed transcript are optional Shell enhancements, not
completion requirements for this goal. Existing artifact ownership, exact-version
references, content custody and selected-provider behavior remain in scope. The
unfinished controls experiment was set aside without changing those existing paths.

Completion clarification, 2026-10-12: the owner explicitly excluded final/full
release qualification from this goal. Finish the authorized implementation,
relevant focused R&D checks and adversarial review, then hand over for the owner's
manual testing on a fresh environment. Exhaustive release verification, source
freezing, release repinning, canonical artifacts and public production qualification
must not keep this goal open. This changes the completion gate, not the requested
features or the meaning of the evidence states below; known implementation gaps
remain visible. No release qualification is authorized by this clarification.

Managed scope decision, 2026-10-12: the owner selected **finish the first managed
profile and defer its further extensions**. Private conversations, model runs,
exact-version attachments and queues remain in this goal, with the already
implemented identity, maintenance, recovery and private-disclosure boundaries.
Managed tools/computer actions, Memory/Relevance, channels and schedules are
deferred (M09–M11). Their personal implementations remain in scope and supported
by the selected Core interfaces. Unexposed search and stream features are later
managed extensions; the existing history, file and polling responses must still
enforce current private authority. No deferred feature becomes enabled by this
scope decision. The owner separately deferred Branespace-managed backup/restore
for personal Core using a remote database (P22's PostgreSQL column). That feature
does not block this delivery; its authority policy remains a future design choice.
Existing local SQLite backup behavior and managed enterprise recovery stay in scope.

## Delivery closeout — 2026-10-12

The authorized R&D delivery is complete under the owner's scope decisions above.
The [final review and acceptance reconciliation][delivery-closeout] records the
implemented boundary, real-interface evidence, adversarial review and remaining
limits. The next step is the owner's manual testing on a fresh environment.

| Agreed deliverable | Delivery evidence |
| --- | --- |
| Optional identity and default offline personal SQLite | Stable local principal; no ID dependency; fresh SQLite CLI/browser and restart evidence. |
| Selectable Core persistence | All five Core implementations behind the supplied ports; native adapter and provider-boundary checks. Engine-specific internals remain in their adapters. |
| New-instance onboarding and credentials | Browser selection, OS-vault password custody, recoverable setup and restart. SQL Server remains visible but disabled when its native prerequisite is absent. |
| First private managed profile | Real ID/service/origin/browser rehearsals for private conversations, model runs, exact attachments and explicitly resumed queues, including three-user isolation. |
| Captain maintenance and managed recovery | Separate runtime/operator authority, interrupted maintenance repair, same-deployment restore review and new-history admission; no effect replay. |
| First ID and Registry integration | Shared ID implementation on Node/PostgreSQL and local Worker/native D1, separate OIDC relying applications, operator-provisioned accounts, session/key/recovery behavior. |
| Preserved personal backup | Public SQLite backup create/verify/restore and native identity/object readback; personal remote coordinated recovery is explicitly deferred. |

The wider checklist is retained instead of relabelling unrun work as passing.
P04/P23 and L02 include a broader combined fault/performance matrix than these
bounded rehearsals; the final review identifies no remaining demonstrated defect
blocking the selected delivery. G01's exhaustive per-operation/background evidence
catalog remains a deeper audit, beyond the completed provider-boundary refactor
and the reviewed managed authorization owners. G02 records the consolidated R&D
acceptance set and final review, not a newly run frozen whole-product suite.

I04 describes a future public hosted account experience: public signup, email
verification/recovery, GitHub/passkeys/MFA are not implemented by the first private
ID slice. I05 retains external-vendor and binding-change journey qualification;
the configured OIDC boundary does not imply compatibility with every enterprise
issuer. I06 retains remote deployment and future schema-upgrade qualification.
I07's project-license and shipped-component decisions remain required before
publication/customer delivery. None of those deployment or publication claims is
made by this R&D closeout. Core's five engines do not imply five ID engines.

## Reading progress

| State | Meaning |
| --- | --- |
| R — rehearsed | The linked evidence records this bounded journey through normal CLI/browser startup, real persistence and durable readback. Synthetic accounts/models may be used. |
| F — focused | Native persistence and the application, HTTP or CLI boundary have focused behavior evidence. This may use explicit test composition; the complete normal user journey has not been established by that evidence. |
| P — partial | Some steps have evidence, but the stated exit still has a known gap or unresolved failure. |
| O — open | No complete implementation or sufficient workflow evidence is recorded for the stated exit. This does not assert that every underlying component is missing. |
| D — deferred | The owner explicitly placed this extension after the current delivery. It is not implemented or enabled by this goal, and does not block its completion. |
| — | This particular workflow does not apply to that column. |

States describe **recorded evidence**, not a fresh run of every workflow against
today's working tree. Evidence dates and fixture limits remain in the linked
report. The PostgreSQL admission optimization has focused regression evidence
(L02), and P08 records a bounded PostgreSQL browser count/restart rehearsal. The
later complete SQLite browser-onboarding attempt exposed a terminal publication
failure. The [corrected fresh SQLite rehearsal][boundary-closeout] and
[complete PostgreSQL browser onboarding][postgres-onboarding] now complete P08
on both engines, including normal restart without replay. R is a bounded R&D rehearsal, not production
qualification. F is useful coverage, not a completed
browser journey. These states must not be collapsed into one “percent done.”

The tables form a finite baseline of known workflow families. The
[application consumer inventory][consumers] now enumerates the registered CLI,
local HTTP, managed HTTP and setup entrypoints. G01 remains partial pending their
detailed port, ownership and behavior-evidence traces, including background owners.
Add discoveries as named rows, with their reason and dependency, rather than
continuing an unmeasurable “remaining consumers” item or silently changing scope.

Baseline counts below count **workflow/profile cells**, not test cases or work
hours. There are 54 rows and 77 applicable cells because personal workflows have
separate SQLite and PostgreSQL columns. These are separate progress measures;
there is no defensible overall completion percentage from adding them together.
L04 was added after the routed/tool browser rehearsal exposed a completion-read
failure; it is a named finding within the existing interactive-workflow scope.
Its exit now spells out the active-approval outage case already retained in the
previous slice's remaining evidence requirements.
P25 was added during G01's source inventory to make existing contextual feedback
assessment coverage explicit. It was previously buried in captured-result and
Relevance evidence; this is an inventory correction, not new product scope.
The PostgreSQL usage discrepancy now has a native write-timeout diagnosis and a
corrected live count/restart rehearsal. Its P08 state moves from partial to
focused: authenticated TestClient configuration does not establish the complete
browser onboarding journey. The earlier SQLite screenshot and retained application
read show the expected counts. A later [full SQLite browser journey][sqlite-onboarding]
completed setup and generated once, but retained an `outcome_unknown` conversation
turn despite completed Job/Run facts. The [provider-boundary closeout][boundary-closeout]
reproduced the waiting-writer/readback lock cycle, corrected it through the selected
transaction interface and completed a fresh SQLite browser and restart rehearsal.
The [subsequent PostgreSQL proof][postgres-onboarding] completes browser model
configuration with native OS-vault password custody. Both P08 cells are rehearsed.
Neither engine's P08 evidence closes P23's broader interactive failures.

| Area | Rows | Rehearsed | Focused | Partial | Open | Deferred |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Personal Core | 25 | 7 | 36 | 4 | 0 | 1 |
| Managed deployment | 13 | 10 | 0 | 0 | 0 | 3 |
| ID / Registry | 7 | 0 | 3 | 3 | 1 | 0 |
| Latency / interactive failures | 4 | 2 | 1 | 1 | 0 | 0 |
| Final completion checks | 2 | 0 | 1 | 1 | 0 | 0 |
| Further engines | 3 | 0 | 3 | 0 | 0 | 0 |
| Total | 54 | 19 | 44 | 9 | 1 | 4 |

## Personal Core workflows

SQLite and PostgreSQL are independent implementations of the same contracts.
The checks observe the selected implementation's public behavior. No test needs
one adapter to inspect the other adapter's internals. Personal use, including a
personal remote database, requires no braneID account.

| ID | Observable workflow and exit | SQLite | PostgreSQL | Evidence and remaining boundary |
| --- | --- | --- | --- | --- |
| P01 | Initialize a new default home offline, create its private principal, start and restart without ID. | F | — | [Normal startup][startup], [offline identity][ledger]. Preserve this in G02's fresh combined rehearsal; an installed Homebrew release has not been qualified. |
| P02 | Select a remote database, enter passwords into owned OS-vault custody, Create, Continue and reopen that same Core. | — | R | [Native password setup][setup-proof], [normal startup][startup]. Full model setup, response and restart are P08/P23, not implied by storage setup alone. |
| P03 | Admit an exact storage-provider package; initialize, reopen and explicitly maintain it without ordinary feature-plugin activation. | F | F | [Package resources][packages], [native package admission][package-admission], [factory boundary][factories]. Retest the complete packaged user journey in G02. |
| P04 | Recover from interrupted setup, lost publication acknowledgement, locked credentials, wrong destination or incompatible provider without creating a replacement home. | P | P | [Setup custody plan][setup], [startup failures][startup], [package setup][package-setup]. The [completed PostgreSQL lost-response/handoff check](core-storage-execution.md#recovered-setup-handoff-and-principal-continuity--2026-10-12) verifies one Create, explicit recovery, normal Shell handoff and unchanged store/principal after Core restart. Other fault paths retain focused native evidence; the broader combined recovery matrix is not claimed as a full browser rehearsal. |
| P05 | Install/activate a plugin, change its settings and grants, restart, inspect it and disable/remove it through ordinary interfaces. | F | F | [Assembled server][server], [lifecycle CLI][plugin-cli], [settings CLI][settings-cli]. Final normal-startup lifecycle coverage belongs to G02. |
| P06 | Save/edit/select Profiles, defaults, response preferences and skills; retain captured Run configuration after later edits. | F | F | [Profile configuration][profiles], [preferences and skills][preferences], [debugger capture][debugger]. Managed Profile publication is a different authority boundary. |
| P07 | Create/read/update/delete a private conversation and inspect its messages, relations and provenance through HTTP/CLI after reopening. | F | F | [Conversation CLI][conversations], [capability provenance][provenance], [private-data evidence][ledger]. These personal checks do not establish managed disclosure. |
| P08 | Complete normal model/plugin onboarding, send a standard Agent prompt, see its reply and token counts, restart and read the same completed turn without replay. | R | R | The [corrected fresh SQLite rehearsal][boundary-closeout] and [complete PostgreSQL browser rehearsal][postgres-onboarding] cover browser storage/model/permission setup, one completed response with 16 tokens and normal restart retaining the same turn without another Agent generation. PostgreSQL passwords use native OS-vault custody. These supersede the earlier bounded and failed attempts for this exit while preserving their evidence. Optional observation failure still means unknown counts. Remaining general startup and latency work is recorded in P23/L01/L02. |
| P09 | Queue a second prompt, execute in order and retain both completed turn identities after restart. | F | R | [Fresh queue and restart][queue-browser], [conversation controls][controls]. The recorded browser journey covers completed work; inspection/cancellation and interruption faults have separate focused evidence. |
| P10 | Execute the supported contextual/instruction/unified response profiles and explicit response construction through their existing admission and custody rules. | F | F | [Explicit v2 construction][v2], [foreground CLI][foreground], [selected execution evidence][coverage]. Fixture-specific admission is not blanket profile qualification. |
| P11 | Configure and run a function-tool Profile; inspect native/remote/typed results and receipts, including uncertain outcomes without replay. | F | F | [Function-tool receipts][tool-receipts], [typed record service][typed-records], [selected launch][tool-launch]. External providers are fixtures where the evidence says so. |
| P12 | Review/approve/deny a tool operation in Web or remote-channel presentation; apply remembered consent and finite Run delegation within their bounds. | F | F | [Web approval][web-approval], [remote approval][remote-approval], [remembered consent][consent], [delegation][delegation]. No live messaging-provider qualification is claimed. |
| P13 | Run a native computer operation, request cancellation, inspect artifacts and preserve quarantined or unknown outcomes. | F | F | [Computer approval/execution][web-approval], [selected launch][tool-launch], [captured results][captured-results]. Complete normal browser execution remains part of G02. |
| P14 | Configure a connection and credential reference; register an OAuth client, authorize it, reopen, disconnect and delete the connection through its owner. | F | F | [Reviewed OAuth setup][oauth], [captured result service][captured-results], [composition evidence][ledger]. Storage-password setup is separately tracked by P02/P04. |
| P15 | Inspect completed/live Runs, Jobs, invocation provenance, turn steps and debugger history through CLI/HTTP with private scope preserved. | F | F | [Live Run inspection][runs], [model/turn causality][model-provenance], [Profile debugger][debugger]. These are reads of the captured selected history. |
| P16 | Observe Agent/index completion notifications, background work and usage counts; reload without repeating the underlying effect. | F | F | [Notifications/work visibility][notifications], [statistics][agent-stats]. Managed notification disclosure is not enabled by these personal checks. |
| P17 | Review/start/cancel a Memory Job, observe its status after remount and promote its private corpus result under existing custody. | F | F | [Memory Job evidence][ledger], [selected Agent execution][coverage]. Provider-owned corpus storage remains separate; coordinated recovery is P22. |
| P18 | Produce embeddings, query Relevance and inspect private spatial candidates through the selected read/write interfaces, including stale-history rejection. | F | F | [Embedding execution][embeddings], [Relevance admission][relevance], [spatial CLI][spatial-cli]. Interactive indexing/refresh behavior is separately unresolved in P23. |
| P19 | Read/write plugin domain records through admitted authority and disclose captured tool results after reopening, rejecting stale authority. | F | F | [Typed record service][typed-records], [captured results][captured-results]. No direct feature-plugin mutation of Core tables follows. |
| P20 | Admit a remote-channel message, run with its context/consent, return the private reply and recover an interrupted claim without replay. | F | F | [Remote-channel workflow][channels], [remote approval][remote-approval]. Synthetic channel/model transport; provider-specific external delivery is outside this evidence. |
| P21 | Configure routing/scheduling, trigger due work once, inspect it after restart and reject duplicate/stale dispatch or revoked authority. | R | R | [PostgreSQL rehearsal][scheduled-browser] and [corrected SQLite rehearsal][result-snapshots] complete one explicitly approved native command, retain one occurrence/turn after restart and make no extra model calls. Profile setup uses authenticated TestClient HTTP; scheduling, approval and restart inspection use the live Shell. SQLite task, queue, result and approval reads succeed during the corrected run. [Duplicate/restart][routed-scheduling] and [revocation][scheduled-workflow] retain their focused negative evidence. Active-approval outage recovery remains L04; managed scheduling remains M11. |
| P22 | Preserve the existing offline personal SQLite snapshot round trip, including its payload and credential exclusions; track coordinated personal remote recovery separately. | R | D | The [public SQLite CLI round trip][delivery-closeout] creates, verifies and restores a fresh personal home, preserves store/history/principal and configuration/object bytes, and starts no agent work. Three focused snapshot tests also cover plugin-private payloads, exclusions and existing-destination refusal. This preserves the existing local-file v1 policy; it does not claim new-history personal restoration or prove later execution safety after an arbitrary database rollback. The owner explicitly deferred Branespace-managed personal remote backup/restore; unsupported personal remote archive requests remain rejected. Operator-managed database backups are outside that coordinated feature. Managed recovery remains separate. |
| P23 | Finish onboarding and ordinary Shell use under concurrent catalog, Settings, approval and spatial-index reads without unexplained errors or recovery workarounds. | P | P | [Combined onboarding][onboarding], [background diagnosis][background]. L03/L04 now have their bounded recovery rehearsals. Resolve and replay the remaining startup/catalog and latency cases in L01/L02; a successful Agent reply alone does not close this row. |
| P24 | Change permissions or revoke browser/connection authority and prevent new stale reads/dispatch while retaining already accepted custody. | F | F | [Browser revocation][browser-revocation], [policy composition][policy], [consent][consent]. Carry the same negative cases into G02; managed revocation is M03/M05/M13. |
| P25 | Record, inspect, revise or clear a contextual usefulness assessment for a captured tool result; retain canonical history, exact retry receipts and conversation scope after reopening. | F | F | [Native captured-result and feedback evidence][captured-results], [application inventory][consumers]. Existing selected-source HTTP cases also cover host-bound actors, foreign contexts and query invalidation. These are focused native/application checks; the complete live browser assessment journey remains in G02. Managed feedback is not enabled by this evidence. |

## Managed deployment workflows

The currently admitted profile is `managed-core.model-only.v1`. Its real
PostgreSQL service and local origin nodes have bounded evidence. Passing personal
tests does not expose a local endpoint to teammates. M08 records the admitted
private history, object and attachment paths. M09–M11 are **deferred by the owner
and not enabled by the current profile**. Later consumers, including managed
search and streams, need scoped descriptors and evidence before exposure.

| ID | Observable workflow and exit | State | Evidence and remaining boundary |
| --- | --- | --- | --- |
| M01 | An administrator creates the designated service with restricted runtime roles, separate maintenance ownership and independent ID/Core namespaces. | R | [Managed walkthrough][managed], [native storage operation][managed-storage], [combined evidence][ledger]. PostgreSQL is the first proof; namespace mechanics remain adapter-owned. |
| M02 | A teammate explicitly joins the service, enrolls an origin node, signs in through the external browser and switches back to Personal without uploading personal history. | R | [Managed walkthrough][managed], [combined three-user evidence][ledger]. No shared SQL credentials are supplied to teammates. |
| M03 | X/Y/Z create/read their own conversations; guessed foreign IDs, wrong store/history and revoked membership fail before disclosure. | R | [Three-user evidence][ledger], [managed metadata workflow][managed]. Text/metadata coverage does not establish object/search/stream privacy in M08. |
| M04 | Send a managed model-only prompt with the selected Profile, execute on its enrolled origin, publish privately and read the completed reply. | R | [Selected-service rehearsal][ledger], [managed execution profile][managed]. Synthetic deterministic model. Origin-restart and lost-acknowledgement recovery are recorded in M13. Other effect types remain M09–M11. |
| M05 | Sign-out, expiry or restart pauses new queued starts; fresh login plus explicit Resume reopens them, while accepted work retains custody. | R | [Actual-ID browser queue lifecycle](core-storage-coverage.md#real-id-browser-queue-lifetime--2026-10-12) completes normal Shell/local HTTP, native Keychain and PostgreSQL checks for sign-out, real five-minute expiry and origin restart. Accepted work settles while waiting inputs stay paused; each new session needs explicit Resume. Four inputs complete with exactly four model calls and settled custodies. The [earlier HTTP/HTTPS composition][managed-queue] retains focused races, acknowledgement and other adapter-topology evidence. |
| M06 | Captains drain, upgrade and explicitly resume interrupted maintenance; duplicate services and incompatible clients cannot disclose or dispatch. | R | [Three-client maintenance rehearsal](core-storage-coverage.md#managed-maintenance-with-three-authenticated-clients--2026-10-12) completes actual ID/HTTPS/CLI setup, live drain, post-DDL interruption, wrong-target and old-binary refusals, exact repair and restart on disposable PostgreSQL. Existing and newly authenticated v1 clients retain private data; unsupported wire contracts fail before disclosure/dispatch. This is the declared v1 compatibility window across a storage-artifact upgrade, not a promise for unspecified releases. Live executor/partition behavior remains M13. |
| M07 | Capture, review and restore the same managed deployment into a new history; disposition newer/unresolved work before reopening and require fresh authority. | R | [Real-ID browser restore][managed-restore-browser] combines native PostgreSQL backup/restore, complete captain review, two private Shell clients, fresh node enrollment and explicit Resume. ID tables stay unchanged; stale authority is denied and uncertain historical work never replays. Native utility transport uses the owned container; host packaging and other engines' full browser journeys remain unqualified. [Focused recovery faults][restore-review] retain their separate evidence. Missing-tail recovery and cloning remain deferred. |
| M08 | Release the first managed profile’s private history, object bytes, attachment material and polled responses only under current scoped authority. | R | [Private history disclosure][private-disclosure] and [private artifact HTTP import/download](core-storage-coverage.md#managed-private-artifact-import-and-download--2026-10-11) verify owned service material, current membership/history, revocation, bounded bytes and lost-acknowledgement inspection on SQLite/PostgreSQL. Conditional headers cannot reuse earlier authority. [Native client and Shell file transfers](core-storage-coverage.md#managed-private-file-transfers-in-the-native-client-and-shell--2026-10-11) now have focused HTTPS, local HTTP and component evidence, including sign-out and receipt-expiry recovery. The [real-ID three-browser rehearsal](core-storage-coverage.md#real-braneid-and-browser-private-file-rehearsal--2026-10-11) now covers private transfers, foreign-file denial, expiry/revocation, sign-out and service/origin restart without repeated uploads. The [contextual service/origin slice](core-storage-coverage.md#managed-contextual-transfer-and-native-service-custody--2026-10-12) now passes seven native TLS scenarios on all five adapters, including one-time private material release, origin custody, revocation and late settlement. The [contextual queue slice](core-storage-coverage.md#managed-contextual-queue-promotion--2026-10-12) adds local HTTP and nine identical TLS queue scenarios on SQLite/PostgreSQL, preserving explicit Resume and one-time material release. Typed Shell queue inspection displays exact file versions and preserves them during text edits. The [Shell selection and real-ID attachment rehearsal](core-storage-coverage.md#managed-attachment-selection-and-exact-recipient--2026-10-12) now proves exact recipient confirmation, direct Send and explicitly resumed Queue with one exact delivery each; completed contextual text survives Refresh. Scoped search and stream-batch exposure are not enabled and belong to later managed extensions under the owner’s first-profile scope decision. Additional transcript file controls/reuse are optional Shell enhancements, outside this goal. R describes the linked bounded rehearsals, not a new run or broader managed eligibility. |
| M09 | Run managed native/remote tools and computer actions with private artifacts, scoped approvals, finite delegation and retained uncertain outcomes. | D | Deferred by the owner on 2026-10-12; not enabled by the first managed profile. [Managed execution requirements][plan]. Personal P11–P13/P19 are prerequisites, not managed exposure or privacy proof. |
| M10 | Run managed Memory/Relevance work and disclose private notifications/work views across restart and revocation. | D | Deferred by the owner on 2026-10-12; not enabled by the first managed profile. [Consumer requirements][plan], [Memory slice limit][ledger]. Personal P16–P18 are prerequisites; provider-private corpus custody must remain explicit. |
| M11 | Admit managed channels, routing and schedules with exact origin ownership, single dispatch and scoped disclosure after partition/restart. | D | Deferred by the owner on 2026-10-12; not enabled by the first managed profile. [Background-owner requirements][plan], [causal handoff cases][causal]. Personal P20/P21 do not satisfy managed admission. |
| M12 | An authorized administrator inspects the permitted audit metadata; administrator membership alone cannot read another user's private content. | R | [Real-ID captain inspection][operator-audit] and the [seven-family command map](managed-workspace-rd.md#inspect-permitted-operational-metadata) verify the independent local operator boundary, unchanged canonical history, private-data denial, issuer pause, membership revocation and drain on native PostgreSQL. Signed-role cases also pass on SQLite/PostgreSQL; M07 covers complete restore-review metadata. No remote admin API or private-content auditor role is admitted. Raw DBA/host/backup access remains outside application privacy guarantees. |
| M13 | Lose ID, service or database connectivity during reads/dispatch; reject new unverifiable authority and retain late/unknown effect evidence without replay. | R | [Three-browser partition and restart](core-storage-coverage.md#managed-browser-partition-and-origin-restart--2026-10-12) closes reads across service/ID/database loss. [Post-commit browser acknowledgement loss](core-storage-coverage.md#browser-post-commit-acknowledgement-loss--2026-10-12) now exercises normal Shell/local HTTP ownership: one committed model terminal, an unknown turn and unresolved custody survive service/origin restart and fresh sign-in, with one physical model call and six foreign-read denials. [Permanent native late-evidence coverage](core-storage-coverage.md#native-lost-acknowledgement-and-late-evidence--2026-10-12) preserves the unknown turn after revocation, rejects fresh work and prevents duplicate facts. This bounded model-only evidence does not admit M09–M11. |

## ID and Registry workflows

These consume identity through OIDC. Supporting a Core engine does not prove an
ID adapter for that engine. Official Workers/D1 and private Node deployments are
separate evidence targets. Personal Core remains independent of both.

| ID | Observable workflow and exit | State | Evidence and remaining boundary |
| --- | --- | --- | --- |
| I01 | Run the same ID revision on Worker/native D1 and Node/Docker; a separate relying app signs in and rejects confused issuer, subject and audience proofs. | F | [Actual ID implementation/verification][id], [Core/Registry integration][ledger]. Local workerd and private Docker evidence, not remote Cloudflare qualification. |
| I02 | Provision an account/client, sign in, inspect/revoke sessions, recover through the operator flow and restart with durable keys/state; private internal workflows work with internet blocked. | F | [ID operations and tests][id]. The selected first method is operator-provisioned email/password; email ownership is not verified. |
| I03 | Sign in to the real Registry through ID; retain a separate app session and existing publisher-domain identities without a second password database or implicit publishing rights. | F | [Registry HTTPS/D1 callback evidence][ledger]. Full Publisher Console membership/namespace and release-pipeline work is separate from this identity-integration exit. |
| I04 | Deliver the selected hosted account journey, including its verification, recovery and privileged-action protection, with the chosen email/sign-in integrations. | O | [ID's explicit current limits][id]. Public registration/verification/recovery are disabled; GitHub/passkeys/MFA are not implemented. Set the intended first hosted method/operations scope before expanding it. |
| I05 | Use an explicitly trusted enterprise issuer; preserve stable local principals across authorized identity bindings and keep personal/work contexts separate. | P | [Identity plan][plan], [managed authentication evidence][ledger]. Exact issuer/subject and token checks exist; a supported external enterprise issuer and complete binding-change journey still need evidence. |
| I06 | Back up/restore ID, rotate keys and upgrade its schema under its own operator, then verify relying-app behavior and Core's independent authority. | P | [Signing-key rotation](core-storage-coverage.md#id-signing-key-rotation--2026-10-12) and [independent ID restoration](core-storage-coverage.md#id-restoration-and-startup-schema-admission--2026-10-12) have focused Node/TLS-PostgreSQL and compiled Worker/native-D1 evidence. Recovery reconciles passwords with current external evidence, separately approves clients, retires restored authority and resumes a partial failure under closed maintenance. [Bounded client repair](core-storage-coverage.md#id-restored-client-repair-and-recovery-completion--2026-10-12) preserves independently proven owner/method bindings and retains fresh credentials before activation; separate completion verifies actual state and consumes the repair window. Core OIDC regressions preserve independent authority. [Encryption-secret rotation](core-storage-coverage.md#id-encryption-secret-rotation--2026-10-12) now has native interruption/resume, old-key retirement and public/confidential OIDC evidence with stable identity. Remote Cloudflare replacement and schema-upgrade/release rehearsals remain unverified. Client owner/method conversion and shared-resource policy repair are not admitted by this bounded recovery profile. Core database restore does not restore ID or revoke its issued tokens. |
| I07 | Prepare a distributable ID deployment with an agreed project license and reviewed shipped dependencies, container contents and notices. | P | [ID notices][id-notices], [ownership/limits][id]. Project license remains undecided; full shipped-component inventory and publication/customer-delivery review remain. No publication is authorized by this checklist. |

## Latency and unresolved interactive behavior

“Improve latency” must refer to named workloads. There is no agreed numerical
LAN/cloud latency budget yet. The following are measured R&D tasks, not a new
promise of an arbitrary response-time target. Retain sample count, environment,
model contribution and before/after behavior when updating them.

| ID | Observable workflow and exit | State | Evidence and remaining boundary |
| --- | --- | --- | --- |
| L01 | Complete concurrent onboarding/catalog/Profile-authority reads and Settings startup without the observed UI deadline/reload workaround. | F | [Current-source read samples](core-storage-coverage.md#current-startup-and-catalog-observation--2026-10-12) complete all 18 HTTP reads in three grouped samples of 3.50–3.69 s. The [focused normal-startup/restart browser check](core-storage-coverage.md#focused-postgresql-startup-restart-and-settings--2026-10-12) retains one completed turn, renews authority automatically and loads active Profiles/Settings without Refresh; its 141 captured post-recovery requests return 200. Initial Profile configuration uses authenticated HTTP. Two full-wizard attempts remain partial because their fixture budgets ended, not because a catalog timeout was established. This is bounded PostgreSQL evidence, not a controlled speedup, every-engine browser proof or release qualification. |
| L02 | Measure a standard Agent turn, reduce demonstrated redundant admission work, preserve fresh authority/history checks and repeat the normal workflow. | P | [Admission consolidation][admission-latency]: three instrumented samples per variant reduced median invocation time from 16.10 s to 15.07 s; 51 native regressions and 84 architecture checks passed. [Queue read admission][queue-read-admission] removes demonstrated writer contention from unchanged reads on both engines and adds a bounded PostgreSQL browser count/restart pass. Recovery enumeration still acquires a writer. Remaining invocation cost and a comparable whole-workflow latency measurement stay open. |
| L03 | Classify and resolve the remaining spatial 503/refresh behavior; distinguish legitimate pending/unavailable states and verify recovery in the live Shell. | R | [Fresh SQLite/PostgreSQL readiness rehearsal][related-readiness] completes the separate query, embedding-model and indexing grants through Settings. Each second conversation displays the first conversation's two messages after indexing catches up; normal Refresh retains the completed turn with exactly two Agent completions overall. Missing indexes remain unavailable and active builds remain pending. The [earlier Refresh correction][conversation-refresh] retains its viewport and keyboard evidence. Synthetic local model; storage/Profile configuration used authenticated test setup. General catalog errors and latency remain P23/L01/L02. |
| L04 | Complete an approved scheduled tool turn while task, queue and approval reads remain available; preserve terminal state without needing a restart to recover reads, including recovery from temporary storage loss during active approval. | R | [Presenter recovery][presenter-recovery] and [result snapshots][result-snapshots] correct persistent page rejection and nested-reader contention. [Active approval evidence][active-approval] covers a pending native computer operation. [Combined SQLite][review-browser] and [PostgreSQL][postgres-review-browser] browser journeys cover typed, file-read and disclosure reviews across native storage interruptions, with unchanged commitments/deadlines, explicit decisions, one completed turn and no reload. Failed reads remain unavailable until recovery; explicit Refresh recovers an interrupted observer. The scheduled handoff now exposes exact pending publication without credentials or resubmission. Synthetic model and disposable data; unavailable decisions are never replayed. Broader P23/L03 and managed M09/M11 remain separate. |

## Completion checks and broader engine targets

| ID | Observable workflow and exit | State | Evidence and remaining boundary |
| --- | --- | --- | --- |
| G01 | Map every in-scope application read/write/effect entrypoint to its supplied ports, workflow ID, owner/private scope and positive/negative evidence. | P | [Application inventory][consumers] enumerates 222 CLI paths, 316 local HTTP, 31 managed HTTP and 9 setup routes, plus the native OIDC callback and 130 background/offload candidate sites. All registered entries have source handlers and workflow-family assignments; the local HTTP families identify their surface ports. The [completed provider-boundary scan and consolidated tests][boundary-closeout] remove the remaining direct Core SQLite paths, including the executable plugin scan. Detailed per-operation ownership/effect evidence and background custody classification remain; this wider audit is not equivalent to the native-import gate. The method inventory does not close it. |
| G02 | Close the selected delivery with fresh personal and three-user managed workflow evidence, durable readback, failure scenarios and adversarial review. | F | The [final acceptance reconciliation][delivery-closeout] combines the completed fresh SQLite/PostgreSQL onboarding/restart, real-ID private managed rehearsals, native adapter/failure checks and current-source boundary review. The final SQLite backup and PostgreSQL lost-response/handoff checks close their named uncertainties. This is a consolidated bounded R&D acceptance set, not a new single-run whole-product or frozen-source qualification. Wider matrix limits remain visible in their rows. |
| E01 | Implement/admit Oracle through the same Core interfaces and exercise native lifecycle, transaction, failure and deployment behavior. | F | [Completed implementation batch](core-storage-coverage.md#oracle-implementation-batch-in-progress--2026-10-11): Oracle is selectable for personal Core and the bounded managed model service. All 309 statements/89 tables install; 481 distinct Oracle/setup checks pass after targeted repairs, including history, recovery, catalog and authorization contracts. Fresh factory and HTTP password setup pass over native TCPS with isolated vault storage. Packaging and adversarial checks pass. A full Oracle browser/model journey and production topology are not qualified by this focused evidence. |
| E02 | Implement/admit SQL Server through the same Core interfaces and exercise native lifecycle, transaction, failure and deployment behavior. | F | [Completed native batch](core-storage-coverage.md#mysql-and-sql-server-implementation-batch--2026-10-12): SQL Server 2025 is selectable for personal Core and the bounded managed service. All 408 statements/89 tables install; 231 contract/setup cases pass after targeted repairs. HTTP password setup, runtime-only restart, strict TLS, native recovery and adversarial checks pass. Full browser/ID journeys, other server versions and production topology are not qualified. |
| E03 | Implement/admit MySQL through the same Core interfaces and exercise native lifecycle, transaction, failure and deployment behavior. | F | [Completed native batch](core-storage-coverage.md#mysql-and-sql-server-implementation-batch--2026-10-12): MySQL 8.4 is selectable for personal Core and the bounded managed service. All 519 statements/89 tables install; 227 contract/setup cases pass after targeted repairs. HTTP password setup, runtime-only restart, verified TLS, native recovery and adversarial checks pass. Full browser/ID journeys and production topology are not qualified. |

The three broader engines are separate deliverables. They do not change whether
SQLite/PostgreSQL workflows work, and they must not disappear from the overall
goal merely because the PostgreSQL method inventory is complete.

## How this checklist stays measurable

For each completed slice, update the affected row, its evidence and remaining
exit together. Record the exact real interface, engine/profile, command or
rehearsal, source coordinates, outcome and fixture limits in the coverage report
or ledger; retain failures and state which corrected rerun supersedes them.
Temporary evidence paths alone are not durable documentation: summarize the
result and its limits in the repository.

Dependencies are visible: personal composition feeds G01; P08/P23 depend on the
remaining latency findings; M07's real-ID restore evidence feeds G02. M08 covers
the admitted private disclosure paths; M09–M11 are deferred and require separate
scoped admission before later exposure. I06 is independent of Core restoration.
G02 records the selected delivery's final acceptance review. Any material scope
deferral must be explicit, not a change from O to “done.”

Explicit later features remain outside the initial workflow denominator:
collaborative conversations/shared agents, automatic failover, federation/SCIM,
the Registry scanning/publication pipeline, deployment cloning/transfer and
missing-tail disaster recovery. Current development data needs no migration.
Release qualification, public deployment and customer distribution have their
own approval and evidence requirements. The owner's 2026-10-12 clarification
places full release qualification outside this goal; its absence is not a
completion blocker. The owner's subsequent fresh-environment manual test is a
handoff step, not permission to present unimplemented behavior as complete.

[handover]: core-storage-handover.md
[delivery-closeout]: core-storage-coverage.md#final-rd-delivery-review--2026-10-12
[private-disclosure]: core-storage-coverage.md#managed-private-disclosure-and-origin-provider-contract--2026-10-11
[plan]: identity-shared-core-plan.md
[causal]: identity-shared-core-causal-review.md
[coverage]: core-storage-coverage.md
[consumers]: core-storage-consumers.md
[boundary-closeout]: core-storage-coverage.md#core-provider-boundary-cleanup-and-verification--2026-10-11
[postgres-onboarding]: core-storage-coverage.md#fresh-postgresql-onboarding-and-approval-polling--2026-10-11
[sqlite-onboarding]: core-storage-coverage.md#full-sqlite-browser-onboarding-failure--2026-10-11
[usage-correction]: core-storage-coverage.md#p08-token-usage-evidence-correction--2026-10-11
[queue-read-admission]: core-storage-coverage.md#queue-read-admission-and-postgresql-usage--2026-10-11
[conversation-refresh]: core-storage-coverage.md#conversation-refresh-and-spatial-readiness--2026-10-11
[review-browser]: core-storage-coverage.md#live-typed-and-file-approval-recovery--2026-10-11
[postgres-review-browser]: core-storage-coverage.md#postgresql-live-review-recovery-and-scheduled-handoff--2026-10-11
[ledger]: core-storage-execution.md
[startup]: core-storage-coverage.md#previous-independent-postgresql-startup-evidence
[setup]: core-storage-setup.md
[setup-proof]: core-storage-coverage.md#previous-independent-postgresql-setup-evidence
[packages]: core-storage-coverage.md#packaged-adapter-resources-rd--2026-10-10
[package-admission]: core-storage-coverage.md#native-infrastructure-package-admission-rd--2026-10-10
[factories]: core-storage-coverage.md#infrastructure-factory-boundary-rd--2026-10-10
[package-setup]: core-storage-coverage.md#native-setup-for-packaged-adapters--2026-10-10
[server]: core-storage-coverage.md#latest-assembled-server-evidence
[plugin-cli]: core-storage-coverage.md#selected-plugin-lifecycle-cli--2026-10-10
[settings-cli]: core-storage-coverage.md#selected-plugin-settings-cli--2026-10-10
[profiles]: core-storage-coverage.md#saved-profile-configuration-evidence
[preferences]: core-storage-coverage.md#latest-preferences-skills-and-token-usage-evidence
[debugger]: core-storage-coverage.md#selected-profile-debugger-history-and-capture--2026-10-09
[conversations]: core-storage-coverage.md#selected-conversation-cli--2026-10-10
[provenance]: core-storage-coverage.md#selected-capability-result-recording-and-provenance--2026-10-10
[agent-stats]: core-storage-coverage.md#agent-native-statistics-through-selected-runtime--2026-10-11
[queue-browser]: core-storage-coverage.md#fresh-postgresql-agent-queue-and-restart--2026-10-11
[scheduled-workflow]: core-storage-coverage.md#normal-scheduled-workflow--2026-10-11
[routed-scheduling]: core-storage-coverage.md#normal-routed-scheduling-and-transport-cleanup--2026-10-11
[scheduled-browser]: core-storage-coverage.md#routed-scheduled-native-tool-browser-rehearsal--2026-10-11
[presenter-recovery]: core-storage-coverage.md#presenter-recovery-after-a-temporary-binding-read-failure--2026-10-11
[result-snapshots]: core-storage-coverage.md#result-read-snapshots-and-scheduled-sqlite-recovery--2026-10-11
[active-approval]: core-storage-coverage.md#active-computer-approval-and-job-credential-recovery--2026-10-11
[prepared-review]: core-storage-coverage.md#prepared-typed-tool-review-observation-recovery--2026-10-11
[artifact-review]: core-storage-coverage.md#two-stage-artifact-approval-observation-recovery--2026-10-11
[controls]: core-storage-coverage.md#remote-conversation-controls--2026-10-11
[v2]: core-storage-coverage.md#verified-explicit-v2-response-construction
[foreground]: core-storage-coverage.md#verified-cli-foreground-execution
[tool-receipts]: core-storage-coverage.md#selected-function-tool-cli-inspection-and-receipts--2026-10-09
[typed-records]: core-storage-coverage.md#latest-live-typed-tool-record-service-evidence
[tool-launch]: core-storage-coverage.md#selected-function-tool-launch-and-operational-reporting--2026-10-10
[web-approval]: core-storage-coverage.md#verified-web-computer-approval-slice
[remote-approval]: core-storage-coverage.md#previous-remote-channel-tool-approval-evidence
[consent]: core-storage-coverage.md#latest-remembered-consent-evidence
[delegation]: core-storage-coverage.md#latest-finite-run-delegation-evidence
[captured-results]: core-storage-coverage.md#latest-captured-tool-result-evidence
[oauth]: core-storage-coverage.md#previous-reviewed-oauth-client-setup-evidence
[runs]: core-storage-coverage.md#selected-live-http-run-inspection--2026-10-09
[model-provenance]: core-storage-coverage.md#selected-model-provenance-causality-and-turn-step-inspection--2026-10-10
[notifications]: core-storage-coverage.md#previous-personal-notification-and-work-visibility-evidence
[embeddings]: core-storage-coverage.md#selected-embedding-execution-and-fact-persistence--2026-10-10
[relevance]: core-storage-coverage.md#selected-relevance-sessions-and-write-admission--2026-10-10
[spatial-cli]: core-storage-coverage.md#private-one-shot-spatial-cli-storage--2026-10-10
[channels]: core-storage-coverage.md#verified-remote-channel-slice
[snapshot]: core-storage-coverage.md#personal-local-file-snapshot-admission--2026-10-10
[onboarding]: core-storage-coverage.md#combined-onboarding-rd--2026-10-10
[background]: core-storage-coverage.md#background-response-classification--2026-10-11
[browser-revocation]: core-storage-coverage.md#complete-browser-revocation-for-origin-changes--2026-10-10
[policy]: core-storage-coverage.md#latest-policy-startup-and-composition-evidence
[managed]: managed-workspace-rd.md
[managed-storage]: managed-core-storage-rd.md
[managed-queue]: core-storage-coverage.md#latest-managed-queue-composition-evidence
[restore]: managed-core-restore-rd.md
[managed-restore-browser]: core-storage-coverage.md#real-id-browser-managed-restoration--2026-10-12
[operator-audit]: core-storage-coverage.md#administrator-inspection-with-real-id--2026-10-12
[related-readiness]: core-storage-coverage.md#spatial-readiness-and-related-message-recovery--2026-10-12
[restore-review]: core-storage-coverage.md#recovery-boundary-review-and-current-schema-rehearsal--2026-10-10
[id]: ../../../../branespace_web/apps/id/docs/README.md
[id-notices]: ../../../../branespace_web/apps/id/docs/THIRD_PARTY_NOTICES.md
[onboarding-latency]: core-storage-coverage.md#onboarding-read-latency-rd--2026-10-10
[catalog-sharing]: core-storage-coverage.md#shell-catalog-sharing-rd--2026-10-10
[admission-latency]: core-storage-coverage.md#fresh-session-admission-consolidation--2026-10-11
