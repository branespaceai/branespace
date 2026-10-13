# Handover: selectable Core database during onboarding

Scope update, 2026-10-05: the owner has now required multiple teammates' local
Core instances using a common enterprise database, with braneID or enterprise
identity and protected resource ownership. Start with the
[braneID and shared Core review plan](identity-shared-core-plan.md).
It integrates this handover with the ID service brief and records decisions
still awaiting owner review. The earlier one-runtime assumption is no longer
the enterprise product scope. The owner subsequently authorized implementation;
follow the [implementation ledger](core-storage-execution.md) and Accepted ADRs.
The owner subsequently selected trusted workspace service access and private-only
user data for the first enterprise slice. Core storage stays engine-independent;
braneID stays optional, including fully offline personal SQLite onboarding.
The proposed managed profile has one designated Core service and multiple local
clients/executors. Administrators select its database; teammates join its service.
Migration ownership, client compatibility and audit authority are detailed in the
linked plan and still require the normal architecture workflow.

Continue development of Branespace in:

`/Users/ivansivak/dev/projects/branespace`

This is a dedicated architecture and implementation task. Use the
`elite-software-engineering` skill throughout planning, implementation and
verification:

`/Users/ivansivak/.agents/skills/elite-software-engineering/SKILL.md`

Work in R&D mode. Read the current repository instructions and governing
Accepted ADRs. Preserve unrelated work. Carry the feature through meaningful
end-to-end verification and finish with an adversarial review; do not stop at
a driver wrapper, connection test or nonfunctional onboarding dropdown.

## The user's original goal

> Thanks. My next task is a big one and needs very careful, surgical reasoning.
> We need to give users an option to select their custom branespace database
> during the onboarding. Now comes the moment why we haven't designed and
> implemented SQLite directly into the kernel, but rather did it as a data
> layer/abstraction and interfaces. By default, we should offer and ship with
> SQLite, but we should give user an option to define own database engine. It
> would be ideal, if users could choose from Postgres, Oracle, MSSQL, MySQL, etc
> (on localhost or remote/LAN/cloud connection strings). The big question is
> how to do it. Should these database adapters be plugins? It would be ideal.
> But I'm not sure if we support it right now. We already have "Data Authority"
> agenda in the "System -> Settings -> Data Authority", which is great, but
> it's for plugins. We must think this through.

## Confirmed scope and important correction

The user explicitly answered the new-instance versus migration question:

> Only new instances. We don't care about anything old/current. The current
> branespace dev env is only my local, testing env and can be removed. And since
> we haven't released branespace yet to public GitHub, nobody is using it, and
> no backward compatibility is needed. That's why I decided to pursue this task
> now, while we still safely can do it, without any impact.

Therefore omit legacy-home support, existing SQLite data migration, cross-engine
cutover and compatibility shims for the current development state. Disposable
development data does not authorize discarding source changes. Prefer fresh
temporary homes for testing; removing the current home is unnecessary unless a
concrete implementation step requires it. Ordinary feature behavior still needs
to work after the refactor. Recovery from interrupted initialization and future
schema/provider upgrades remain design obligations.

The user corrected an imprecise previous explanation: `sqlite3.Connection`
inside `branespace/data_layer/sqlite/database/manager.py` is perfectly appropriate.
That file belongs to the concrete SQLite adapter. Do not “fix” it merely because
it is engine-specific. The portability issue is application consumers selecting
SQLite directly, and missing neutral composition where engine substitution is
actually needed. Concrete adapter types should remain concrete.
Preserve exact transaction-participant and authority checks while replacing
coupling; do not weaken those checks merely to make interfaces look neutral.

The user generally agreed with the proposed direction. This does not turn every
mechanism in the feasibility proposal into an Accepted architecture decision.

## Required handover document and authority

Read the complete investigation and implementation proposal first:

`/Users/ivansivak/dev/projects/branespace/docs/design/platforms/core-storage-feasibility.md`

It contains source links, alternative designs, startup and transaction analysis,
failure scenarios, an implementation sequence and primary database references.
It has been corrected to reflect the user's SQLite-adapter clarification.

Both that document and this handover are non-authoritative. The architecture
register and current Accepted ADRs remain governing authority:

`/Users/ivansivak/dev/projects/branespace/docs/adr/README.md`

Also read the applicable AGENTS.md files, `docs/vision/VISION.md`, and
`.github/SECURITY.md`. For onboarding presentation, read
`shell/web/src/brane_uikit/docs/web-shell-ux.md` and use the existing UIKit,
SolidJS and Kobalte theme/component conventions.

Read only the relevant architecture anchors and exact required companions.
Do not load the documentation corpus indiscriminately. Apply the ADR admission
gate before creating a numbered decision; prefer bounded amendments when
sufficient. Update reciprocal metadata, the decision spine and executable
boundary checks with architectural changes. A Proposed ADR cannot authorize
implementation under the repository's rules.

## Current implementation and investigation status

The previous task performed source inspection, architecture analysis, primary
database documentation research and independent adversarial review. It added
the feasibility proposal; this handover adds context and the adapter correction.
No custom backend, startup contract or storage-selection UI has been implemented.
No live external database or credential vault was accessed. No runtime tests or
release qualification established backend portability.

The working tree was substantially dirty from earlier, unrelated development.
Inspect it again; do not reset, clean, overwrite or blindly stash it. Prior
work includes scheduling, queue/approval fixes, restart/recovery, particle UI
and other features. Those features are regression consumers, not new tasks to
repeat. Source counts and line numbers below are investigation snapshots; verify
them against the current checkout rather than treating them as fixed facts.

Findings:

- Useful kernel store and transaction ports already exist. Native SQLite imports
  were confined to the data layer in the production package. Application
  composition remains strongly coupled to SQLite: the investigation counted
  313 app Python files importing its adapters, 174 SQLite Python files and 92
  migrations. Imports at a legitimate composition root are not intrinsically
  defects; identify the actual substitution boundary.
- CLI startup initializes SQLite before the current onboarding wizard. Adding
  a step to that existing wizard is too late to choose Core's first database.
- Ordinary plugin loading reads lifecycle and activation records from Core
  before importing provider code. Such a plugin cannot supply the database
  required to establish its own activation.
- Vault adapters can be constructed before Core storage, but normal connection
  creation/default resolution and secret-management commands depend on Core.
- Native trusted launch is a possible bootstrap trust root. The normal browser
  bootstrap still requires durable browser binding, so it does not already
  provide database-independent setup/recovery.
- Events, branes, registries, projections and idempotency receipts can participate
  in one command transaction. A provider replacement must preserve that unit.
- Current snapshots assume a local Core SQLite file and local private stores.
  Moving Core to a server does not automatically make those backups complete.

## Proposed direction

Use replaceable, plugin-packaged storage providers with an explicit startup
lifecycle. Keep SQLite bundled and zero-configuration. Implement PostgreSQL as
the first alternative to prove the contract with two real engines. The broader
product goal includes MySQL, SQL Server and Oracle; add them individually after
their implementations pass the common behavior contract and engine-specific
checks. Do not present unavailable engines as supported or silently reduce the
broader goal to a PostgreSQL-only product.

These providers are trusted host infrastructure, with access to Core storage.
They cannot rely on ordinary DB-backed plugin activation before opening that
database. Reuse existing inert manifests, verified artifact packaging and
compatibility machinery where appropriate. Do not invent a general pre-Core
plugin ecosystem or claim that artifact hashes establish sandboxing.

Keep a minimal, private local bootstrap binding for the exact admitted package,
non-secret destination/namespace configuration, credential references, expected
database identity and bounded initialization/recovery intent. It is actual boot
authority, not a hidden SQLite control plane or second event/permission database.
Do not place the only provider selector or credential resolver inside the
database it must open.

All Core transactional persistence uses the chosen backend. Preserve the
canonical event ledger, explicit projections, existing domain ownership and
normalized stable facts (at least 3NF). Reuse domain/store ports; derive missing
neutral session, snapshot, query and initialization boundaries from concrete
SQLite/PostgreSQL consumers. Avoid a giant generic SQL API, mechanical SQL-string
rewriting, speculative ORM adoption or duplicating every store without examining
what can legitimately be shared.

Keep three decisions separate:

- Core storage chooses the physical database for Core's ledger and metadata.
- Data Authority chooses the canonical system for a plugin's declared record
  dataset; existing ADR-154/158 semantics remain intact.
- Object files, private plugin databases, external application datasets and
  credentials retain their separate custody. Remote Core is not the whole home.

For an independent Core or administrator provisioning the managed service,
the proposed first-run flow is: trusted local setup -> choose storage -> validate
destination -> initialize a dedicated empty namespace -> verify identity/schema
-> publish ready bootstrap selection -> establish normal Shell authority ->
continue existing plugin/model onboarding. A normal restart only opens the
established store. Outage, wrong identity or incompatible schema enters recovery
and never silently falls back to a fresh SQLite database.
Teammates join the authenticated managed service instead of initializing its SQL
namespace. Personal SQLite onboarding has no ID dependency. The
[causal review](identity-shared-core-causal-review.md) specifies the additional
disclosure, maintenance, evidence-intake and revocation constraints to carry
into architecture decisions and real-interface proofs.

Secrets must become vault references, including credentials inside user-supplied
connection strings. No raw DSNs containing credentials in ordinary settings,
logs, errors, prompts, diagnostics or test artifacts. Explain the destination
and what remains local when the user enables remote Core storage.

## Confirmed direction and remaining design work

The owner has answered the earlier question: several teammates must be able to
run local Core instances against common enterprise storage. Do not retain a
global one-runtime restriction as the product answer.

The owner selected a trusted workspace service and private-only initial user
data. The combined plan proposes one designated Core service with multiple local
clients/executors, administrator-owned maintenance and scoped audit authority.
Direct database access from every teammate is not the selected managed profile.
The product choice does not accept the detailed mechanisms or amend ADRs.
A remote SQL server alone does not establish synchronization, failover or high
availability. Identity ownership, node execution and recovery are distinct.

Other detailed mechanisms remain recommendations to validate: native-authenticated
storage-only setup/recovery, exact package placement, initialization/upgrade
publication, database-history identity and coordinated backup/recovery. Make
routine choices autonomously; ask only about consequential product ambiguity.

## Adversarial findings that must survive the handover

1. Preserve a committed event prefix. Existing readers use `sequence > cursor`
   and advance to the observed head. If transaction A reserves 41, B commits 42,
   the reader advances to 42, then A commits 41, that event is permanently missed.
   PostgreSQL sequence allocation alone cannot prevent this; one Core process
   still has concurrent connections. The proposed first backend retains
   database-enforced serialized Core writes before authoritative reads and
   through commit, with ordering generated inside that boundary. Do not hold
   these transactions across model calls or external tool effects.
2. Preserve coherent multi-query snapshots and authority/CAS semantics.
   PostgreSQL's default Read Committed is not equivalent to the existing
   snapshot helper. A compatible-looking BEGIN statement is insufficient.
3. Preserve unknown commit/rollback outcomes. A connection loss, newly pooled
   connection or absent receipt is not proof of rollback. Reconciliation must
   exclude a late original commit before absence becomes conclusive. Never
   automatically repeat an uncertain external effect.
4. Make initialization and provider upgrades recoverable. Remote schema changes
   and local bootstrap publication are not atomic. Retaining old provider bytes
   does not make a migrated schema safe to roll back.
5. Do not equate a database UUID with proof against restore/clone. Copied UUIDs
   survive both. Define history/identity handling and cache/grant invalidation;
   acknowledge the limits of detecting rollback without independent evidence.
6. Preserve separate Core and plugin-private consistency domains. Existing
   owner-specific receipts/reconciliation remain necessary; a Core rollback
   does not undo separately committed plugin work.
7. Do not claim portable migration rollback. MySQL atomic DDL does not provide
   arbitrary multi-statement transactional DDL; Oracle ordinary DDL implicitly
   commits. Providers need engine-specific resumable migration strategies.
8. Whole-home backups must include the actual remote Core plus necessary local
   objects/private stores. Reject incompatible snapshot operations during an
   incomplete R&D slice; establish an honest recovery procedure before claiming
   the backend is usable. No automatic empty-store fallback.

## Architecture constraints and useful source entry points

Review the current metadata for ADR-001/002, ADR-003/074, ADR-008/012/013/016,
ADR-133 and ADR-162, plus governing snapshot/recovery rules. Existing SQLite-only
and DB-backed activation decisions require deliberate amendment. ADR-154/158
do not independently authorize a remote Core database.

Resolve the package boundary explicitly: current instructions put Core SQL,
migrations and database routines under `branespace/data_layer`. If trusted
storage-provider packages own engine SQL outside that tree, amend the rule
narrowly. Kernel, app and HTTP surfaces still must not contain SQL. Ordinary
feature plugins still must not access Core SQL; preserve their already admitted
private-storage migrations and scoped facets under ADR-013.

Source entry points, relative to the repository root:

- `branespace/app/cli/main/node.py`
- `branespace/data_layer/sqlite/database/manager.py`
- `branespace/app/services/extensions/runtime/loading/runtime_loading.py`
- `branespace/app/services/agents/sessions/lifecycle/session_mutations.py`
- `branespace/kernel/ports/substrate/transactions.py`
- `branespace/data_layer/sqlite/transactions/unit_of_work.py`
- `branespace/data_layer/sqlite/transactions/snapshots.py`
- `branespace/data_layer/sqlite/substrate/events/profile_preparation_changes.py`
- `branespace/bootstrap/home/installed_runtime.py`
- `branespace/bootstrap/adapters/secrets/registry.py`
- `branespace/app/services/governance/connections/lifecycle/onboarding.py`
- `branespace/app/server/application/main.py`
- `shell/web/src/bootstrap/trustedShellBootstrap.ts`
- `shell/web/src/host/onboarding/OnboardingWizardView.tsx`
- `branespace/app/services/backups/queries.py`

## Suggested execution and verification

Begin by inspecting current worktree state, reading the skill and proposal, and
checking that the traced seams still apply. Resolve consequential scope and
architecture decisions before changing their implementation. Do not repeat the
whole investigation unnecessarily or treat this handover as frozen authority.

Work in vertical slices:

1. Follow the combined plan's identity/trust and early three-runtime proofs;
   establish startup-provider and persistence semantics in the architecture.
2. Prove neutral composition with SQLite: initialize a fresh instance, create a
   conversation/event/receipt atomically, read it, restart and recover interruption.
3. Implement and test that same path against a real disposable PostgreSQL database,
   including concurrent connections, snapshots, ordering and uncertain commit.
4. Complete remaining Core consumers before making PostgreSQL a generally usable
   onboarding option. Check profiles, plugins, settings, conversations, token
   accounting, queues, approvals, scheduling and authority invalidation.
5. Deliver and exercise the real onboarding and independent recovery GUI, using
   existing UIKit/Kobalte conventions. Cover secrets, wrong destinations, interrupted
   setup, database outages and provider/schema incompatibility.
6. Finish backup/recovery behavior and an integrated disposable rehearsal; perform
   an adversarial review of the actual change. Expand engine support through the
   proven contract, reporting each adapter's implementation and verification state.

Use focused tests and real interfaces first. Reuse the same conformance scenarios
across engines. Adversarial checks must include reversed transaction completion,
snapshot changes between reads, duplicate claims, lost COMMIT acknowledgement,
death between initialization and local publication, second-node attachment,
foreign namespaces, restore/clone, interrupted upgrades and credential leakage.
Verify Python 3.14 driver compatibility and installation requirements from current
primary documentation before choosing dependencies.

Follow the repository's R&D workflow: no exhaustive qualification loop, release
repinning or canonical artifact generation during debugging. Obtain required
approval before an unrequested command expected to exceed ten minutes. Run a
complete disposable rehearsal after the individual slices work. Report exact
checks, failures, unrun gates and remaining uncertainty; distinguish implemented,
active and verified behavior. Do not declare completion based only on mocks or
a successful database connection.

The expected result is a small-kernel, plugin-extensible Core storage boundary
with a complete new-instance workflow and preserved existing behavior. Keep the
broader multi-engine goal visible while implementing the smallest complete,
verifiable slice at each stage.
