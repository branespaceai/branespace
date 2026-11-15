# OAuth Python-call corrections

Date: 2026-10-31. Focused R&D; not release qualification.

The same SQLite typed `document.read` invocation, including automatic credential
refresh, now makes **588 product Python `execute()` calls, including 193 reads**.
The [previous direct-call audit](#before-change-sqlite-oauth-execution-audit) measured
1,226 calls and 710 reads. Both measurements exclude fixture activity and count
native Python calls, not table accesses or SQLite trigger executions.

| Measured operation | Before | After | Reduction |
| --- | ---: | ---: | ---: |
| Product `execute()` | 1,226 | 588 | 638 / 52.0% |
| Read `execute()` | 710 | 193 | 517 / 72.8% |
| Identical reads repeated inside an unchanged transaction | 138 | 0 | 138 |
| Separate `executemany()` | 4 | 4 | 0 |
| Pool lease acquisitions | 120 | 92 | 28 |
| Product physical handles used | 4 | 4 | 0 |
| Fixture `execute()` excluded | 22 | 22 | — |
| Fixture reads excluded | 17 | 17 | — |

Zero repeats refers to the audited condition: identical expanded SQL and bound
values, the same native connection and transaction, and no intervening non-read
operation. It does not prove an absolute minimum for every cross-boundary read.
The target was correct ownership and removal of identified redundant work, not a
predetermined percentage.

## Changes

- Permission candidates, current projection, latest canonical event and required
  revoked-grant provenance are acquired together on **SQLite, PostgreSQL, MySQL,
  Oracle and SQL Server**. The canonical/projection consistency checks, exact
  keys, malformed candidates, ordering and limit behavior remain.
- Direct OAuth writers acquire one current set of raw resource and permission
  facts inside an admitted transaction. Policy and the journal validate those
  same facts against the original transaction checkpoint. Facts are never a
  stored permission decision and cannot be reused after the owner closes.
- Read scopes reuse their admitted history. Writers acknowledge only their fixed
  repository writes. Callback mutations, including rolled-back savepoint writes,
  invalidate the original witness. SQLite transaction-control attempts also
  invalidate it; a row-change counter alone was insufficient.
- Nine private protocol steps no longer open duplicate database phases. Open/thread,
  runtime, deadline and protocol guards remain. Public authority checks and actual
  provider, vault and network boundaries retain fresh admission. The Agent
  normalized-response settlement check retains its separate authority check.
- The journal retains fence validation using the current writer facts, with the
  existing disconnect fallback. The host performs independent committed
  readback after each outer commit; duplicate wrapper readbacks were removed.
- Successful settlement no longer runs a separate read-only admission immediately
  before its writer repeats the same authority checks. Open/runtime/deadline and
  exact acknowledged-marker checks remain, followed by fresh writer admission,
  compare-and-swap and independent committed readback. Regressions verify that an
  old acknowledgement cannot be adopted and a revoked required grant cannot
  produce successful settlement.
- SQLite skips a participant query when the preceding relation query returned no
  IDs. The other four adapters already behaved this way. Checks for missing
  expected relations and malformed unexpected relations remain.
- Native validation exposed a MySQL mutation-profile inconsistency: its normal
  profile grants SELECT on five vector views, but its mutation-profile validator
  rejected those same grants. It now accepts exactly those views with SELECT
  only. Unknown objects, foreign schemas, write privileges and missing mutation
  guards remain rejected; no database grants or schema profile were changed.
- Oracle's idle-custody query exceeded its existing five-second native limit even
  with three events. Separating the state and event evidence branches within the
  same SQL statement completed in 0.177 seconds in the isolated native probe,
  returning the same five rows and passing the same decoder. The shared composer
  also separates these branches for SQL Server. No evidence, authority check or
  timeout was removed. The ordinary Oracle invocation then passed its previously
  failing final idle check.

These changes use the selected database and existing host storage interfaces.
They add no feature-plugin database access, SQL, global connection cache or
cross-plugin import. The optional private fence argument is used only with the
shared internal journal implementation. Other storage implementations retain the
public journal signature and their native fence acquisition. The shared adapter
binds its private argument through an optional, side-effect-free command factory;
the application imports no journal implementation. The journal port
now explicitly documents its participation in the existing admitted-writer
contract: join the exact writer, acknowledge only owned writes, and leave commit
and committed acknowledgement to the host. Exact API admission covers this
unreleased contract clarification.

## Calls by phase

Rows are exclusive; child phases are not added to their parents.

| Phase | Before `execute()` | After `execute()` | Before reads | After reads |
| --- | ---: | ---: | ---: | ---: |
| Capability preparation | 13 | 11 | 7 | 5 |
| Invocation entry validation | 13 | 11 | 7 | 5 |
| Initial authorization | 33 | 23 | 20 | 9 |
| Token-refresh coordinator | 176 | 176 | 23 | 23 |
| Checks before/after refresh | 42 | 30 | 24 | 12 |
| Resource reservation | 191 | 50 | 141 | 22 |
| Resource protocol currentness | 406 | 200 | 232 | 80 |
| Resource dispatch record | 162 | 39 | 122 | 17 |
| Response settlement | 190 | 48 | 134 | 20 |
| **Total** | **1,226** | **588** | **710** | **193** |

The remaining 193 reads comprise 55 permission acquisitions, 103 closed OAuth
and projection queries, 20 storage admission queries, 11 direct-journal reads and
four profile-change cursor queries. Protocol currentness now has 20 checks,
each with four reads: current acquisition and independent confirmation. There
are also the two checks around refresh, initial authorization and writer checks.
Writer policy checks themselves issue no SQL because the enclosing writer has
already acquired their facts.

Of the 588 `execute()` calls, 193 read data, 61 mutate data, 208 control
transactions and 126 execute PRAGMAs. The four separate relation-participant and
adjacency batches are unchanged. The PRAGMAs include 92 per-checkout timeout
assignments. Those remain because legal callers can change the connection's
timeout; cached knowledge of the setting would be unsafe without additional
ownership machinery. The other PRAGMAs concern writer admission/timeouts and
opening a connection. Fewer unnecessary phases reduce this overhead too.

No transaction or lease spans the tested handler, vault or socket effects.
Fresh acquisition at those boundaries, independent confirmation, durable
reservation/dispatch/settlement and uncertain-outcome handling remain.

## Verification and evidence

Final SQLite capture:
[`/private/tmp/brane-oauth-corrected-final-stcaodz7/`](/private/tmp/brane-oauth-corrected-final-stcaodz7/).
Its 8,127-file frozen source manifest has SHA-256
`66c4277cd00a5c021fae6f56eaf89622f5b45e292e01ca068799c237d6fe8381`.
The deterministic sockets/vault and fixture exclusion are unchanged from the
baseline. Every native execution returned and has an associated trace identity;
there are no unmatched traces or observer errors. The removed optional
`direct.writer_authorization` method label is reported as unavailable; native
calls remain fully observed and attributed to their enclosing writer phases.
The full disposable fixture closed all 54 handles it opened, with a peak of five
and none remaining. No Python source changed after this measurement.

- [Complete statement/callsite/phase table](/private/tmp/brane-oauth-corrected-final-stcaodz7/statement-phase-breakdown.md)
- [Normalized SQL shapes](/private/tmp/brane-oauth-corrected-final-stcaodz7/normalized-sql.md)
- [Raw native-call evidence](/private/tmp/brane-oauth-corrected-final-stcaodz7/execution.json)
- [Machine-readable breakdown](/private/tmp/brane-oauth-corrected-final-stcaodz7/breakdown.json)
- [Independent reconciliation](/private/tmp/brane-oauth-corrected-final-stcaodz7/independent-reconciliation.json)
- [Scenario log](/private/tmp/brane-oauth-corrected-final-stcaodz7/run.log)

The reusable diagnostic is
[`tests.integration.extensions.authorization.costs.scenario`](../../../tests/integration/extensions/authorization/costs/scenario.py).
Exact final command, run with the frozen `source` directory as the working directory:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m tests.integration.extensions.authorization.costs.scenario --output-dir /private/tmp/brane-oauth-corrected-final-stcaodz7 --manifest /private/tmp/brane-oauth-corrected-final-stcaodz7/source-manifest.json
```

It verifies one refresh, one resource send with the renewed token, unchanged
binding, exactly one credential-revision increment, expected response, and durable
`reserved → dispatch_started → succeeded` state. Profiling overhead makes its
elapsed time unsuitable as a production latency benchmark.

Focused coverage includes permission consistency and malformed inputs; raw and
normalized credential reflection; missing response admission; precommit rollback;
postcommit acknowledgement loss; retirement of an uncertain writer; same-history
graph corruption; foreign session/scope/checkpoint/thread; intervening writes;
savepoint rollback; and transaction replacement.

The original new rollback test attempted a nested transaction and could pass
before its write ran. That result was withdrawn as rollback evidence. The
corrected test uses native savepoint SQL and explicitly asserts completion of the
write and rollback before checking rejection of stale facts. All five supported
databases have passed that corrected test.

The 14 diagnostic tests pass. The 43 local protocol/transport/bearer tests pass,
as do the two settlement adversaries (14.868 seconds). The final optional-factory/
facade and writer-fact tests pass (two tests, 32.063 seconds). The exact public-signature facade has no
shared-journal inheritance and still performs native fence validation, succeeds,
and releases storage before effects. Test inventory validation discovers 25,280
tests across 1,952 modules; discovery is not execution of that suite.

The effect-lease test observer now monitors only the same handler, vault and
socket function entries using local Python monitoring events. Its former global
profiler added substantial overhead to native deadline diagnostics. The exact
SQLite Direct ordinary/refresh cases pass with the same three/nine observed
effect entries and zero active leases. Both observer variants were checked in
separate processes; monitoring cleanup and occupied tool slots were also checked.
Those fixture timings are not production benchmarks. The SQL-call meter remains
a separate diagnostic and does not supply latency claims.

Focused local commands include:

```sh
.venv/bin/python -B -m unittest tests.integration.extensions.authorization.costs.test_native_calls tests.integration.extensions.authorization.costs.test_analysis
.venv/bin/python -B -m unittest tests.unit.connections.test_typed_oauth_context tests.unit.connections.test_oauth_resource_http tests.unit.app.services.secrets.test_mcp_bearer_response
.venv/bin/python -B -m unittest tests.unit.substrate.storage.authorization.test_history_reuse
.venv/bin/python -B -m tools.repository.test_tiers validate
```

These respectively passed 14 diagnostic tests, 43 local-guard tests, eight
mutation-profile tests and discovery/inventory validation. Scoped Ruff lint and
format checks passed on all 42 Python files changed in this follow-up. Source
scope is compared with the original frozen audit tree, including files already
untracked in the pre-existing worktree.

Native coverage uses each adapter's normal installed profile. The six shared
Direct cases cover ordinary invocation/replay, automatic refresh and dispatch,
exact writer-fact lifetime, intervening writes, actual savepoint rollback and
transaction replacement. Their successful runs are recorded across staged R&D
captures; this is not a single final-source exhaustive suite. Query-call totals
above are the measured SQLite scenario, not claimed counts for every engine.

| Database | Focused coverage | Evidence |
| --- | --- | --- |
| SQLite | Direct workflows and writer adversaries; permission semantics; public-signature fallback; settlement revocation/stale acknowledgement | Final capture and focused logs above |
| PostgreSQL | Nine permission cases and all six Direct cases, including corrected native savepoint replay | [Selector/source summary](/private/tmp/brane-oauth-pg-validation-summary.json) |
| MySQL | Nine permission cases, all six Direct cases and mutation-profile retention | [Completion summary](/private/tmp/brane-mysql-oauth-completion.json) |
| Oracle | Ten permission cases and all six Direct cases | [Selector/source summary](/private/tmp/brane-oracle-oauth-completion-20261031.json) |
| SQL Server | Nine permission cases and all six Direct cases, including final automatic refresh | [Selector/source summary](/private/tmp/brane-sqlserver-oauth-completion.json) |

Native setup and profiling failures remain in the execution ledger alongside
their corrected replays. Product deadlines, native call limits and permission
requirements were preserved. All completed native captures verified source
hashes and removed their exact disposable database resources. The final Oracle
and SQL Server refresh replays passed with the unchanged deadlines; no native
case or owned-fixture cleanup remains pending. Detailed failure/replay history is
preserved in the [execution ledger](storage-performance-execution-2026-10-30.md).

The focused architecture run initially reported four failures in 93 tests. The
new direct implementation import was removed; its exact boundary test now passes.
The remaining three failures reproduce with identical offender sets against the
pre-change frozen source: the permission observation module's existing data-layer
imports, and two checks flagging existing `context_profile` persistence. Their
[baseline comparison](/private/tmp/brane-oauth-architecture-baseline-comparison.json)
is retained; they are not reported as passing checks.

The broader public Agent workflow was also attempted. It fails before OAuth at
the model/function-tool stage; the ordinary case reproduces against the frozen
pre-change source. That is an existing limitation of this fixture, not a passing
Agent end-to-end claim. The Agent local-guard unit tests pass. No live home,
installed plugin, release bundle, schema profile or compatibility lock was changed.

## Before-change SQLite OAuth execution audit

Date: 2026-10-31. Mode: focused R&D investigation, not release qualification.

This is the preserved **before-change** audit. The subsequent
[implementation and repeated measurement](oauth-call-reduction-2026-10-31.md)
records 588 product executions and 193 reads, with the same fixture exclusion.

One typed `document.read` invocation, including capability preparation and an
automatic OAuth credential refresh, made **1,226 product Python `execute()`
calls plus four `executemany()` calls**. Of the `execute()` calls, **710 were
reads**. Substantial avoidable work remains in the surrounding resource
authorization path; the remaining count is not an architectural minimum.

The existing integration fixture contributed another **22 `execute()` calls**,
including **17 reads**. They are excluded from every product total below.
Consequently, the earlier **727 read trace events reconcile exactly to 710
product reads plus 17 fixture reads** in this current-source run.

### Measurement and scope

The scenario uses the real preparation, typed provider, authorization,
transaction, projection and SQLite paths from
[the typed OAuth fixture](../../../tests/integration/extensions/authorization/discovery/test_typed_source.py).
Its token/resource sockets and vault are deterministic test substitutes.
Setup, initial sign-in, grants, post-action assertions and cleanup have separate
measurement windows. The in-flight fixture inspection at
`OAuthDiscoveryScenario.network.connect → inspect()` runs unchanged but has an
explicit exclusion scope, including its own database opening and history read.

The meter observes CPython native `c_call` events on unchanged
`sqlite3.Connection` and `sqlite3.Cursor` objects. SQLite trace callbacks identify
the statement associated with each call; they do not increment the Python-call
counter. No connection subclass or proxy was introduced by the diagnostic:
changing the exact native type would disable some existing materialization paths
and distort the measurement.

All 1,248 `execute()` calls, including the fixture, returned and had one
associated SQL shape. Trigger repetitions explain additional mutation trace
events, not additional Python calls. There were no `executescript()` calls,
unmatched SQL traces, failed executions, or observer errors. The observed
WITH-prefixed statements all select data. Fetch methods are recorded separately
and do not enter execution totals.

SQL literals and bind values are not published. The complete breakdown groups
normalized SQL shape, source callsite and Python method; literal redaction can
merge different static SQL constants. Identical expanded SQL, including values,
is tracked separately with opaque per-run equality IDs. The temporary HMAC key
and digests are not saved. An equality ID establishes equal SQL and values,
not equal database state across different transactions.

### Calls by kind

| Product operation | Python calls |
| --- | ---: |
| `SELECT` | 462 |
| `WITH … SELECT` | 248 |
| `INSERT` | 28 |
| `UPDATE` | 33 |
| `BEGIN` / `BEGIN IMMEDIATE` | 137 |
| `ROLLBACK` | 129 |
| `COMMIT` | 8 |
| `SAVEPOINT` / `RELEASE` | 24 |
| `PRAGMA` | 157 |
| **Total `execute()`** | **1,226** |
| Separate `executemany()` calls, relation participant/adjacency batches | **4** |

The excluded fixture calls are 17 SELECT, three PRAGMA, one BEGIN and one
ROLLBACK. The complete action therefore made 1,248 `execute()` calls and four
`executemany()` calls before fixture exclusion.

### Calls by phase

These rows are exclusive and sum to the product totals. Parent and child phases
are not added together. Reservation and settlement include their own inspections
and writer-authority checks. The pre/post-refresh row combines the checks on
both sides of the actual refresh coordinator.

| Phase | `execute()` | Read `execute()` | `executemany()` |
| --- | ---: | ---: | ---: |
| Capability preparation | 13 | 7 | 0 |
| Invocation entry validation | 13 | 7 | 0 |
| Initial authorization | 33 | 20 | 0 |
| Actual token-refresh coordinator | 176 | 23 | 4 |
| Checks before/after refresh | 42 | 24 | 0 |
| Resource reservation | 191 | 141 | 0 |
| Resource protocol currentness checks | 406 | 232 | 0 |
| Resource dispatch record | 162 | 122 | 0 |
| Response settlement | 190 | 134 | 0 |
| **Total** | **1,226** | **710** | **4** |

The resource protocol row contains **29 calls to `require_current()`**, each
costing 14 `execute()` calls: eight reads, two PRAGMAs, two BEGINs and two
ROLLBACKs. Two further such checks bracket refresh; one belongs to settlement.
Three writer-specific currentness checks use the more expensive legacy path.
Not every currentness invocation represents a distinct external-effect boundary.

### Reads by statement family

The [complete statement/callsite/phase table](/private/tmp/brane-oauth-execute-l7_ytczm/statement-phase-breakdown.md)
contains all 99 product shape/callsite/method groups, including transaction,
mutation and PRAGMA calls. Its SQL IDs link to the
[full normalized SQL dictionary](/private/tmp/brane-oauth-execute-l7_ytczm/normalized-sql.md).
The [machine-readable breakdown](/private/tmp/brane-oauth-execute-l7_ytczm/breakdown.json)
also records distinct expanded-SQL identities and repeated reads within a snapshot.

| Statements / family | Read calls |
| --- | ---: |
| Permission candidate CTE; grant projection; latest canonical permission event | 73 + 73 + 73 = **219** |
| Current storage admission; bootstrap header; canonical identity; history heads | 52 + 22 + 22 + 22 = **118** |
| Closed OAuth facts and resource-use projections, including current source inputs | **120** |
| Registration graph: branes; relations; participants; adjacency | 25 + 25 + 25 + 25 = **100** |
| Registration publication; selection publication; four historical-parent queries; slot/head queries | 14 + 11 + 44 + 12 = **81** |
| Plugin activation facts | **18** |
| Connection facts and defaults | **18** |
| Profile revision/change cursors | **16** |
| Direct resource invocation event reads | **12** |
| Recipient-rejection checks | **8** |
| **Total** | **710** |

### Necessary semantics and avoidable repetition

Fresh authority observations are needed at real vault, provider and network
boundaries, after relevant mutations, and when settling the result. Durable
reservation, dispatch, refresh publication and settlement must remain, including
their uncertain-outcome handling. Independent confirmation cannot simply reuse
the observation that it is supposed to confirm. These obligations do not justify
every SQL statement currently used to implement them.

**1. Reuse facts already read in the same unchanged snapshot.** The capture
contains **138 repeated read executions with identical expanded SQL and bound
values on the same connection and transaction**. Every first/repeated interval
was checked: no non-read statement intervened on that connection, and the
repeated queries contain no volatile/time functions. These are concrete reuse
candidates, not a measured post-change saving.

| Repeated facts within an unchanged transaction | Repeat calls |
| --- | ---: |
| Registration/selection graph | 51 |
| Storage identity and history | 44 |
| Registration/selection publication and historical parents | 27 |
| Plugin activation | 6 |
| Connection facts | 6 |
| Other journal/currentness facts | 4 |
| **Total** | **138** |

For example, native call 576 reads registration publication, then call 618 reads
the identical publication through current-slot validation. Calls 578/620 repeat
its graph. Calls 574/632 repeat selection publication. Calls 554/604 repeat
connection facts during two origin-resolution helpers. The raw evidence retains
their exact call chains and phase IDs.

The writer path explicitly still composes independent authorization helpers in
[`oauth.py:173`](../../../branespace/app/services/governance/capabilities/invocations/oauth.py#L173).
[`readiness.py:605`](../../../branespace/app/services/governance/authorizations/lifecycle/readiness.py#L605)
loads a saved selection and then resolves the source again. Historical and
current selection readers independently reload registration publication/graph
facts. The correction should share snapshot-bound facts and continue to validate
current slots, parents, participants and policy from those facts.

**2. Batch the three permission statements.** The one active permission grant
is read **73 times through three statements**, producing 219 reads. The candidate
list is followed by a projection lookup and latest-event lookup in
[`current.py`](../../../branespace/data_layer/sqlite/governance/permissions/current.py).
Their data can be acquired together in the same snapshot. A one-query equivalent
would remove 146 calls at the observed 73 acquisitions, before reducing any
redundant acquisitions. That is a design opportunity, not an implemented result.
Canonical-only malformed candidates, projection/event disagreement, revocation,
exact types and independent confirmations must retain their existing semantics.

**3. Separate local protocol guards from database admission.** A conservative
subset of seven internal guard invocations accounts for **98 executes, including
56 reads**. The observed phase IDs are 95, 107, 150, 178, 182, 194 and 198:

- internal endpoint-property access after the enclosing dispatch entry check;
- binding-digest access after the address preparation's post-DNS check;
- bearer reading immediately before the vault wrapper's own pre-read check;
- checks before/after local raw-response scanning; and
- checks before/after local normalized-response scanning.

These internal steps can use local lifetime/protocol checks or already acquired,
correctly scoped facts. Keep the public/enclosing admission checks, actual vault
pre/post checks, network and provider boundaries, deadline/runtime checks, and
settlement authorization. The relevant paths are
[`resource.py`](../../../branespace/app/services/governance/authorizations/custody/resource.py)
and [`mcp_bearer_response.py`](../../../branespace/app/services/governance/secrets/mcp_bearer_response.py).
The refresh coordinator already distinguishes local custody guards from effect
admission; the ordinary protected-resource path does not do so consistently.

These seven phases do not overlap the 138 same-snapshot repeats. Permission
batching overlaps their permission reads, so the opportunities must not be
summed into a promised final count.

**4. Reduce session overhead after fixing acquisition boundaries.** The 298
transaction-control executions include 129 read transaction BEGIN/ROLLBACK pairs,
eight writer BEGIN/COMMIT pairs and 12 SAVEPOINT/RELEASE pairs. Combining redundant
acquisitions removes their transaction overhead too. The 157 PRAGMAs include 120
`busy_timeout` assignments, one at each pooled checkout. Avoiding an already-known
unchanged setting is a further candidate, but writer timeout changes/restoration
and nonblocking admission semantics must remain correct. This audit does not
establish a removable-call count for that change.

Physical reuse and logical acquisition are different: the action used four
product physical handles across 120 pool lease acquisitions. One product handle
was opened during the action; the fixture opened its own additional handle.
The full disposable fixture peaked at five open handles and closed all 54 it
opened. Setup openings are not charged to the action.

### Evidence and verification

Capture: `/private/tmp/brane-oauth-execute-l7_ytczm/`. Source was copied before
execution; the 8,114-file source-manifest SHA-256 is
`cf7c52a47659b6bf45221000303dd87c1ae3198b7af5c782deebf921741b6c91`.
The capture contains the frozen source, harness hashes, raw call records, phase
tree, fixture exclusion, source call stacks and statement identities. It is
disposable local R&D evidence, not a release artifact.

- [Raw call evidence](/private/tmp/brane-oauth-execute-l7_ytczm/execution.json)
- [Scenario runner](/private/tmp/brane-oauth-execute-l7_ytczm/run.py)
- [Direct native-call meter](/private/tmp/brane-oauth-execute-l7_ytczm/oauth_direct_meter.py)
- [Focused meter tests](/private/tmp/brane-oauth-execute-l7_ytczm/test_oauth_direct_meter.py)
- [Scenario log](/private/tmp/brane-oauth-execute-l7_ytczm/run.log)
- [Meter-test log](/private/tmp/brane-oauth-execute-l7_ytczm/meter-tests.log)

Exact focused commands, run from the repository root:

```sh
.venv/bin/python -B /private/tmp/brane-oauth-execute-l7_ytczm/run.py
PYTHONPATH=/private/tmp/brane-oauth-execute-l7_ytczm/source:/private/tmp/brane-oauth-execute-l7_ytczm .venv/bin/python -B /private/tmp/brane-oauth-execute-l7_ytczm/test_oauth_direct_meter.py -v
.venv/bin/python -B /private/tmp/brane-oauth-execute-l7_ytczm/analyze.py
.venv/bin/python -B /private/tmp/brane-oauth-execute-l7_ytczm/render.py
git diff --check
```

The scenario passed: one refresh request, one resource send with the renewed
credential, unchanged binding, credential revision incremented once, expected
response, and durable `reserved → dispatch_started → succeeded` resource records.
All cleanup completed. The three focused meter tests passed, covering unchanged
native types, retained handles, cursor/connection calls, fixture exclusion,
trigger multiplication, implicit transactions, batches/scripts, failed SQL,
nested calls, parameter equality and literal redaction.

Independent reviews reconciled every native call and trace, checked the fixture
exclusion, and challenged the duplicate/scope analysis. The instrumented action
took 37.73 seconds; that duration includes substantial profiling overhead and is
not a production latency measurement. No product code changed. No optimization
savings, other database engines, concurrent revocation changes or release gates
were tested by this investigation.
