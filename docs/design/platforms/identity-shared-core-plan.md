# braneID and shared Core storage: review plan

Date: 2026-10-05

Status: non-authoritative design record. The owner authorized R&D implementation
on 2026-10-05 after the causal review. ADR-173/174/175 now govern their respective
boundaries. Follow the [implementation ledger](core-storage-execution.md) for
current evidence; the original proposals below are not implementation claims.
This incorporates the owner's enterprise identity requirement into the
[storage feasibility proposal](core-storage-feasibility.md) and
[handover](core-storage-handover.md). Accepted ADRs remain authoritative.
Owner clarification, 2026-10-05: use the trusted workspace service direction;
keep first-slice user data private and defer collaborative features. Core storage
remains engine-independent, and braneID remains optional. The service deployment,
administration and upgrade mechanisms below are proposals pending ADR work.
The subsequent [causal and transition review](identity-shared-core-causal-review.md)
adds explicit disclosure, maintenance, evidence-intake and revocation constraints.
Its executable abstraction is planning evidence, not runtime verification.

### Completion scope selected by the owner — 2026-10-12

Finish this goal with the working first managed profile: private conversations,
model runs, exact-version attachments and queues, plus its identity, private
disclosure, administration, maintenance and same-deployment recovery boundaries.
The owner explicitly deferred managed tools/computer actions, Memory/Relevance,
channels and schedules. Their personal workflows continue to use selected Core
storage. Later managed search and stream exposure require their own scoped
admission; no unavailable feature is implicitly enabled by this decision.

This bounds delivery without changing ADR-173/174/175 authority or reducing the
five-engine Core adapter target. Full release qualification is also excluded from
this goal; the owner will manually test a fresh environment after implementation,
focused checks and adversarial review. The current [workflow checklist](core-storage-workflows.md)
distinguishes deferred extensions from implementation gaps and evidence limits.
Historical stage and remaining-work text below does not override this later scope.

The owner separately deferred Branespace-managed backup/restore for personal Core
using a remote database. This extension is outside the current delivery; operator
database backups are not represented as a Branespace-coordinated home restore.
The future local pairing/permission policy remains unaccepted. Existing local
SQLite backup behavior and the managed same-deployment recovery slice remain in scope.

The [final R&D delivery review](core-storage-coverage.md#final-rd-delivery-review--2026-10-12)
now closes that selected implementation scope. It records native five-engine
evidence, the first private ID/managed service journeys, preserved local backup
and adversarial review. Historical proposed choices and wider qualification work
below do not reopen this delivery. Public ID account methods, project licensing
before distribution and unqualified deployment variants retain their stated limits.

### ID restoration: owner decision and bounded implementation, 2026-10-12

The owner chose password preservation only after reconciliation with independent
current-state evidence. ADR-173 now owns that rule. The native PostgreSQL rollback
counterexample revived an old password, a revoked browser session and a consumed
authorization code; stable issuer/account IDs alone did not prevent it.

The first implementation uses a separate protected operator journal captured from
the current ID namespace while all ID writers and ingress are excluded. It binds
the exact issuer, runtime target and configuration, and retains credential/account
and client/resource fingerprints rather than passwords or reusable tokens. After
native restore, reconciliation preserves only unchanged credential bindings;
conflicting accounts require the existing operator password-recovery flow. Clients
also need explicit selected-ID approval against current registration/resource
evidence. Sessions, one-time credentials, token rows, consent and signing keys are
retired. Reconciliation leaves a closed repair window. Supported clients can be
explicitly repaired only when the restored and independently captured client
identity, owner and authentication method match. Confidential-client secrets are
rotated and durably retained before activation; native clients keep public PKCE.
A separate completion command verifies every approved registration and retires
temporary operator sessions before consuming that window. A completed journal
cannot authorize another repair or restore.

This is a same-deployment, closed-maintenance procedure. The journal must remain
outside the backup/restore set; a timestamp cannot prove it is the latest state.
The operator/platform owns writer exclusion and retained-state freshness. Service
maintenance configuration remains outside ID's database. Missing evidence or an
interrupted reconciliation keeps service admission closed; no automatic reopen,
disaster reconstruction, issuer clone, or immediate cached-token revocation is
claimed. Native database tools own backup replacement and schema migration;
shared Better Auth adapter operations own credential reconciliation. PostgreSQL
and D1 need separate native rehearsals through the same operator policy.

The causal admission condition is conjunctive: independent current capture plus
matching restored credential/account facts permits password preservation; current
client/resource facts plus explicit approval permits client reopening. Neither
condition alone admits a login while maintenance remains closed. Any failure
removes admission, rather than restoring authority from the older database.

### ID encryption keys: bounded operation, 2026-10-12

The existing ID credential owner now provides planned encryption-secret rotation
through explicit protected versioned keys and the pinned library's cryptography.
Closed-maintenance rewrapping preserves accounts, clients and signing keys; it
verifies current-key decryptability before the operator retires overlap. Native
PostgreSQL and D1 interruption/resume and real OIDC behavior are recorded in the
[coverage report](core-storage-coverage.md#id-encryption-secret-rotation--2026-10-12).
Old ID cookies require fresh sign-in. Already issued codes/tokens retain their
normal lifetime; this does not claim emergency revocation or renew Core authority.
Pairwise identities and external-provider credential storage remain unadmitted by
this bounded operation. The complete key configuration is part of restoration's
independent evidence binding, so rotation cannot silently change an open restore.

### Managed attachments: current implementation boundary, 2026-10-12

The service now admits the existing text and exact-version contextual Agent
profiles through separate negotiated contracts. M08 composes ADR-136's contextual
contract with ADR-173 private ownership and ADR-174 enrolled-origin custody.
Private file import remains distinct from attachment/model disclosure consent.
There is no new identity system, generic storage RPC or human credential in an Agent.

The origin executor, canonical acceptance, native client and durable origin
custody now carry `agent.run.single_move.contextual.v1`. The first acknowledged
acceptance response contains transient verified material; duplicate receipts
contain only status, never a second assignment or material release. Current
service and origin authority still gate the single model child. The
[service/origin evidence](core-storage-coverage.md#managed-contextual-transfer-and-native-service-custody--2026-10-12)
covers all five native adapters. The [queue composition](core-storage-coverage.md#managed-contextual-queue-promotion--2026-10-12)
now has local HTTP and native TLS evidence on SQLite/PostgreSQL, with typed Shell
inspection of selected file versions. The [Shell selection evidence](core-storage-coverage.md#managed-attachment-selection-and-exact-recipient--2026-10-12)
adds private upload, exact model-recipient display and fresh consent for Send and
Queue. Real ID, a PostgreSQL service and a SQLite origin complete both browser
paths with exact bytes, explicit queue Resume, one model call per turn and settled
custody. Scoped search and stream batches remain unfinished in M08. Additional
transcript file controls/reuse are optional Shell enhancements, not completion
requirements for the storage/identity goal.

The queue composition preserves the object-backed command and exact origin
arm. Its additive `managed-contextual-inputs.v1` transport carries bounded exact
selectors and consent; only first promotion may return the existing contextual
assignment. Plain text commands retain their original encoding and contract.
Enqueue checks current private material ownership; promotion checks it again
under the canonical acceptance transaction. Text edits preserve the captured
material and recipient. This extends existing ADR-134/136/173/174 owners without
a new state machine or durable choice: the admission gate's novelty and stability
tests do not justify a numbered ADR for this transport/composition step.
The private recipient-read endpoint returns the exact current model authority and
its digest for the selected preset revision. The native client verifies that pair;
the Shell displays it before confirmation. Enqueue/acceptance and the origin
assignment each compare the captured digest, so a changed recipient cannot inherit
that confirmation. Recipient reads grant neither file access nor model authority.

The implementation preserves this causal order:

1. Fresh human admission displays the current recipient and selects exact owned
   versions. Explicit confirmation captures that recipient digest. Queue expiry/sign-out still prevents unaccepted starts until fresh
   sign-in and explicit Resume.
2. Canonical acceptance binds those selectors, recipient, consent, node and
   attempt. Retrying its key inspects the same receipt and cannot redispatch.
3. Before bounded material release, the service rechecks current namespace,
   history, membership, private ownership, exact accepted relations and model
   authority, and verifies the content digest and size. Only the exact enrolled
   origin receives these bytes; it gets no directory/catalog access.
4. The origin verifies the acknowledged recipient against the captured digest
   before invoking the registered contextual Engine with transient material.
   Before the model effect, current service dispatch and origin provider/grant
   checks must still pass. The Engine cannot replace or omit selected artifacts.
5. Independent prior-attempt authority admits evidence after ordinary authority
   expires, without granting another release, dispatch or retry.

Already accepted work retains custody after human expiry; this follows the
owner's existing lifetime choice. Every later release still requires current
Core authority. Revocation committed before its authorization point denies it;
bytes already released cannot be recalled. Prior-attempt credentials alone never
authorize content disclosure. These are existing boundaries, not a request for a
second owner decision about sign-out.

The text wire retains its 256 KiB exchange limit. The separate
`managed-origin-contextual.v1` contract permits 24 MiB JSON model bodies/responses
and a 34 MiB isolated-worker envelope, sufficient for eight artifacts/16 MiB
aggregate plus base64 and control overhead. Ordinary contextual commands retain
the small request limit. Large model-start/evidence messages authenticate exact
node/attempt headers before body intake, then repeat operation authority checks
after parsing. No separate reusable download authority is minted by acceptance.
Prior-attempt intake needs no continuing login or readable source object.

This slice verifies unknown/changed versions, byte/metadata substitution, current
membership revocation, duplicate receipts, lost dispatch acknowledgements and
late evidence after attachment loss. Raw material enters neither events nor
origin custody records. The full 16 MiB bound has a real TLS transport check;
canonical native workflows use a 369,000-byte synthetic file. The queue adds
360,000-byte material and explicit sign-out/Resume, lost-acknowledgement and
material-substitution checks. Shell intent capture, changed-recipient refusal,
context/conversation switches, late uploads and failed-selection refusal now have
focused evidence. The combined browser journey uses 44-byte and 384,000-byte
files. Completed contextual text remains readable under current private authority
without fetching artifact bytes. Additional completed-version transcript controls
are outside this goal's completion requirements.

ADR admission review: the real consumer is M08; ownership, trust, canonical
truth and effect rules are already assigned by ADR-136/173/174. Deferral or a
different bounded transfer encoding changes implementation scope, not those
owners. No independent durable choice or new decision number is justified for
the origin/transfer composition or adapter owner-thread correction. Any later
transfer mechanism that requires broader authority must
return to the register's amendment process before implementation.

## 1. Confirmed requirements and proposed choices

Confirmed:

- Personal Core remains local-first, with bundled default SQLite and no online
  account requirement. Installing with `brew install branespace` and selecting
  local SQLite must require neither braneID registration nor an ID/server process.
  This work concerns new instances, not migration of current development data.
- The Core storage interface supports replaceable implementations, targeting
  SQLite, PostgreSQL, Oracle, SQL Server and MySQL. PostgreSQL is an initial
  proving backend, not a required engine or an architectural dependency.
- X, Y and Z must be able to run Branespace on their own computers using a
  common enterprise database. Ownership and authorization must distinguish them.
- The owner agrees with a trusted workspace service mediating that access.
  Users choose whether to join; joining does not upload existing personal data.
- Conversations and other user data stay private. Collaborative conversations,
  shared agents and human/agent teamwork are later features, not first-slice scope.
- ID is a fourth independently deployable public-web application. The selected
  implementation candidate is Better Auth, with OIDC for relying applications.
- ID must support official Workers/D1 and private Node/Docker deployments from
  one source tree. Official ID, self-hosted ID and direct enterprise OIDC must
  remain viable; an enterprise must not need our public identity service.
- Prefer cohosting private ID and Core in the same enterprise database.
  Authentication, publishing rights and Core resource authority remain distinct.
- Preserve unrelated source work. Do not deploy, provision paid infrastructure
  or initialize Git. Implementation follows the owner's subsequent authorization
  and Accepted ADRs, not this design document alone.

Proposed, not confirmed: a designated headless Core service governed by deployment
administrators; the exact upgrade/compatibility and audit rules; PostgreSQL as the
first cohosted private ID/Core proof; GitHub plus an invited local login method;
and the exact principal/space representation below. Shared infrastructure does
not imply shared user data, elected desktop leadership or automatic failover.

## 2. Current source evidence

| Area | Observed implementation | Consequence |
| --- | --- | --- |
| Public web | `branespace_web/package.json` has `apps/*` and `packages/*`; applications are `site`, `docs`, `registry`, using SolidJS/Vite and Worker entrypoints | `apps/id` fits without moving repositories or changing frontend framework |
| ID intent | `branespace_web/docs/PROJECT_PLAN.md`, section 1.5, already describes optional braneID and an OIDC-consuming registry | Reuse the intent; supersede its optional GitHub-only registry-account detour |
| Registry | `apps/registry/migrations/0001_initial.sql` contains publishers, plugins, versions and release signatures; `src/worker/index.ts:215` refuses publisher writes with `501 publisher_api_not_implemented` | Publisher metadata is not authenticated membership; preserve publisher/plugin IDs |
| Auth implementation | No implemented ID application or Better Auth/OIDC login dependency was found in the inspected web workspace | Existing account/publish presentation must not be mistaken for authentication |
| Web governance | The supplied web folder is not a Git repository; no applicable AGENTS.md or project-root license was found | Do not initialize Git or infer a license. Agree project licensing before publication/customer delivery |
| Core identity | [baseline schema](../../../branespace/data_layer/sqlite/migrations/substrate/0001_baseline.sql) has event actor text, global branes/jobs/runs, no human ownership or space boundary | Attribution alone supplies neither ownership nor access control |
| Browser authority | [browser-binding schema](../../../branespace/data_layer/sqlite/migrations/governance/0041_local_shell_browser_bindings.sql) fixes the actor to `local.node.operator`; ADR-040 expressly says its bearer is not user identity | Preserve local browser/device custody, add authenticated principal context deliberately |
| Concurrent runtimes | [worker startup](../../../branespace/app/server/features/agents/agent_sessions/worker.py) calls [turn recovery](../../../branespace/app/services/agents/sessions/lifecycle/turn_state.py), which scans all running turns | Starting Y can mark X's live turn `outcome_unknown`; user columns cannot fix this |
| Local material | Sessions read content from the local home object store; plugin releases, private stores and vaults have local custody | A shared SQL row does not make its objects, provider code or credentials available on another machine |

These are source observations, not results from running a shared installation.
The dirty Core tree includes scheduling, queues, approvals and runtime recovery;
those paths are mandatory regression consumers, not work to overwrite.
The public-web architecture currently calls Registry its only persistence owner;
that statement needs an explicit update when ID is introduced.
The Registry's `AccountPage.tsx` and `PublishPage.tsx` are disabled placeholders.
Its public `src/worker/http.ts` uses public caching and wildcard CORS: identity
responses need separate private/no-store, origin and CSRF handling. Existing
`apps/site/public/oauth/client-metadata.json` describes a native MCP OAuth client,
not a braneID issuer or existing user database. Do not repurpose it.

Wildcard workspaces already admit ID, but root build/typecheck scripts and
`tsconfig.json` enumerate the current apps and need explicit ID integration.
The future implementation must add local-secret exclusions before introducing
`.env`/`.dev.vars`, and must not copy automatic branch-deploy/remote-migration
workflows unchanged for identity data. Existing mixed file/directory layouts
need narrow recorded exceptions or a compliant new ID layout under the skill;
they do not authorize an unrelated web reorganization.

## 3. Selected enterprise direction and considered alternatives

There are three materially different products:

| Topology | What it provides | Costs and limits |
| --- | --- | --- |
| Direct local Cores, shared Core tables | Literal DB connection onboarding, multiple clients over one dataset | Needs database-enforced authenticated identity, protected canonical operations, row access, multi-runtime coordination and engine-specific enforcement |
| Local Cores plus a trusted workspace service | Each teammate retains local Core; a service mediates shared resource access and holds enterprise DB credentials | New authenticated remote contract, server operations and bounded local execution/delegation are real architecture work |
| Direct local Cores, isolated per-user namespaces | Several users share one physical database with separately restricted database roles | Private datasets only; does not deliver shared conversations or concurrent runtimes in one namespace |

The owner selected the trusted workspace service direction. Proposed realization:
an administrator provisions a designated, normally always-on Core deployment on
a LAN server or VM. It reuses Core's domain rules, persistence contracts and
capability policy. `app/server` composes the process, inbound surfaces implement
the authenticated protocol, and concrete storage providers implement the chosen
engine. The kernel does not gain engine-specific SQL or deployment orchestration.
This is a deployment role in Core, not a second implementation of Core policy.

Local Cores retain personal state and explicit local execution ownership. The
administrator selects the enterprise database backend and secret references;
teammates join a trusted service address and authenticate, without receiving its
database credentials. Personal or independent installations can still select
their own local/remote database adapter. A server outage makes its enterprise
context unavailable while independent local personal use remains available.

In that branch, shared canonical state belongs to the workspace service's Core
authority. Local Cores retain personal data and node-specific execution custody;
they do not maintain competing writable mirrors of the shared ledger. Remote
commands, admission, executor dispatch, cancellation and result settlement need
accepted kernel-mediated contracts and concrete provider/transport adapters.
No offline shared-write queue or automatic synchronization is proposed. For the
first enterprise-content slice, the service can own a protected object-store volume
behind authorized operations, reusing the existing object-store port. That is
a new remote access boundary, not an implicit file share or local cache.
Here, shared state means common infrastructure holding separately protected user
records; it does not authorize teammate access to those records.

Keep the first deployment to one active workspace authority per Core namespace,
plus multiple local clients/executors. A designated server is not an elected
master among desktops, and no distributed server cluster or automatic takeover is
required initially. If the administrator hosts it on a personal machine, that
machine must stay available; a dedicated service is preferable. Leadership belongs
to a deployment role and can be transferred deliberately, not to one human account
or an accidental client startup. Multiple administrators can hold bounded roles.

The direct-access alternative would require a declared trust model and enforceable
privileges. If every desktop has the same unrestricted
DB credential, a modified client or trusted-host plugin can read another user's
rows or forge ownership outside application filters. OIDC sign-in does not
authenticate a database session by itself. A client-controlled `userId`, `SET`
variable or role selection is not evidence of identity. Row filtering alone also
does not preserve the kernel's capability/state-machine rules against raw writes.
Moving those rules into engine-specific procedures can create a second kernel;
that duplication and portability cost must be assessed before choosing this branch.

PostgreSQL RLS may strengthen an approved direct-access design, but superusers,
`BYPASSRLS` roles and normally table owners bypass it. It needs an independently
trusted identity binding, restricted runtime privileges and separate migration
credentials. Do not promise the same mechanism on all target engines.
Source: [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html).

Isolated per-user database namespaces remain an alternative, not the selected
managed-service design. Private data can share tables when the service enforces
principal scope across every access path. Ordinary users join an existing
deployment; they do not initialize its schema or become database administrators.

## 4. Identity, ownership and attribution

Use a stable opaque Core principal identity, generated even for the first
offline personal user. A local UUID is preferable to universal `1`: it requires
no server and avoids an avoidable future identity collision. A database may use
an internal integer key, but it must not be the portable person identity.
Creating this internal principal is automatic bookkeeping, not registration.
Local onboarding, restart and ordinary offline use must not contact ID. Optional
later braneID linking neither uploads data nor changes the selected storage.
Enterprise authentication can use an existing trusted OIDC issuer without ID.

Keep these identities separate:

| Identity | Owner and meaning |
| --- | --- |
| braneID account | ID's durable account, credentials, linked methods and login lifecycle |
| OIDC binding | Exact trusted issuer plus case-sensitive subject, attached to a Core/Registry principal within the admitted context |
| Core principal | Stable actor/owner identity in the semantic substrate; survives an explicitly approved login-binding change |
| Space | Proposed durable resource and authorization scope, distinct from the Shell's disposable workspace layout |
| Node and runtime generation | Which installed Core and current process may hold execution or recovery custody |
| Agent/service principal | Separately attributed bounded authority; never a copy of a human browser session |

The brand `braneID` is not a reason to overload every existing `Brane.id` as an
authentication subject. Meaningful Core principals, spaces and membership facts
should use existing branes/events/typed relations with normalized projections,
not a competing durable object universe. ID's credential tables remain owned by
the external identity authority and are not copied into Core events.

OIDC uses `(iss, sub)`, not email, display name or GitHub username, as the stable
external binding. Subjects may be pairwise per relying client: do not assume
Registry and Core receive identical subjects or link them by email. Trusted
issuer and claim-to-role policy is scoped to the selected work context, not one
installation-wide choice; personal and company contexts never merge implicitly.
Source: [OIDC claim stability and subject types](https://openid.net/specs/openid-connect-core-1_0.html#ClaimStability).

Proposed model obligations, not a final SQL schema:

- A protected resource has a security space and a defined authority owner.
  Conversations normally have a human owner; organization resources may have
  organizational ownership. `created_by`, current owner, acting principal,
  plugin caller and executing node answer different questions.
- Child messages/turns may inherit ownership through a checked conversation
  relationship. Do not duplicate a mutable owner on every row. Where scope
  columns help enforcement, composite keys/constraints must reject conflicting
  parent scopes. Preserve at least 3NF for stable facts.
- Ownership, membership, delegation and transfer changes have canonical events;
  query tables are projections maintained atomically. Account deletion or login
  unlinking does not cascade-delete conversations or rewrite historical actors.
- Classify each existing table/port as space-, principal-, node-, provider- or
  installation-scoped. Profiles, settings, grants, connections, defaults,
  notifications and plugin lifecycle cannot all become casually user-global.
- Authenticate the principal at a trusted boundary, then require both resource
  access and existing capability/egress/effect authority. A login or ownership
  transfer grants no model, computer, tool or publishing capability implicitly.
- Apply access before list/query, relation traversal, event streams, semantic
  retrieval, object reads, export and model-context assembly. Recheck revocation
  and captured authority before effects. Unguessable IDs are not authorization.
- Filter private data before it enters another principal's index, prompt or
  provider request, not only before rendering results. Cache keys and cursors
  include the relevant scope and authority revision.

Confirmed initial behavior: private conversations and user data. Deployment
membership authorizes joining the service, not reading another member's content.
No team sharing UI, collaborative conversation or shared agent is required in
the first slice. Future explicit sharing may extend resource authority through
the same principal/space contracts; it must never follow from database co-location.

## 5. Same physical database, separate owners

The portable requirement is separately owned ID and Core storage namespaces,
privileges, migration histories and credentials. The concrete engine adapter maps
that requirement to its supported database/schema/user model. PostgreSQL schemas
are one example, not the architecture. An empty Core namespace may coexist with
a populated ID namespace. Cohost in one physical database where both adapters
can implement the boundary; table-name prefixes alone are not access isolation.

Use a normalized relational model and standard SQL/RDBMS features where their
semantics fit. Require equivalent transactions, identity comparison, ordering,
constraints and recovery at the interface. Physical types, SQL dialect, indexes,
locks, isolation configuration and migration mechanics belong in each adapter.
Common-looking SQL is not proof of equivalent behavior, and this plan does not
require one migration script to execute unchanged on every engine. Concrete
SQLite types remain appropriate inside the SQLite adapter. PostgreSQL is the
proposed first server-engine proof alongside SQLite; Oracle, SQL Server and
MySQL remain Core product targets rather than an unplanned fork.

Core and Registry consume ID through OIDC. They do not import ID's storage
adapter, join its `user`/`session` tables, share its cookies, or read ID's stored
password, recovery, session/token records or private signing keys. Each relying
application may custody only the explicitly issued tokens for its own admitted
client and purpose. Avoid cross-application foreign keys and transactions.
Stable external bindings allow ID replacement and direct
enterprise OIDC without changing resource ownership. Account disablement,
application membership revocation and session/token revocation need separate,
explicit freshness rules; a shared SQL server does not unify them.

ID starts from its own deployment configuration and database role; it never
needs a Core plugin activation or connection record to open its database.
Admin initialization and user enrollment are separate. User enrollment uses
an already provisioned issuer and Core destination; no user sign-in can mint a
new trusted issuer, initialize a foreign database or create an administrator.

Official ID continues to use D1. Private ID has its own adapter boundary because
Better Auth owns authentication storage. It does not share Core's Python storage
implementation. Same-engine cohosting is a desired deployment profile to test for
each engine, not a promise implied by Core adapter support. Better Auth documents
SQLite, PostgreSQL, MySQL and SQL Server dialects; the inspected list does not
establish Oracle support. Test Oracle ID feasibility early before claiming the
full cohosting matrix. Any additional adapter needs protocol/concurrency/license
review; do not rebuild authentication to fill the gap. A separately supported ID
backend or existing enterprise OIDC remains an explicit alternative, not a silent
substitution for a required cohosting profile. PostgreSQL is the first proposed
proof only. Source: [Better Auth relational dialects](https://better-auth.com/docs/adapters/other-relational-databases).

Restore planning must cover ID state and keys, Core history and memberships,
objects, plugin-private stores and local credential reprovisioning. A common
database backup cannot by itself capture those separate custody domains.
Independent restore must fence stale grants/sessions and recognized history
replacement; a copied database UUID alone cannot detect every rollback.

### Managed deployment administration and upgrades

The administrator is the deployment's "captain": controls enrollment, trusted
issuer policy, operational configuration and authorized maintenance. This role
is distinct from the server process, migration credential and database operator.
Do not bind service continuity to one administrator's login session. Initial
administrator bootstrap and later role assignment require explicit provisioning,
not "first teammate to sign in wins."

For the first managed profile, propose a planned maintenance upgrade:

1. An authorized operator selects the service/provider release and reviews its
   schema changes, supported client contracts and recovery/backup requirements.
2. The service stops new submissions and background admission; it settles known
   work or records unresolved custody. A disconnected executor may still be
   producing an effect. Draining cannot declare it stopped or replay it elsewhere.
3. A dedicated maintenance composition verifies the intended Core namespace,
   obtains exclusive migration ownership and rechecks migration history. Ordinary
   service/client credentials cannot change the schema. Maintenance must work
   even when normal schema-dependent startup is unavailable. Its operator proof
   must not depend on the Core role tables being repaired or an unavailable
   cohosted ID login. Provision this bounded authority explicitly; no silent
   emergency bypass. Actual repair still requires reachable storage.
   Before the first DDL step, close ordinary read/disclosure admission and drain
   or prove abort of all intersecting transactions. The maintenance barrier must
   compose with the ordinary transaction gate, not merely exclude other migrators.
4. The chosen provider applies checksummed steps, records progress and verifies
   the result. Loss of ownership stops further steps. The adapter must maintain
   effective exclusivity through DDL implicit commits and connection loss; an
   expiring row lease alone is not sufficient permission to start a second runner.
5. The compatible service resumes admission after validation. Partial failure
   leaves that Core namespace in visible recovery/maintenance, not ordinary use.
   A previous binary is not a schema rollback. Preserve an explicitly compatible,
   bounded evidence-intake path for old executions or block the upgrade until
   an approved disposition exists. Evidence intake is not automatic settlement.

Fence migrations to the affected Core namespace; ID retains independent migration
ownership and credentials. A Core update does not migrate ID. Disclose any wider
lock or outage a concrete engine operation requires. MySQL atomic DDL is not
multi-statement transactional DDL, and Oracle DDL can commit implicitly. Each
provider therefore needs a recoverable migration strategy rather than a generic
promise of transaction rollback.
Sources: [MySQL DDL](https://dev.mysql.com/doc/refman/8.4/en/atomic-ddl.html),
[Oracle COMMIT](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/COMMIT.html).

One active service is the initial profile, but accidental duplicate starts and
stale replacements must still be rejected by enforced namespace ownership and
write fencing. No automatic failover or client election is proposed. A stale
process or delayed executor must not regain authority merely by reconnecting.
Fencing also governs disclosure, including cached results, object reads and
stream emissions. A cached authority revision does not prove it remains current.
The first managed profile should deny new release authorization when required
current Core authority cannot be established. Define the release linearization
point and bounded batches; bytes previously authorized may arrive later.

Teammate clients negotiate authenticated API and execution-contract versions;
they never compare or migrate the enterprise SQL schema. A service release may
support a tested range of client versions. Exact application-version equality
is unnecessary when those contracts remain compatible. Reject unsupported or
security-obsolete clients clearly before data access or effect admission, with
an upgrade-required path. Their independent personal mode remains available.
Each local Core separately manages its own local store. Define the concrete
compatibility window from tested contracts rather than promising indefinite
backward compatibility. Excluding current development-data migration does not
exclude safe upgrades for future installations.

Separate new-work compatibility from evidence compatibility. A revoked or outdated
client can lose command/disclosure rights while retaining only an explicitly
admitted route to report bounded, authenticated facts for its exact prior attempt.
Bind intake to namespace/history, operation, attempt, node and evidence contract;
validate facts through their contract owner. It grants no new execution, data
access, Run continuation or retry. ADR-159's existing `outcome_unknown` rule is
preserved: late facts do not silently rewrite an unknown outcome, issue a success
receipt or resume a Run. Any historical recovery transition needs explicit ADR
authority; supplemental evidence and settlement are different operations.

### Privacy and audit authority

An application administrator does not automatically receive everyone's message
content. Propose separately granted auditor access, read-only and scoped to the
approved purpose, with access records and no automatic credential/model access.
Begin with operational/security metadata; content inspection is a distinct
enterprise policy decision before offering that permission. Do not put private
message text or secrets into ordinary operational audit records.

Database operators can receive approved read-only access to documented audit
projections, but raw SQL access does not carry the application's authorization
or audit guarantees. Document database-native audit coverage if direct access
is allowed; do not claim application logs observe it. No ordinary administrative
workflow should mutate canonical Core tables directly.

Privacy here protects users from other users and from ungranted application
roles. Database/host/backup operators, code deployers, administrators able to
install arbitrary trusted server plugins, and trusted-issuer operators able to
impersonate users remain inside the infrastructure trust boundary. The existing
trusted-plugin model cannot promise confidentiality from them. Separation from
those operators would require an additional encryption/key-custody design and
is not claimed by this plan. Server plugin installation is consequently privileged
deployment authority, not routine teammate customization.

## 6. ID workspace and candidate dependencies

Proposed workspace: `branespace_web/apps/id`, package `@branespace/id`.
Reuse SolidJS, Vite, `packages/brand` and existing workspace conventions. Keep
one auth configuration/policy with concrete entrypoints under
`src/runtimes/cloudflareWorkers` and `src/runtimes/node`; database/email adapters
stay in source. Put deployment files in `infra/cloudflareWorkers` and
`infra/docker`, as requested. Create only directories needed by the slice.

Workers bindings and Node-only imports must stay at those entrypoints. Node
serves local built assets and works with company SMTP/internal services without
public CDN, challenge, telemetry or callback dependencies. Auth configuration
does not depend on the landing page, documentation or Registry being running.

Candidate package evidence collected on 2026-10-05:

| Package | Released candidate | Evidence and qualification limit |
| --- | --- | --- |
| `better-auth` | `1.7.7` | npm release metadata and packaged MIT license inspected; not executed in this project |
| `@better-auth/oauth-provider` | `1.7.7` | Same; required provider functionality is separate from social sign-in |
| `@better-auth/kysely-adapter` | `1.7.7` | Same; evaluate the supported D1/PostgreSQL wiring and single-use operations |
| `pg` | `8.23.1` | Released package with MIT license; proposed Node PostgreSQL driver only |

Sources: versioned [Better Auth](https://registry.npmjs.org/better-auth/1.7.7),
[OAuth Provider](https://registry.npmjs.org/@better-auth%2Foauth-provider/1.7.7),
[Kysely adapter](https://registry.npmjs.org/@better-auth%2Fkysely-adapter/1.7.7),
and [pg](https://registry.npmjs.org/pg/8.23.1) metadata.
Exact resolved lockfile, transitive packages, build assets, native libraries and
container/base-image contents still require inventory, license texts, notices
and security review. These package checks do not establish ID's own license or
commercial delivery clearance. Do not add an ORM or UI framework gratuitously.

The tree is not MIT-only: inspected `@opentelemetry/semantic-conventions@1.41.1`
ships Apache-2.0; `@better-auth/utils@0.4.2` declares MIT but its tarball lacks
a license file, requiring upstream notice/provenance completion. ID's own license
remains a distribution decision, not a blocker to disposable feasibility work.

Minimal proposed direct dependencies are `better-auth`, `@better-auth/oauth-provider`
and Node-only `pg`, at the candidate versions above. The JWT plugin is included;
the documented native D1/pool paths need no community Cloudflare adapter,
Drizzle or extra web framework. Kysely is already in Better Auth's dependency
tree; its `0.29.0` runtime floor is Node 22, so pin an appropriate supported Node
version rather than relying on pg's lower minimum. Bundle contents need inspection.
Sources: [PostgreSQL adapter](https://better-auth.com/docs/adapters/postgresql),
[tagged adapter detection](https://github.com/better-auth/better-auth/blob/v1.7.7/packages/kysely-adapter/src/dialect.ts),
[core dependencies](https://github.com/better-auth/better-auth/blob/v1.7.7/packages/core/package.json).

Verify the pinned provider's required JWT/JWKS configuration, discovery, client
registration, session authentication, signing persistence and rotation. Use
explicit first-party clients initially. Provider-generated keys and supported
client libraries implement protocols; do not write our own authentication.
Registry uses its own session; native Core uses an external browser and code
flow with PKCE, never a distributed shared client secret. ID tokens identify a
login; API access and refresh tokens retain separate purposes and audiences.
Source: [OAuth for native apps](https://www.rfc-editor.org/rfc/rfc8252.html).

The current provider requires the included `jwt()` plugin for public-client ID
tokens. Follow its provider-mode instructions, including disabled standalone
token issuance/header injection, explicit compatible signing algorithm and
key rotation configuration; do not rely on defaults. The provider requires S256
PKCE for public clients. Retain `better-auth/solid`; SolidStart/React are unnecessary.
Sources: [OAuth Provider](https://better-auth.com/docs/plugins/oauth-provider),
[JWT provider mode](https://better-auth.com/docs/plugins/jwt#oauth-provider-mode).

**Candidate acceptance risk:** the pinned 1.7.7 provider source documents that
refresh rotation's claim and subsequent token creation do not form one atomic
operation; concurrent family invalidation can interleave with replacement
creation. This is a source-supported concern, not a reproduced exploit, and
PostgreSQL alone does not fix the library workflow. Test simultaneous refresh
and family revocation plus a crash after parent claim before replacement.
An invalidated family must not regain usable descendants beyond the explicitly
accepted token/revocation policy. If the guarantee fails, use a reviewed fixed
version or explicitly bound the first slice without refresh/offline access;
do not silently weaken the requirement or write custom authentication.
Source: [pinned refresh workflow](https://github.com/better-auth/better-auth/blob/v1.7.7/packages/oauth-provider/src/token.ts).

D1's native adapter disables interactive transactions, while its conditional
`DELETE ... RETURNING` supports an atomic single-row consumption gate. Test whole
credential workflows across independent Workers; neither unsupported interactive
transactions nor available D1 batch transactions prove those workflows correct.
Sources: [pinned D1 driver](https://github.com/better-auth/better-auth/blob/v1.7.7/packages/kysely-adapter/src/d1-sqlite-dialect.ts),
[pinned adapter](https://github.com/better-auth/better-auth/blob/v1.7.7/packages/kysely-adapter/src/kysely-adapter.ts),
[D1 batch semantics](https://developers.cloudflare.com/d1/worker-api/d1-database/#batch).

Initial methods proposed for review: GitHub for official publishers and an
invitation-based local method for private users. Password/verification/recovery,
passkeys and MFA must follow the chosen implementation and privileged-action
policy; settle the initial subset before building forms. Linking requires fresh
proof, never email coincidence. Registration and external methods can be disabled.
Cloudflare Email Sending is currently documented as public beta: verify account
availability and required domain setup before depending on it. Private SMTP
must remain independently usable.
Source: [Cloudflare Email Sending beta](https://developers.cloudflare.com/changelog/post/2026-04-16-email-sending-public-beta/).

## 7. Shared execution and material custody

Multiple clients require explicit ownership even if database writes serialize.
Database atomicity, user authorization and execution custody are different rules.

- Record admitted node/runtime ownership for tasks, scheduling occurrences,
  routes and recovery. Starting another runtime cannot recover a live owner's
  work. DB-backed claims/CAS and fencing must cover cross-host generations;
  expiration alone never proves an external action stopped.
- Prefer explicit origin-node execution initially. A teammate's worker cannot
  take a job requiring another machine's computer, vault or private Memory.
  Node unavailability is visible and does not silently reroute execution.
- Separate shared desired plugin/provider configuration from node-specific
  installed artifacts, paths, readiness, connections and secrets. One node's
  activation record cannot prove another node's executable or vault is ready.
- Choose where shared content bytes live. Keep personal-only objects local;
  a resource offered for shared use needs an authorized available content path.
  Never claim that SQL sharing also shares files or provider-private databases.
  A database BLOB backend versus an existing shared object service is a concrete
  slice decision, not an excuse for a speculative storage platform.
- Keep the committed-event-prefix, coherent snapshots, exact participants,
  authority revisions, no external calls inside write transactions, and unknown
  commit rules from the storage proposal. Single-use login credentials need
  equally real concurrent-consumption tests on each ID backend.
- Serialize schema upgrades through dedicated administrative ownership; service
  and provider compositions reject incompatible schema generations, while local
  clients negotiate API/execution compatibility and preserve old-evidence custody.
  Preserve local publication versus remote-commit recovery and existing
  plugin-private consistency domains. Never fall back to an empty SQLite home.

## 8. ADR work, before implementation

Apply the existing admission gate. Candidate durable decisions are (a) external
identity binding and space/resource authority, (b) enterprise access/execution
topology, and (c) startup-selected storage-provider authority. Do not allocate
numbers until each passes the gate; fold bounded corrections into existing ADRs.
The owner's service/private-data choice resolves product direction; it does not
by itself accept server admission, migration ownership, operator privacy or
client compatibility contracts. Record those exact boundaries before implementation.

The affected anchors include ADR-001/002 (persistence/event semantics),
ADR-003/074 (credentials and scoped connections), ADR-008/012/013/016
(plugin lifecycle and custody), ADR-010/023/040 (grants and trusted admission),
ADR-133/162/164 (setup/browser/runtime authority), ADR-134/159/172
(turns/tools/schedules) and the separate ADR-154/158 Data Authority boundary.
The security policy and package rules need corresponding narrow amendments.
Only add or amend exact normative companions where mechanical detail requires
them; update reciprocal metadata, decision spine and executable checks together.

Core's current same-user, loopback-only trust model does not authorize an
enterprise network service. The web workspace has planning documents but no
equivalent accepted decision register discovered; choose how cross-repository
decisions are recorded without making a second competing Core register.
Never treat either this plan or the user's vendor preference as accepted
low-level security/persistence semantics.

## 9. Delivery order and observable exits

All stages below are future work, subject to review; none ran in this task.

| Stage | Complete vertical slice and exit evidence |
| --- | --- |
| 0. Agree contracts | Formalize the selected service topology and private-only initial scope, administrator/bootstrap authority, migration ownership, client compatibility, initial methods and object/credential custody. Accept only necessary architecture. Inventory every persistence/read/effect surface and its owner. Track ID licensing as a distribution gate |
| 1A. Prove ID portability | Same revision on Workers/D1 and Node/Docker; distinct issuers/keys; a separate relying app completes real code+PKCE login. Test private PostgreSQL cohosting early. Refresh/revocation or single-use failures trigger candidate/version or explicitly reviewed scope reconsideration |
| 1B. Prove managed-runtime feasibility | In parallel with 1A after contract decisions: three local Cores and one designated Core service prove private access, atomic conversation/event/receipt, authorized content, origin-node recovery, revocation and duplicate-service fencing. PostgreSQL is the first server adapter; controlled test identities are not proof of OIDC integration |
| 2. Integrate Registry | Real Registry OIDC callback and app-scoped session; existing publisher IDs retained; explicit claiming/review establishes membership/namespace authority and rejects a nonmember. No second password database or implicit publishing authority |
| 3. Prove Core identity on SQLite | Fresh offline principal and private space; protected conversation creation/read with canonical event/receipt; restart and denied second-principal reads. Add authenticated external binding without changing owner IDs or requiring online login for personal use |
| 4. Complete managed database slice | Combine real ID/enterprise-OIDC login with X/Y/Z and the designated service, initially with the PostgreSQL adapter. Private data remains private, startup cannot steal/recover another owner's work, objects have authorized custody, and exact commit/snapshot/claim tests pass. Rehearse a maintenance upgrade with old/new clients and an interrupted migration |
| 5. Complete Core consumers | Cover profiles, settings, plugin lifecycle, grants, model egress, Memory/relevance, notifications, queues, schedules, approvals, channels and backups. No generally selectable backend while important paths remain SQLite-only or single-operator |
| 6. Deliver onboarding/recovery | Personal SQLite works offline without ID. Separate administrator Create (select database/provider and issuer policy) from teammate Join (service address and authentication). Account/DB outage, wrong namespace, interrupted initialization, incompatible clients and upgrade recovery have real UI paths |
| 7. Challenge and rehearse | Integrated disposable three-user workflow, protocol and access attacks, shutdown/partition/restore faults, then adversarial review of the actual code. Release qualification remains a later explicitly approved activity |

Private PostgreSQL is proposed as the first ID cohosting proof, not as a required
enterprise engine. If a standalone SQLite ID appliance is
also required initially, add its real single-instance persistence tests explicitly;
do not imply Docker alone proves both storage profiles. Registry work can proceed
alongside Core work once the external identity contract is stable; it need not
delay Core ownership proof until a complete publisher pipeline exists.

The early shared-runtime proof is intentionally before a broad persistence port.
Its decisive case is: X runs a task, Y starts/restarts, Z lacks membership, then
X loses service connectivity. Y must not interrupt or replay X's task; Z must
not see its history or bytes. A revocation observed at the required authorization
point blocks new release/dispatch grants under the accepted freshness policy;
previously authorized bytes/effects may arrive/occur later. Already dispatched
uncertain outcomes stay uncertain and are never automatically replayed.
In the selected topology, disconnect X from the service and separately disconnect
the service from its database. Also test Y as a valid deployment member who still
cannot read X's data: admission to the deployment is not a sharing grant.

The resource-scope inventory must record each owner, canonical aggregate,
derived scope, enforcement entrypoint and positive/negative test. Include
ledger reads, summaries/counts, search, caches, streams, objects, backup/export,
administrative commands, credentials and all background workers. This is the
completion ledger for the refactor, not permission to create another source of
runtime truth. Preserve existing publisher/catalog records; there are no existing
web login accounts to migrate in the inspected implementation.

Do not implement collaborative conversations, shared agents, the scan/reputation/
publication pipeline, general federation, SCIM, social features, arbitrary public
OIDC registration, distributed scheduling or high availability in the first proof.
The broader MySQL, SQL Server and Oracle Core adapters remain subsequent
individually tested engines, not abandoned targets.

## 10. Required adversarial evidence

| Boundary | Discriminating scenario |
| --- | --- |
| Issuer isolation | Same `sub` under two issuers, changed email, wrong audience, untrusted issuer, login-link takeover and personal/work separation |
| Tokens and sessions | Wrong/reused code, state/nonce/PKCE mismatch, simultaneous code/reset/refresh consumption, logout/revocation, expired sessions and signing-key restart/rotation |
| Deployment | Worker/D1 concurrent real storage operations; Node restart with persistent keys/state; private internal workflow with internet blocked; no secrets in bundles/logs |
| Resource isolation | Y guesses X's conversation, message, event cursor, object digest or search query; denial before disclosure/egress; no cross-scope relation or child insertion |
| Privilege | Publisher nonmember cannot submit; membership removal invalidates writes; ordinary Core user cannot grant self admin, choose a trusted issuer, read auth tables or run migrations |
| Runtime coexistence | Start/restart Y while X runs; same task claimed concurrently; duplicate schedules; stale owner after network partition; late effect/commit never automatically replayed |
| Database semantics | Reversed write completion, snapshot change between statements, exact participant mismatch, lost COMMIT acknowledgement, lock timeout and pool reuse |
| Onboarding | Two concurrent joins, duplicate initialization, existing populated ID schema, foreign Core namespace, untrusted TLS certificate, interrupted local publication |
| Restore and upgrade | Separate ID/Core restore, copied UUID/lineage, stale token/grant after restore, missing local objects/keys, interrupted schema change and mixed client versions |
| Maintenance ownership | Two service starts or migration runners; lost fence during implicit-commit DDL; ordinary client/runtime role attempts DDL; stopped admission plus a disconnected executor's late result |
| Administration | Membership administrator attempts to read a user's conversation; separately authorized audit; ID remains usable during Core-only maintenance where the engine permits it |
| Optional identity | Fresh offline SQLite onboarding/restart without ID; optional later binding preserves storage/ownership; managed join never uploads independent personal data |
| Causal handoff | Stale service emits cached data; a transaction admitted before maintenance reaches DDL; revoked/v1 executor reports prior-attempt facts after upgrade; broken schema makes ordinary admin-role lookup unavailable |

A finite offline policy must distinguish local personal availability from
enterprise authority freshness. Recommend no new shared mutation/effect admission
when required enterprise authority cannot be established; token lifetime and
revocation latency need explicit bounds. This is not a promise of immediate
revocation on disconnected machines or recall of data already disclosed.
Before implementation, specify a policy matrix for new login, managed reads,
new dispatch, prior-attempt evidence, ordinary key rotation and key compromise.
For each, name the consulted authority, maximum evidence age, clock assumptions
and unavailable-state behavior. Token validity alone is not fresh issuer account
status. No concrete revocation-latency guarantee is chosen or proven here.

## 11. Decisions requested for owner review

Resolved by the owner: trusted workspace service direction, engine-independent
Core adapters, optional braneID and private-only first-slice user data. Do not
re-ask these as open choices. The following remain proposed:

1. The designated-server operating profile, administrative bootstrap/recovery,
   tested client compatibility window and maintenance process described above.
   No desktop master election or HA is proposed.
2. Enterprise audit scope: metadata initially; any authorized content inspection
   needs explicit role and policy. State the trusted infrastructure boundary.
3. ID's own license and contribution ownership policy. No license is inferred
   from Better Auth's MIT terms or Core's separate AGPL/commercial policy.
4. Initial authentication: proposed GitHub plus invited local accounts, with a
   supported privileged-action protection method; decide password/passkey/MFA
   scope and account recovery before publishing the service.
5. ID proof/deployment scope: PostgreSQL cohosting first, early Oracle feasibility,
   whether standalone SQLite ID is also required initially, and email/TLS operations.
   Core's multi-engine goal is confirmed; the tested ID cohosting matrix is not.

## 12. Evidence and review status

Performed: read-only source/configuration/schema/ADR inspection; published
protocol/database documentation research; released-package metadata and license
inspection. No live account, vault, production database or deployment was used.
No application implementation, dependency installation or product test ran.

Documentation validation: `git diff --no-index --check /dev/null <file>` for
the four planning/review documents, plus a read-only Python check of local
Markdown links, fenced blocks and trailing whitespace. All checks passed;
all local links resolved. The platform directory has five immediate entries,
all files. These checks cover untracked files as well as tracked content.

Independent adversarial planning review completed. Its material corrections are
incorporated: distinguish direct DB privilege from login, protect canonical
mutations as well as rows, name the service's singular shared truth, scope runtime
recovery and local resources, move the three-Core proof earlier, make ownership
coverage measurable, permit only client-scoped issued token custody, and keep
license distribution gates separate from feasibility. The pinned upstream token
race is an explicit candidate acceptance gate, not a dismissed limitation.

A focused adversarial follow-up reviewed the owner's clarification. It tightened
namespace-scoped migration ownership, duplicate-service fencing, unavailable-executor
drain semantics, separate maintenance credentials, and the infrastructure/plugin
administrator privacy boundary. This is still planning review, not runtime proof.

The owner's further requested SCM/DAG pass is recorded in the linked causal
review, with the executable model and its exact limits. It enumerated 4,096
Boolean availability assignments and small finite interleaving models. These
checks expose missing guards and dependency cycles; they do not prove adapters,
network behavior, cryptography or an implemented enterprise system.

Remaining decisions are listed above. Product direction has owner agreement;
no ADR was accepted or amended, and licensing/sign-in details remain unresolved.
This document does not claim runtime conformance, security qualification or
licensing closure.
