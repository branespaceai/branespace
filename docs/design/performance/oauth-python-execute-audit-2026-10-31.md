# SQLite OAuth: actual Python execution audit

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

## Measurement and scope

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

## Calls by kind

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

## Calls by phase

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

## Reads by statement family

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

## Necessary semantics and avoidable repetition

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

## Evidence and verification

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
