# Identity and managed Core: causal and transition review

Date: 2026-10-05. R&D planning evidence; not an ADR or runtime qualification.

Reviewed artifact: [deployment plan](identity-shared-core-plan.md), including
the owner's engine-independent, optional-ID, managed-service and private-data
clarifications. No application implementation is authorized by this review.

## Result

The selected topology has no demonstrated structural contradiction within the
reviewed scope. Five behavioral specifications need tightening before they can
support implementation: disclosure fencing, the maintenance/write barrier,
post-dispatch evidence intake, independently authorized maintenance, and the
meaning of revocation across a network. The plan is updated with these constraints.

This is conditional coherence, not proof that the unimplemented system works.
The remaining concrete mechanisms, identity freshness policy and failure handling
must pass ADR review and real-interface tests. No statistical risk, reliability
percentage, throughput or security qualification can be inferred from this model.

## Method and limits

Use a deterministic, time-indexed Structural Causal Model (SCM) for dependencies,
plus explicit finite-state exploration for consequential interleavings. A static
component diagram cannot establish behavior across restarts, revocation or DDL.
There is no observational dataset here from which a statistical causal-inference
framework could identify effects; no such dependency was installed.

An SCM specifies external conditions U, derived variables V and assignments F.
An intervention replaces an assignment, rather than merely observing a correlated
failure. We keep the other conditions fixed when comparing an intervention.
Source: [Pearl, The Mathematics of Causal Inference](https://ftp.cs.ucla.edu/pub/stat_ser/r416-reprint.pdf).

Runtime feedback is represented as state at t influencing state at t+1. This
keeps each unrolled causal graph acyclic; it does not pretend the physical network
is acyclic. Transition exploration checks properties of this finite model, not
all possible implementations. No TLC/TLA+ execution or theorem proof is claimed.
Source: [Lamport, A High-Level View of TLA+](https://lamport.azurewebsites.net/tla/high-level-view.html).

Two independent reviews challenged identity dependencies and runtime transitions.
A reviewer also inspected the executable abstraction and corrected its naming:
server-side admission is not end-to-end availability, and evidence intake is not
canonical settlement. Those distinctions are reflected below.

## Evidence anchors and assumptions

| Evidence | What it establishes |
| --- | --- |
| [ADR register](../../adr/README.md) | Supporting analysis does not accept architecture |
| [ADR-001](../../adr/decisions/substrate/ADR-001-sqlite-migrations.md) | Current migration atomicity is specifically SQLite; the enterprise mechanism needs amendment |
| [ADR-002](../../adr/decisions/substrate/ADR-002-event-ledger-truth.md) | Canonical events and current-state registries have separate invariants |
| [ADR-159](../../adr/decisions/agents/ADR-159-profile-bound-agent-tools-and-resilient-invocation-boundary.md), settlement section | Unknown effects cannot be silently settled, replayed or resumed; result disclosure is separately authorized |
| [Current stream route](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py), lines 345 and 664 | Authority is checked at opening; subsequent cached activity uses local drain checks, so managed-service authority must reach this consumer |
| [Current turn recovery](../../../branespace/app/services/agents/sessions/lifecycle/turn_state.py), line 529 | Recovery scans all running turns; it must acquire the proposed node/attempt scope |
| [Security policy](../../../.github/SECURITY.md) | Existing Core is same-user, trusted-host and predominantly loopback; server plugin code is not sandboxed |

The source observations identify work required for a different trust profile;
they are not claims of new vulnerabilities in the current local-only profile.

Assumptions needing empirical validation: storage adapters actually implement
their atomicity/fencing contracts; authenticated messages bind exact actors,
resources and purposes; freshness checks are real rather than cached assertions;
configured clock bounds hold; infrastructure administrators remain trusted;
every data/effect path passes the relevant owner checks. A model that assumes
these primitives cannot prove their implementation.

## Causal variables and graph

External inputs include host and storage failure, each network link's delivery,
process pause, revocation commands, message delay, clock behavior, credentials
and operator actions. Do not assume they are independent: a shared physical
database or host can be a common cause of several failures.

State at t includes namespace/history identity, service generation, schema and
provider versions, maintenance phase, open transactions, principal bindings,
authority revisions, token/key freshness evidence, admitted attempts and retained
evidence-contract versions. Object and node-local resource readiness remain
operation-specific dependencies, not consequences of SQL readiness.

```mermaid
flowchart TD
  LocalHost[Local host and local SQLite] --> Personal[Independent personal use]
  PhysicalDB[Shared physical database availability] --> IDStore[ID storage ready]
  PhysicalDB --> CoreStore[Core namespace ready]
  IDStore --> Login[New issuer login]
  IDRuntime[ID runtime, keys and login network] --> Login
  Login --> Identity[Trusted proof within freshness policy]
  CachedProof[Existing proof and admitted key policy] --> Identity
  CoreStore --> Service[Current service and compatible schema]
  CoreStore --> Authority[Current membership and resource authority]
  Identity --> Admission[New managed request admission]
  Authority --> Admission
  Service --> Admission
  Client[Compatible client and reachable service] --> Admission
  Admission --> Release[Bounded disclosure authorization]
  Content[Authorized object or query readiness] --> Release
  Admission --> Permit[Durable exact dispatch authorization]
  Capability[Capability, consent and node readiness] --> Permit
  Permit --> Effect[External effect at a later time]
  Effect --> Evidence[Authenticated correlated evidence]
  Recovery[Compatible evidence intake and prior attempt] --> Evidence
  Evidence --> NextState[Owner-validated next state or retained uncertainty]
```

This is a dependency projection; the assignments and temporal rules below give
its meaning. It is not an exhaustive security graph. In particular, the absence
of an arrow from later revocation to an already occurring effect means software
does not have a universal recall mechanism, not that revocation is unimportant.

For a particular request r and time t, define these schematic assignments:

```text
PersonalAvailable(t) := local_host(t) AND local_store(t)
CoreDB(t) := physical_DB(t) AND Core_namespace_compatible(t)
IDDB(t) := physical_DB(t) AND ID_namespace_compatible(t)  [cohosted profile]
Identity(r,t) := trusted purpose-bound proof AND context binding AND freshness
ActiveService(t) := correct namespace/history/generation AND permitted phase
NewRead(r,t) := ActiveService AND compatible_read_contract AND Identity
                AND current membership AND resource authority
NewDispatch(r,t) := ActiveService AND compatible_execution_contract AND Identity
                    AND current membership AND resource action authority
                    AND capability/egress/consent authority AND exact executor/
                    provider readiness AND durable reservation
BeginDDL(t) := maintenance authority AND closed new admission
               AND no intersecting active transaction AND exclusive DDL ownership
EvidenceIntake(e,t) := authenticated original attempt AND matching history
                       AND retained evidence decoder AND bounded owner-valid facts
MaintenanceAuth(t) := provisioned operator proof AND exact target authority
```

These are necessary admission predicates, not SQL, a generic authorization API
or a complete effect protocol. `EvidenceIntake` may retain bounded diagnostic
facts; it does not imply a successful effect, terminal transition, disclosure,
Run continuation or permission to retry. Actual content release also depends on
authorized content availability. The script isolates an even smaller server-side
availability predicate and explicitly excludes client/network/object readiness.

Release and dispatch authorization need defined linearization points. Revocation
committed before that point must defeat a new authorization under the selected
freshness policy. Bytes or effects authorized earlier may arrive or occur later.
Do not describe network arrival time as the authorization time.

The phase distinctions are material:

| Phase | New user work | Existing transactions | Prior-attempt evidence | Maintenance |
| --- | --- | --- | --- | --- |
| Ready | Subject to all guards | Normal rules | Exact compatible route | Only authorized transition into drain |
| Draining | Closed | Settle or abort before the DDL barrier | Bounded intake while safe | Obtain namespace exclusion |
| Migrating | Closed, including ordinary data reads | None may overlap affected DDL | Only if a schema-safe owner path exists; otherwise preserve custody | Dedicated runner only |
| Recovery | Closed for affected namespace | No ordinary work | Preserve uncertainty; no implicit state rewrite | Independently authorized inspect/repair |
| Independent personal mode | Own local policy | Own local store | Own operation contracts | No dependency on managed deployment or ID |

## Counterexamples and required corrections

### F1: write fencing is insufficient for stale disclosures

Trace: A caches an authorized projection; A loses its authority; B replaces it
or revokes access; A emits the cached projection through an existing stream.
Rejecting A's SQL writes does not reject that emission. Scope-aware cache keys
identify the cached authority revision but do not establish that it is current.

Require service/history/generation and resource-authority checks at each bounded
disclosure authorization, including streams, caches and object access. Proposed
first managed profile: deny new release authorization when the service cannot
establish required current Core authority. Define batch/freshness bounds and
discard unissued release authority after loss of ownership. No recall of already
authorized or emitted bytes is claimed. The atomic freshness primitive in the
model is an implementation obligation, not evidence that it exists.

### F2: migration exclusion must intersect ordinary transaction exclusion

Trace: T begins under a ready service; maintenance closes new admission; a
different migration lock is acquired; DDL starts while T remains live; T commits.
Both a migration singleton and a serialized writer can exist while this overlap
still occurs if their synchronization domains do not intersect.

Require an ordered handoff from ordinary transaction admission to namespace
maintenance. Before DDL, all conflicting readers/writers must finish or be proved
aborted, and no stale process may admit another. The ordinary writer gate and
migration gate must compose. Do not hold an SQL transaction over external work.
Already dispatched effects use separate bounded custody; an absent executor is
not an open SQL transaction and cannot be declared stopped by draining SQL.

The finite model covers one writer and the handoff only. Persistence of exclusion
through implicit commits, driver reconnect, multi-step DDL and process death is
an engine-specific real-interface test, not a modeled success.

### F3: new-work authority and prior-attempt evidence are different

Trace: a v1 operation is admitted and dispatched; membership is revoked or the
service upgrades to v2-only new work; valid attempt-correlated v1 evidence arrives;
a generic current-membership/version gate rejects it.

Define narrow evidence intake bound to the original namespace/history, operation,
attempt, node, purpose and contract. It must not restore new-work or disclosure
authority. Retain the needed decoder/custody across upgrades or block an upgrade
until an explicit safe disposition exists. Authentication and correlation alone
do not prove the external outcome; the owner validates its evidence contract.

Crucial ADR constraint: an operation already terminalized `outcome_unknown` is
not silently changed to success. ADR-159 presently forbids that rewrite/resume.
Recording supplemental evidence, settling a still-eligible live attempt and
disclosing a result are distinct operations. Any new historical recovery
transition requires an explicit owner decision through the ADR workflow.
No append-only event history is edited to manufacture a clean outcome.

### F4: maintenance execution independence must include its authorization

Incorrect dependency cycle:

```text
schema ready -> administrator-role lookup -> maintenance authorization
             -> repair/migration -> schema ready
```

A separate maintenance process cannot repair this cycle if it still relies on
normal Core role queries. Requiring a fresh ID login can add the same blockage
when cohosted ID is unavailable.

Choose a provisioned, narrowly scoped operator authentication path independent
of normal Core schema/API readiness, with exact target binding. It must be an
explicit deployment policy, not an emergency bypass discovered during failure.
It can authenticate maintenance even while the application is broken; actual
repair still requires storage/connectivity and exclusive ownership. This does
not magically repair an unreachable physical database.

### F5: revocation cannot undo a prior dispatch authorization

Trace: service durably authorizes one exact dispatch; the message is delayed;
membership is revoked; the previously authorized action occurs on its executor.
The model produces this trace without unauthorized issuance of any new permit.

Replace the plan's unconditional "next effect" language with precise admission
semantics. Bind an issued authorization to the exact operation, executor, purpose,
deadline, protocol and one-use claim; final grant issuance must observe current
Core policy. Loss of required freshness prevents new grants. Existing grants,
in-flight effects, lost acknowledgements and late evidence retain explicit bounded
semantics. Cancellation is not proof that a remote action never occurred.

The issuer and Core are different revocation owners. A valid cached token does
not prove the issuer account is still enabled. Before implementation, record the
policy for new login, managed reads, new dispatch, evidence intake, ordinary key
rotation and compromised-key invalidation: consulted authority, allowed evidence
age, clock assumptions and behavior when unreachable. This review deliberately
does not invent a numerical revocation guarantee or assume every issuer exposes
the same introspection/revocation interface.

## Intervention results that preserve the selected direction

| Intervention | Required result and inference limit |
| --- | --- |
| `do(issuer_ready = false)` with healthy personal SQLite | Personal mode unchanged; no hidden registration/recovery dependency |
| Shared physical database fails | Both cohosted ID and Core storage fail; separate schemas/roles do not provide availability isolation |
| Only Core namespace enters maintenance | ID need not depend on Core readiness; physical locks, resource exhaustion or a common host can still affect it |
| Y joins as a valid member | X's resource grant remains false for Y; membership is not sharing |
| Replace engine adapter | All named semantic obligations remain; real adapter conformance is unproven, especially ID Oracle cohosting |
| Executor or object store disappears | SQL metadata readiness does not make the operation executable or its bytes available |
| Restore an older copy with the same UUID | No reliable detection follows from UUID equality; external lineage policy remains a separate unresolved mechanism |
| Install untrusted teammate code on the shared server | Violates the trusted-operator assumption; personal plugin selection must not cause server code loading |

These are model consequences and design requirements, not experiments against
real ID, database, network or plugin runtimes. Existing known obligations remain:
committed event prefixes, exact transaction participants, truthful commit
uncertainty, object/private-store custody, principal scoping and no automatic
SQLite fallback. This pass found no reason to add HA, desktop elections, team
sharing, compulsory ID or a PostgreSQL-specific public contract.

Cross-document consistency was also corrected: the storage-first initialization
flow in the older feasibility/handover applies to independent Core installations
and administrator service provisioning. Teammate Join uses the service address
and authentication; it must not collect the enterprise SQL credential or migrate
the service's schema.

## Executed finite abstraction

Used Python standard library only, from a disposable temporary directory. The
executable block below is retained so the review can be reproduced. It is not
product code or an architecture-authoritative companion.

| Exploration | Weak variant states / transitions | Revised variant states / transitions | Result |
| --- | --- | --- | --- |
| Cached disclosure | 12 / 17 | 12 / 14 | Revocation and stale-generation release traces disappear under the assumed current release guard |
| Transaction/DDL handoff | 9 / 10 | 8 / 8 | Live-transaction overlap and commit-during-DDL traces disappear under the assumed barrier |
| Old evidence intake | 16 / 25 | 16 / 25 | Rejection solely due to membership or new-client-version changes disappears; no canonical settlement is inferred |
| Physical effect cutoff claim | 6 / 6 | Not a fixable recall property | A previously authorized effect can occur after revocation |
| Availability interventions | 4,096 Boolean assignments | Same deterministic assignments | Personal independence, issuer-loss behavior and common-database failure assertions pass |
| Maintenance dependency graph | Cyclic schema-dependent authorization | Acyclic independent authorization | Ordering is possible only after the circular dependency is removed |

The variants explore every reachable state in their defined finite abstractions,
not every concrete schedule of a real distributed system. They cover one request
or attempt, two service generations, Boolean revocation and a single abstract DDL
phase. Normal release, transaction commit and evidence intake remain reachable;
the revised variants do not pass simply by disabling all work.

The weak variants are plausible implementations permitted by underspecified
prose, not claims that the existing code or intended design uses those exact
algorithms. Corrected primitives are hypotheses. No model here verifies actual
cryptography, authenticated network transport, SQL isolation/DDL, adapter locks,
object publication/GC, token races, restore, clock skew, malicious infrastructure,
multi-operation deadlock, liveness under permanent failure or end-to-end privacy.

Reproduce by extracting the single Python block in this document to a disposable
file and running `python3 -B <file>`. The original command was
`python3 -B /private/tmp/branespace-causal-review.lcQCYV/check_model.py` and exited 0.
Assertions require negative controls to fail, revised guards to exclude the
named violations and ordinary operations to remain reachable.

## Required exits before broad implementation

1. Encode the five corrections in the relevant architecture decisions; define
   linearization/freshness and the independent maintenance authority explicitly.
2. Keep the narrow ID portability and managed-service proofs early. Add paused
   stale-stream, delayed writer/DDL, revoked/outdated executor evidence and broken
   schema authorization tests before broad repository porting.
3. In real interfaces, demonstrate positive paths as well as refusal: ordinary
   private access, authorized execution, independent personal availability,
   successful maintenance and bounded recovery evidence without renewed authority.
4. Preserve the existing unknown-outcome and disclosure rules unless a separately
   reviewed ADR changes them. No blanket "late results now settle" mechanism.

Conclusion: retain the selected topology with these strengthened contracts.
No application code, dependency, runtime configuration or ADR was changed in
this pass. No product suite, database deployment or release qualification ran.

## Reproducible model

```python
"""Disposable planning model, not Branespace implementation or runtime tests."""
from collections import deque
from itertools import product
import json


def explore(initial, step):
    paths = {initial: ()}
    queue = deque([initial])
    failures = {}
    successful_actions = set()
    edges = 0
    while queue:
        state = queue.popleft()
        for name, target, bad in step(state):
            edges += 1
            path = paths[state] + (name,)
            if bad:
                failures.setdefault(bad, path)
            elif target != state:
                successful_actions.add(name)
            if target not in paths:
                paths[target] = path
                queue.append(target)
    return {"states": len(paths), "transitions": edges,
            "counterexamples": failures, "successful_actions": sorted(successful_actions)}


def disclosure(strict):
    # Single old service; current epoch 0/1, membership, cached grant, released.
    def step(s):
        epoch, member, cached, released = s
        if not cached and member and epoch == 0:
            yield "cache_authorized_projection", (epoch, member, True, released), None
        if member:
            yield "revoke_membership", (epoch, False, cached, released), None
        if epoch == 0:
            yield "replace_service_epoch", (1, member, cached, released), None
        if cached and not released and (not strict or (member and epoch == 0)):
            bad = "stale_service_release" if epoch else (
                "release_after_revocation" if not member else None)
            yield "authorize_release", (epoch, member, cached, True), bad
    return explore((0, True, False, False), step)


def maintenance(strict):
    # tx: 0 absent, 1 live, 2 committed. Drain is distinct from DDL.
    def step(s):
        tx, draining, ddl = s
        if tx == 0 and not draining:
            yield "start_ordinary_transaction", (1, draining, ddl), None
        if not draining:
            yield "close_new_admission", (tx, True, ddl), None
        if draining and not ddl and (not strict or tx != 1):
            yield "begin_ddl", (tx, draining, True), (
                "ddl_overlaps_live_transaction" if tx == 1 else None)
        if tx == 1:
            yield "commit_ordinary_transaction", (2, draining, ddl), (
                "old_transaction_commits_during_ddl" if ddl else None)
    return explore((0, False, False), step)


def settlement(separate):
    # One known admitted v1 attempt; authenticated exact evidence is abstracted.
    def step(s):
        admitted, result, member, v1_new_allowed, evidence_recorded = s
        if not admitted and member and v1_new_allowed:
            yield "admit_v1_attempt", (True, result, member, v1_new_allowed, evidence_recorded), None
        if admitted and not result:
            yield "effect_finishes", (admitted, True, member, v1_new_allowed, evidence_recorded), None
        if member:
            yield "revoke_membership", (admitted, result, False, v1_new_allowed, evidence_recorded), None
        if v1_new_allowed:
            yield "upgrade_new_work_to_v2", (admitted, result, member, False, evidence_recorded), None
        if result and not evidence_recorded:
            allowed = separate or (member and v1_new_allowed)
            target = (admitted, result, member, v1_new_allowed, allowed)
            yield "offer_exact_v1_evidence", target, (
                None if allowed else ("old_contract_evidence_rejected" if not v1_new_allowed else "revoked_member_evidence_rejected"))
    return explore((False, False, True, True, False), step)


def effect_cutoff():
    def step(s):
        permit, revoked, effect = s
        if not permit and not revoked:
            yield "authorize_exact_dispatch", (True, revoked, effect), None
        if not revoked:
            yield "revoke_membership", (permit, True, effect), None
        if permit and not effect:
            yield "previously_authorized_effect_occurs", (permit, revoked, True), (
                "physical_effect_after_revocation" if revoked else None)
    return explore((False, False, False), step)


def dag_order(parents):
    remaining = {n: set(ps) for n, ps in parents.items()}
    done = []
    while remaining:
        ready = sorted(n for n, ps in remaining.items() if not ps)
        if not ready:
            return None
        done.extend(ready)
        for n in ready:
            del remaining[n]
        for ps in remaining.values():
            ps.difference_update(ready)
    return done


def availability(u, intervention=None):
    # Server-side admission only: excludes client/network/object readiness and crypto.
    values = dict(u)
    overrides = intervention or {}
    def assign(name, value):
        values[name] = overrides.get(name, value)
        return values[name]
    local = assign("personal_ready", u["local_host"] and u["local_store"])
    core_db = assign("core_db", u["physical_db"] and u["core_namespace"])
    id_db = assign("id_db", u["physical_db"] and u["id_namespace"])
    issuer = assign("issuer_ready", u["id_runtime"] and id_db and u["id_keys"])
    login = assign("new_login", issuer and u["issuer_link"])
    identity = assign("identity_ready", u["cached_proof_within_policy"] or login)
    managed = assign("managed_admission_ready", core_db and u["core_runtime"] and
                     u["service_fresh"] and u["member_resource_grant"] and identity)
    return values


def main():
    names = ("local_host", "local_store", "physical_db", "core_namespace",
             "id_namespace", "id_runtime", "id_keys", "issuer_link",
             "cached_proof_within_policy", "core_runtime", "service_fresh",
             "member_resource_grant")
    checked = 0
    for bits in product((False, True), repeat=len(names)):
        u = dict(zip(names, bits))
        base = availability(u)
        no_id = availability(u, {"issuer_ready": False})
        assert base["personal_ready"] == no_id["personal_ready"]
        assert not no_id["new_login"]
        if not u["cached_proof_within_policy"]:
            assert not no_id["managed_admission_ready"]
        down = availability({**u, "physical_db": False})
        assert not down["core_db"] and not down["id_db"]
        assert not down["managed_admission_ready"]
        checked += 1
    bad_dependencies = {
        "schema_ready": {"migration_complete"},
        "maintenance_auth": {"schema_ready"},
        "migration_complete": {"maintenance_auth"},
    }
    corrected_dependencies = {
        "operator_proof": set(), "target_and_exclusion": set(),
        "maintenance_auth": {"operator_proof", "target_and_exclusion"},
        "migration_complete": {"maintenance_auth"},
        "schema_ready": {"migration_complete"},
    }
    assert dag_order(bad_dependencies) is None
    assert dag_order(corrected_dependencies) is not None
    results = {}
    for name, fn in (("disclosure", disclosure), ("maintenance", maintenance),
                     ("settlement", settlement)):
        weak, revised = fn(False), fn(True)
        assert weak["counterexamples"], name
        assert not revised["counterexamples"], name
        required = {"disclosure": "authorize_release",
                    "maintenance": "commit_ordinary_transaction",
                    "settlement": "offer_exact_v1_evidence"}[name]
        assert required in revised["successful_actions"], name
        results[name] = {"underspecified": weak, "revised": revised}
    cutoff = effect_cutoff()
    assert cutoff["counterexamples"]
    results["physical_cutoff_claim"] = cutoff
    results["availability"] = {"input_assignments": checked,
                               "intervention_assertions": "passed"}
    results["maintenance_dependencies"] = {
        "schema_dependent_auth_cycle_detected": True,
        "independent_auth_order": dag_order(corrected_dependencies)}
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
```
