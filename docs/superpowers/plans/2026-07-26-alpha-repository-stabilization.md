# Alpha Repository Stabilization Plan

Date: 2026-07-26

Status: Active implementation and verification plan

Authority: This plan is non-authoritative. It implements existing architecture
without accepting, amending, or superseding an ADR. Accepted ADRs and their
exact normative companions govern whenever this plan conflicts with them.

Governing decisions: ADR-004, ADR-005, ADR-016, ADR-040, ADR-042, ADR-097,
ADR-117, ADR-118, ADR-121, ADR-122, and ADR-123.

## Purpose

Prepare Core and its external first-party plugins for the first integrated
alpha without changing feature semantics during the repository refactor.

The stabilization has six outcomes:

1. one reproducible green pre-refactor baseline and one truthful alpha
   acceptance matrix;
2. coherent bounded package categories instead of large flat catalogs;
3. no handwritten source or test file above 1,000 physical lines;
4. enforceable hub-versus-leaf directory shape and direct-child budgets;
5. a tiered test suite with explicit support modules and faster focused
   feedback; and
6. evidence-backed consolidation of tests and architecture records without
   losing behavior, fault detection, authority, or history.

This is a controlled pre-alpha migration, not a cosmetic rename and not a
feature implementation plan for ADR-123.

## Non-Goals

The refactor does not:

- move concrete agent, Memory, computer, model-provider, plugin-manager, or Web
  Shell behavior into the kernel;
- add a generic capability invoker, service locator, plugin RPC layer, shared
  mutable plugin state, or direct plugin-to-plugin call;
- publish the missing ADR-123 capability package or claim its production
  profile is implemented;
- create a new numbered ADR merely to describe file moves, tests, acceptance
  rows, or rollout sequencing;
- preserve every private Python import path through permanent compatibility
  shims;
- delete tests because they are long, slow, similarly named, or covered by
  line coverage; or
- delete Accepted ADR identities because the corpus is large.

## Starting Evidence

The initial audit used the current worktrees below:

| Repository | Branch | HEAD | Initial state |
| --- | --- | --- | --- |
| Core | `codex/test-only-dynamic-agent-callback-proof` | `80650773769e4b367f6c9ada36af92c291d96e4c` | Pending approved ADR-123 documentation and metadata tests |
| Agentic engine | `codex/test-only-dynamic-agent-callback-proof` | `8112b10085e79c770bdca405bdb5ad947c4e1e46` | Clean |
| Memory | `codex/memory-revectorization-proof` | `62c8b4a2a936e5c40747ff75043506809e9ae898` | Untracked `.idea/` only |
| Local computer resource | `codex/macos-computer-provider` | `0c9a6aa2eabcb2df05855ee0fc54eeeda29f46ad` | Clean |

These commits are evidence coordinates, not release pins. A release baseline
requires clean commits and independently verified external pins after the
refactor.

### Structural inventory

| Area | Current size |
| --- | ---: |
| Production/plugin Python | 525 files, 163,938 physical lines |
| Tests | 341 Python files, 232,995 physical lines |
| Production files above 1,000 lines | 35 |
| Test files above 1,000 lines | 60 |
| `branespace/app/services` direct packages | 42 |
| `branespace/kernel/domain` direct modules | 44 |
| `tests` direct Python modules | 340 |
| Test methods | 4,540 |
| Unique direct test-module import pairs | 210 |

No exact duplicate test bodies were found. Broad deletion is therefore not
supported by the initial evidence.

The import-pair metric is the set of `(importer module, imported
tests.test_* module)` pairs found by Python AST inspection. The initial
catalog contains 214 such import statements across 118 importers and 62
imported test modules. This definition is intentionally reproducible and does
not confuse the number of imported symbols with dependency edges.

The UTF-8, newline-terminated, sorted pre-refactor test-ID inventory has SHA-256
`f10113830211693160881b7cc8a5312b147208835fad078a7a6d14e9222a6d3e`.
It must be regenerated immediately before the first test move because adding
architecture-policy tests intentionally changes the set.

### Verified evidence before structural moves

The initial complete suite ran 4,540 tests in 2,382.795 seconds with three
expected opt-in or host-restricted skips. Architecture-policy and support
extraction then intentionally added 17 guard tests without adding tests through
the support modules.

The settled pre-structural tree has:

- 4,557 discovered test IDs with reproducible sorted newline-terminated
  SHA-256
  `591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`;
- a generic architecture scan covering 913 governed source files and 96 Python
  packages, with zero errors;
- 105 exact temporary debt entries: 95 handwritten files above 1,000 physical
  lines and 10 packages above 16 direct children;
- 17 passing isolated architecture-guard tests;
- 691 passing tests across all 48 fixture-import consumers;
- 210 to 175 unique direct test-module import pairs, 214 to 179 import
  statements, and zero stale imports of the extracted helpers; and
- an instrumented complete run of 4,557 tests in 2,279.408 seconds with three
  expected skips, no failure or error, the expected test-ID digest, and an
  unchanged owned-tree digest.

The timing inventory is stored outside the repository at
`/private/tmp/branespace-pre-structural-test-timings.json`. The median test took
0.015 seconds, while 36 tests took at least 10 seconds. The slowest ten tests
consumed 12.76% of total test time and the slowest 50 consumed 33.90%.
Memory-aware coordination, operation-database, provider-database-admission, and
execution-preparation modules dominate this tail. Test-tier work must therefore
separate fast feedback from these valuable high-cost integration and
coordination proofs rather than deleting them.

The timing record's `test_id_sha256` field contains
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`,
which is reproducible from the record's own 4,557 IDs using the documented
sorted newline-terminated serialization. The previously recorded `7a2d33...`
value serialized the two literal characters `\` and `n` after each ID rather
than a newline byte. Both the saved pre-structural inventory and the live
inventory reproduce `591db791...`, and the two sorted ID sequences compare
byte-for-byte equal with zero additions or removals. Subsequent identity gates
use exact sequence equality plus this canonical digest.

## Repository Architecture Policy

### Source-file budget

Physical lines include comments and blank lines.

| Physical lines | Policy |
| ---: | --- |
| 0–800 | Within the design target |
| 801–1,000 | Warning and review |
| More than 1,000 | Hard violation |

The rule applies equally to production code and tests. The initial migration
may record each pre-existing handwritten violation as exact legacy debt so the
repository can adopt the guard before all 95 files are split. That ledger may
only shrink, transfer under the exact rule below, or lower ceilings; it is not
precedent for adding another handwritten violation. Separately, an exact
machine-generated or vendored tracked source may receive a reviewed temporary
generated-source exception. Handwritten tests receive no category-wide
exemption.

Because existing debt cannot be removed atomically, adoption uses an exact
ratchet ledger:

- every current violation names one exact path, current ceiling, owner,
  reason, and finite review date;
- a new violation or growth above the recorded ceiling fails;
- if a governed value falls but remains above its hard limit, the same change
  lowers its exact ceiling; once it reaches the limit, the same change removes
  the entry;
- a byte-identical atomic move may transfer one entry from its old exact path
  to one new exact path only when rule, ceiling, owner, reason, and review date
  are unchanged, the old path disappears in the same change, and neither entry
  count nor aggregate ceilings grow;
- any non-byte-identical file move to a new path must resolve the file below
  1,001 lines in that same change;
- a resolved, missing, duplicate, expired, wildcard, prefix, or traversal
  exception fails as stale; and
- all exceptions are removed before this plan is complete.

The equivalent lowering, removal, and exact byte-identical transfer rules apply
to direct-child debt.

### Hub-versus-leaf packages

Every Python package is one of:

- **hub:** `__init__.py`, optional conventional `__main__.py`, and
  source-bearing child package branches only;
- **leaf:** `__init__.py` and direct modules only;
- **neutral:** no direct modules and no child packages.

A package containing both direct modules and source-bearing child package
branches is an unwaivable hard violation. An immediate child directory
containing owned Python source counts even if it omits `__init__.py`, so a
namespace-style directory cannot bypass the rule. `__init__.py` and
`__main__.py` still receive file-size checks but do not make a hub mixed.

This rule applies during the migration. A wave may not create a temporary
mixed package.

### Direct-child budget

Count direct modules plus direct child packages:

| Direct children | Policy |
| ---: | --- |
| 0–16 | Normal |
| 17–32 | Exact reviewed and ratcheted package budget required |
| More than 32 | Hard violation with a temporary legacy debt entry |

Every migrated package finishes at no more than 16 direct children. The
temporary migration ledger contains no permanent fanout exception. A future
decision to tolerate a larger bounded context would require a separate review
outside this stabilization ledger and cannot weaken this completion gate.

### Generic enforcement

The policy scanner must discover tracked and non-ignored untracked files with:

```text
git ls-files --cached --others --exclude-standard -z
```

It must not encode a catalog of current package names. Source symlinks fail
closed. Scalar policy belongs in `pyproject.toml`; exact temporary debt belongs
in a separate TOML ledger. The scanner and its own tests remain small and
stdlib-only.

## Stable Plugin-Author Import Surface

Production plugin artifacts currently import private `kernel.domain` modules.
Moving those modules without first defining an intentional public import
surface would either break plugins silently or preserve the flat package
through permanent shims.

Before moving affected domain modules, introduce this thin facade:

```text
branespace/plugin_api/
  __init__.py
  contracts/
    __init__.py
    models/
      __init__.py
      infer_v1.py
      embed_v1.py
    computer/
      __init__.py
      trusted_host_v1.py
  runtime/
    __init__.py
    computer/
      __init__.py
      execution_v1.py
```

The facade contains 35 exact identity re-exports:

| Versioned leaf | Exact exports |
| --- | --- |
| `contracts/models/infer_v1.py` | `MODEL_INFER_CAPABILITY_NAME`, `MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_INFER_CONTRACT_ID`, `MODEL_INFER_CONTRACT_DIGEST`, `MODEL_INFER_REQUEST_SCHEMA_ID`, `MODEL_INFER_RESPONSE_SCHEMA_ID`, `ModelInferenceContractValidationError`, `ModelInferenceRequest`, `ModelInferenceResponse`, `selected_model_id` |
| `contracts/models/embed_v1.py` | `MODEL_EMBED_CAPABILITY_NAME`, `MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID`, `MODEL_EMBED_CONTRACT_ID`, `MODEL_EMBED_CONTRACT_DIGEST`, `ModelEmbeddingContractValidationError`, `ModelEmbeddingRequest`, `ModelEmbeddingResponse`, `ModelEmbeddingVectorSpace`, `validate_model_embed_response_for_vector_space` |
| `contracts/computer/trusted_host_v1.py` | `COMPUTER_EXECUTE_CAPABILITY_NAME`, `COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID`, `COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID`, `COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST`, `COMPUTER_EXECUTE_REQUIRED_RISK_CLASS`, `COMPUTER_EXECUTE_MAX_STREAM_BYTES`, `COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION`, `ComputerExecutionRequest`, `ComputerExecutionResponse`, `COMPUTER_EXECUTION_LIMITS_SCHEMA_ID`, `COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID`, `ComputerExecutionLimits`, `ComputerResourceAffordances`, `ComputerResourceDescriptorDeclaration`, `ComputerResourceShellProfile` |
| `runtime/computer/execution_v1.py` | `ComputerExecutionProviderContext` |

The facade:

- re-exports exact underlying objects rather than copying or subclassing them;
- uses explicit closed `__all__` declarations on versioned leaves and empty
  `__all__` declarations on every intermediate package;
- exposes only provider-visible request, response, validation, identity, safe
  descriptor, limit, and provider-context values already required by deployed
  artifacts;
- exposes no registry, loader, mounted runtime, app service, store, port,
  authority sealer, generic invoker, or service locator; and
- proves no ADR-117 compatibility, ADR-118 artifact identity, conformance,
  binding, routing, policy, or authority merely by being imported.

ADR-004's 2026-07-28 in-place amendment is the architecture authority for this
exact facade. This plan supplies only its implementation and verification
sequence.

The synchronized pre-alpha cutover migrates OpenAI, Ollama, the macOS computer
provider, and any non-deployed agent adapters before relocating internal
implementations. Changed plugin artifact bytes require deliberate release
version bumps, new ADR-118 artifact revisions, clean Core pins, reactivation,
restart, and external acceptance.

The audited release changes are OpenAI `0.1.4` to `0.1.5`, Ollama `0.1.5` to
`0.1.6`, and macOS computer `0.3.0` to `0.3.1`. The non-deployed agent adapter
change does not alter its declared runtime artifact bytes. Memory production
artifacts do not import private Core modules and require no facade change.
Generic `RiskClass`, authority objects, sealers, registries, loaders, mounted
runtimes, bindings, and generic invocation services remain private.

External integration tests may continue to exercise explicitly pinned Core
internals while they are migrated. Those test imports do not become public
plugin API.

## Target Taxonomy

### Application services

`branespace/app/services` becomes a hub with these agenda packages:

| Agenda | Exact current service packages |
| --- | --- |
| `substrate_inspection` | `branes`, `events`, `objects`, `relations`, `runtime`, `settings` |
| `plugin_management` | `activated_plugin_contracts`, `plugin_contracts`, `plugins`, `plugin_settings`, `plugin_settings_schemas` |
| `capabilities` | `capabilities`, `capability_admissions`, `capability_bindings`, `capability_invocation_envelopes`, `capability_invocation_preflights`, `capability_invocation_traces`, `capability_invocations`, `capability_routes` |
| `models` | `model_inference`, `model_embedding`, `model_provider_options` |
| `agent_runs` | `agent_runs`, repartitioned internally into `core` and `memory_aware` |
| `memory` | `memory_operations`, `memory_provider_databases`, `memory_revectorizations` |
| `local_access` | `command_idempotency`, `http_command_authority`, `local_http_agent_runs`, `local_http_capability_invocations`, `local_http_connections`, `local_http_memory_aware_agent_runs`, `local_http_secrets`, `local_http_setup`, `shell_authority_handoff` |

The final services root retains the seven already coherent bounded packages
`computer_executions`, `connections`, `conversations`, `permissions`,
`plugin_runtime`, `runtime_connection_context`, and `secrets`. Together with
the seven agenda hubs above, final root fanout is 14. Agenda packages are
structural hubs; their bounded service packages are leaves.

Two current leaves must split during their atomic agenda move:

- `agent_runs/core` receives the eight shared agent-run modules, while
  `agent_runs/memory_aware` receives `foreground.py` and the ten explicitly
  Memory-aware modules;
- `memory/memory_operations` becomes sibling leaves
  `operation_contracts` (five modules), `operation_authority` (five),
  `operation_coordination` (three), `operation_databases` (two), and
  `operation_invocations` (five); `memory_provider_databases` (five) and
  `memory_revectorizations` (16) become the separate `provider_databases` and
  `revectorizations` leaves.

The Memory agenda is gated by a same-cutover decomposition proof, not merely
by path mapping. All six oversized `memory_operations` files contain absolute
intra-agenda imports, so moving them would make existing source debts
non-byte-identical. `plans.py` (2,698 lines), `active_generation_pins.py`
(7,900), `profile_scoped_callers.py` (1,508), `fanout.py` (1,350),
`observe_invocations.py` (2,354), and `recall_invocations.py` (1,950) must all
be decomposed below 1,001 lines during the atomic seven-leaf cutover.
`active_generation_pins.py` includes individual 1,695- and 2,502-line custody
classes, so top-level-definition relocation alone is insufficient. Do not
implement an intermediate three-leaf hub, relax the debt-transfer ratchet, or
leave old-path facades or shims. The eventual focused equivalence gate is the
exact 75-module, 1,055-test set with sorted newline-terminated digest
`97ad0c2e2be105b4b2abd06dd271c71dc0de45ab77c289f450528a94bf14b0b6`.

The final `app/services` root fanout is 14. Individual migrated leaf packages
remain subject to the repository-wide maximum of 16 direct children. Static
import cycles require coordinated moves for `agent_runs` with `memory`, and
for `plugin_system` with `capability_system` and `models`; this refactor
records those dependencies without changing their contract-mediated behavior.

### Kernel domain

`branespace/kernel/domain` becomes a hub with the exact audited contexts:

| Context | Final ownership |
| --- | --- |
| `substrate` | `branes`, `connections`, `events`, `json_values`, `message_content`, `objects`, `secrets`, `settings`, `status` |
| `governance` | `command_idempotency`, `commands`, `http_command_authority`, `permissions`, `scoped_permissions` |
| `extensions` | `plugin_settings`, `plugins`, `runtime`, `runtime_artifacts` |
| `capabilities` | `capability_binding`, `capability_invocations`, `capability_routing`, plus the seven `capability_contracts` owners |
| `models` | the eight existing model modules |
| `memory` | `_memory_provider_database_validation`, `memory_active_generation_pins`, `memory_operation_authority`, `memory_operation_invocations`, `memory_operations`, plus three re-vectorization owners |
| `agents` | `capability_invocation_traces`, four agent-run owners, and seven Memory-aware agent-run owners |
| `computer` | structural hub over the `executions` and `resources` leaves |

This table is the sole kernel-domain topology map: exactly 44 current modules
become 72 leaf modules under eight root contexts. The final direct-module
counts are substrate nine, governance five, extensions four, capabilities
ten, models eight, memory eight, agents twelve, computer executions eight,
and computer resources eight. `domain` is an eight-child hub; `computer` is a
two-child hub; every other context is a leaf. Every initializer is structural,
and every module and context SCC is a singleton.

The exact split owners are:

- `agent_runs`: `agent_run_primitives`, `agent_run_contracts`,
  `agent_run_facts`, and `agent_run_outcomes`;
- `capability_contracts`: `contract_primitives`, `contract_declarations`,
  `contract_instances`, `contract_encoding`, `contract_schema`,
  `contract_manifests`, and `contract_validation`;
- `computer_execution_facts`: `execution_fact_primitives`,
  `execution_intent_facts`, and `execution_terminal_facts`;
- `computer_execution_supervision`: `supervision_primitives`,
  `supervision_plans`, `supervised_challenges`, `execution_operations`, and
  `execution_results`;
- `computer_resource_bindings`: `resource_primitives`,
  `execution_limits_policies`, `resource_declarations`,
  `resource_descriptors`, `resource_sealing`, and `execution_bindings`;
- `memory_aware_agent_runs`: `memory_aware_primitives`,
  `memory_aware_requirements`, `memory_aware_bindings`,
  `memory_aware_authority`, `memory_aware_facts`,
  `memory_aware_fact_validation`, and `memory_aware_outcomes`; and
- `memory_revectorizations`: `revectorization_primitives`,
  `revectorization_bindings`, and `revectorization_jobs`.

The entire old leaf must move in one cut: introducing only one context
directory would produce the forbidden hub/leaf mix, while moving the topology
without decomposing the seven oversized owners would transfer
non-byte-identical source-size debt. The cut leaves no old root module,
forwarding initializer, dynamic alias, broad re-export, or compatibility
shim. Every resulting handwritten module must remain at most 1,000 physical
lines.

Ports and kernel services may later adopt the same vocabulary, but no wave
moves every layer at once.

### HTTP and server composition

HTTP remains under `surfaces/http`; concrete composition remains under
`app/server`. Each layer is vertically grouped by bounded feature:

```text
surfaces/http/features/<context>/
  routes.py
  schemas.py
  contracts.py

app/server/
  application/
    main.py
    lifespan.py
  features/
    <context>/
      composition.py
```

Shared transport validation remains explicit and small. Vertical grouping
must not merge surface code with app composition or create plugin-owned routes.
`surfaces/http` is already a hub and may migrate one bounded feature at a time.
`app/server` is currently a 28-module leaf, so its complete leaf-to-hub
conversion is one atomic change; adding `features/` while retaining direct
modules is forbidden.

### Tests

The final test root is a hub:

```text
tests/
  support/
  unit/
  contract/
  architecture/
  integration/
  system/
  live/
```

Every tier then mirrors bounded contexts. `support` contains no discovered
`TestCase` classes. Live tests remain opt-in. Process/runtime-loading tests
remain serial until their global module, environment, and lock interactions
are proven parallel-safe.

The first support extraction stays as flat `tests/support_home.py`,
`tests/support_plugin_lifecycle.py`, and `tests/support_http.py`. Creating a
`tests/support/` directory while 340 test modules remain in the root would
violate the hub-versus-leaf rule. The helpers move into the final support
package only when the whole test root changes shape.

## Lossless Test Consolidation Gate

Before moving tests, capture:

- the sorted fully qualified test ID set and its SHA-256;
- total and per-tier counts;
- per-test and aggregate timings;
- focused golden-path selections; and
- current unique direct test-module import pairs.

File moves may change fully qualified IDs only through a reviewed old-to-new
identity map. Test deletion or semantic merging requires all of:

1. an invariant/behavior owner for every affected test;
2. proof that no unique setup, boundary, state transition, race, failure,
   negative assertion, restart case, or platform case is lost;
3. unchanged or stronger branch-and-context coverage;
4. representative fault seeds or mutations remain detected;
5. focused and complete suites pass; and
6. independent review of the invariant map and resulting diff.

Line coverage alone is insufficient.

The static redundancy audit found:

- zero byte-identical test files;
- zero exact duplicate test bodies after removing names and source locations;
- only 33 constant/local-name-normalized shape groups covering 73 tests, all
  with materially distinct inputs, endpoints, states, or expected errors; and
- 166 exact cross-file helper groups covering 468 definitions, with a maximum
  theoretical duplication of 1,702 lines, or 0.73% of test source.

No test deletion is currently proven lossless. The first safe consolidation is
fixture normalization while retaining all 4,557 test methods and identities:

1. finish replacing local `initialized_home` and lifecycle helpers with the
   existing flat support modules;
2. extract bounded Memory-revectorization and Memory-provider manifest
   fixtures;
3. move capability fixture writers and lifecycle behavior out of test modules;
4. eliminate the deepest test-as-fixture dependency chain, currently seven
   modules; and
5. require support modules never to import a `test_*` module.

The eight largest fixture-provider test modules account for 77 of the remaining
175 test-to-test edges. Every consolidation must reduce that graph
monotonically without changing the test-ID set. Reusable mixins and adapters
stay non-discoverable; concrete provider/profile tests preserve independent
identities. Actual deletion is reconsidered only after stable coverage and
mutation/fault evidence proves that a test contributes no unique failure
signal.

## ADR And Evidence-Corpus Gate

The current numbered corpus contains 35 Accepted ADRs (7,443 lines), no
Proposed or Superseded ADR, and one Rejected ADR. The Current Decision Spine
matches every Accepted identity exactly. The audit found no duplicated
25-word paragraph or 12-word sentence across Accepted ADRs, and no Accepted
identity that is fully superseded or demonstrably redundant.

ADR-040, ADR-116, and ADR-121 may receive a later clause-ownership/restatement
audit, but none is shortened during the structural waves. The safer immediate
context reduction is navigation: load only the decision-spine entries and
clauses governing a task, and do not recursively load informative `Builds on`
chains. Any deterministic read-set router must be derived from the existing
register rather than becoming a second hand-maintained authority index.

The sole evidence-backed numbered retirement candidate is the 389-line
Rejected ADR-120. Its rejected Core-canonical Memory materialization premise
has no production or manifest consumer, and Accepted ADR-121 is a distinct
opposite decision rather than a superseding identity. Retiring ADR-120 is
optional alpha-baseline work and requires explicit user approval; it must not
be silently merged into ADR-121.

Any numbered-file removal requires explicit user approval, a clean baseline,
an immutable annotated tag, permanent number reservation, an updated
per-baseline legacy map, cohort-aware baseline verification, current-reference
migration, generalized structural tests, full verification, and independent
contradiction review. ADR-120 would map to `None`, never to ADR-121. Its
non-authoritative rejected-design companion may remain as historical evidence,
following the ADR-119 precedent. Accepted ADR identities and Accepted
normative companions remain.

The much larger non-authoritative specs/plans corpus receives a separate
indexing and archival audit. Historical evidence is not deleted merely because
it is old, and that audit must not be mixed with an authority rewrite.

## Integrated-Alpha Acceptance Matrix

`PASS` requires current clean pins and current evidence. Historical evidence is
useful but does not make a row pass.

| Area | Required alpha evidence | Initial status |
| --- | --- | --- |
| Core baseline | Full tests, Ruff lint/format, diff check, SQLite integrity, clean commit | In progress |
| Plugin manager CLI | Discover, inspect, install, enable, disable, activate, settings and actions | Implemented; current regression required |
| Plugin manager HTTP | Authenticated lifecycle mutations with typed admission and idempotency where needed | Missing; HTTP is read-only for plugin lifecycle |
| Web Shell plugin manager | Typed host UI over the admitted HTTP lifecycle services | Missing |
| OpenAI/Ollama inference | Both active together; explicit model/provider binding; CLI and HTTP; no fallback; current live proof | Component behavior exists; current live proof required |
| OpenAI/Ollama embedding | Exact vector-space identity and provider option selection | Implemented; current integrated regression required |
| Bounded agent profiles | Exact agent/model authority, durable Job/Run/Move provenance, CLI/HTTP and restart inspection | Implemented for older single-Move profiles |
| Memory provider | Observe, recall, private vector database, configurable embedding target, revectorization, restart | Production-shaped external plugin; current Core pin and integrated evidence missing |
| Direct computer execution | Exact resource selection, approval, one-attempt effect, CLI/HTTP parity, quarantine and restart | macOS component exists; current pin refresh required |
| Local computer platforms | macOS, Linux and Windows provider/conformance evidence | Linux and Windows providers missing |
| ADR-123 contract package | Exact ADR-117 package/digests, ADR-118 sidecar, external conformance | Missing by explicit ADR-123 gate |
| Dynamic sequential agent | Clean-exec worker, repeatable typed callbacks, optional Memory, finite computer delegation, cancellation and stale-generation handling | Architecture accepted; production implementation absent |
| Web approval presenter | Independent host Shell presenter session/proof and exact outer/per-operation approval | Architecture accepted; production implementation absent |
| All-four CLI | Agent + selected model + optional Memory + computer in one exact run | Missing |
| All-four HTTP | Same service through authenticated/idempotent HTTP, approval and metadata-only inspection | Missing |
| Durability and leakage | Fresh-process inspection, exact provenance, no prompt/output/secret in durable metadata, uncertain-effect closure | Component evidence exists; combined evidence missing |
| Web Shell agent UX | Model/resource/Memory selection, approval, cancellation and run inspection | Missing |

The matrix is deliberately truthful: architecture acceptance is not production
eligibility, component proofs are not an integrated proof, and a stale external
pin is not current conformance.

## Migration Waves

### Wave 0 — close and freeze the baseline

1. Finish the pending approved ADR-123 documentation change set.
2. Run focused metadata/vector checks, complete tests, Ruff, and diff checks.
3. Record clean commits and external repository states before structural work.
4. Capture the test ID/timing inventory and alpha matrix snapshot.

The two complete-suite results and the exact pre-structural timing/digest
evidence above close the executable baseline. Clean commits and final external
release pins remain release gates rather than assumptions.

### Wave 1 — support prerequisites, architecture guard, and debt ratchet

1. Add the three flat support modules and the isolated guard/repository test
   modules before freezing package fanout.
2. Add the generic scanner, scalar policy, and exact temporary debt ledger
   against that settled inventory.
3. Prove discovery, line, fanout, shape, symlink, and stale-ledger boundaries.
4. No later wave may increase an exact ceiling. Each ceiling must hold or fall,
   and every temporary entry must eventually be removed.

This ordering explains the intentional `tests` root change from 340 to 345
direct modules before its exact ceiling was frozen; it is not post-ratchet
growth.

### Wave 2 — remove test-module fixture coupling

1. Extract `initialized_home`, `install_enable_activate_plugin`, and
   `StaticStatusService` into flat non-test support modules.
2. Rewrite consumers without changing a test method or test ID.
3. Reduce unique direct test-module import pairs by exactly 35, from 210 to
   175.
4. Continue with the evidence-backed local helper and fixture candidates in the
   lossless gate while preserving all 4,557 identities.
5. Run focused and complete suites.

The first extraction is verified: all 48 rewritten consumer modules passed 691
tests, no stale helper import remains, and the exact complete suite passed.

### Wave 3 — split independently movable oversized leaf modules

Proceed in the audited low-risk order:

1. extract stable filesystem reading and identity helpers from
   `app/runtime/plugin_runtime_artifacts.py`;
2. extract durable result projection from
   `local_http_memory_aware_agent_runs/commands.py`;
3. split conversation model and capability provenance queries, placing mixed
   causality inspection with the existing causality module;
4. extract the exact flat CLI rendering leaves `rendering_values`,
   `rendering_admin`, `rendering_permissions`, `rendering_capabilities`,
   `rendering_memory`, `rendering_agents`, `rendering_conversations`, and
   `rendering_invocations` while keeping `app/cli` a leaf;
5. split SQLite computer-execution records and evidence from its store;
6. split remaining moderate leaves with proven headroom;
7. split plugin-runtime command/catalog concerns;
8. split computer-execution application services; and
9. split the densely coupled `computer_supervisor.py` last.

Exact no-growth targets include `app/runtime` 12 to 16 direct children,
`conversations` 14 to 15, `memory_revectorizations` 14 to 16,
`plugin_runtime` 9 to 15, and `computer_executions` 8 to 14.

Wave 3 may split `memory_revectorizations/commands.py`,
`memory_revectorizations/provider_context.py`, and
`memory_provider_databases/queries.py`. It must not split
`memory_operations/active_generation_pins.py` in place: that 20-module leaf has
no headroom. Pin-resolution and revectorization-evidence extraction occurs
inside the atomic Memory agenda migration, before any custody-state-machine
change.

Eighteen of the 35 oversized production files are independently splittable.
The remaining 17 are explicitly blocked: four under the 19-module
`app/services/agent_runs` leaf, six under the 20-module
`app/services/memory_operations` leaf, and seven under the 44-module
`kernel/domain` leaf. Continue Wave 3 until only those named topology/public-API
blocked files remain; Wave 4 resolves them.

The first Wave 3 split is verified. Stable filesystem operations moved from
`plugin_runtime_artifacts.py`, reducing it from 1,176 to 916 lines and adding a
284-line leaf. Exact exception identities, shared `os` monkeypatch behavior,
and the facade-owned verification seam are preserved. All 301 focused,
direct-consumer, and architecture tests passed; Ruff and diff checks passed;
the runtime package moved from 12 to 13 children; and the exact debt ledger
fell from 105 to 104 entries without adding an exception.

The second split is also verified. Pure result projection moved from
`local_http_memory_aware_agent_runs/commands.py`, reducing it from 1,010 to 776
lines and adding a 266-line leaf. Orchestration, validation, persistence,
idempotency mutation, and patch seams remain in the command module. All 45
focused service, HTTP, and architecture tests passed; the package moved from
three to four direct files; warnings fell from 137 to 136; and the ledger fell
to 103 entries (93 source-line and 10 package-fanout entries).

The third split replaced the 1,299-line conversation provenance catalog with
510-line model and 517-line capability-result query leaves, and placed the
eight mixed causality inspectors in the existing 690-line causality owner.
There is no compatibility shim; six public facade identities remain direct
implementation objects. All 32 service, six CLI, seven relevant architecture,
and 17 guard tests passed. The conversations leaf moved from 14 to 15 children,
warnings fell to 135, and the ledger fell to 102 entries (92 source-line and 10
fanout entries). The already oversized architecture test stayed at its exact
13,406-line ceiling while recognizing conventional `results.py` leaves.

The coherent three-split batch then passed all 4,557 tests in 2,331.736 seconds
with the same three expected skips and unchanged test-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
Repository-wide Ruff lint and format checks, the architecture guard, and the
diff check also passed.

The first incremental CLI extraction moved the 12 independent Memory
revectorization render/sanitization functions into a 221-line leaf. `main.py`
retains exact same-name aliases and ratcheted from 6,331 to 6,153 lines;
`app/cli` moved from two to three source children. All 12 function bodies were
AST-equivalent, all aliases were runtime-identical, and the 12 focused CLI plus
17 guard tests passed. The ledger remains at 102 entries because this step
lowered, rather than removed, the exact `main.py` ceiling.

The second CLI extraction moved the five shared value-formatting functions into
a 40-line dependency leaf. `main.py` ratcheted again to 6,124 lines and
`app/cli` moved to four source children. All five bodies and aliases remained
exact, and the complete 169-test CLI module plus guard and Ruff checks passed.

The third CLI extraction moved nine permission renderers into a 248-line leaf.
`main.py` ratcheted to 5,908 lines and `app/cli` moved to five source children.
The promptability and recovery architecture scanners now inspect the new owner
non-vacuously while `test_architecture.py` remains exactly at its existing
13,406-line ceiling. All 169 CLI, four focused architecture, and 17 guard tests
passed with exact body and alias identity.

The fourth CLI extraction moved eight capability renderers into a 339-line
leaf. `main.py` ratcheted to 5,596 lines and `app/cli` moved to six source
children. All eight bodies and aliases remained exact; all 169 CLI and 17 guard
tests passed. No path-sensitive architecture scanner owned these functions, so
no architecture allowlist changed.

The fifth CLI extraction moved 15 agent, model, Memory-aware metadata, and
authority renderers into a 499-line leaf. `main.py` ratcheted to 5,155 lines and
`app/cli` moved to seven source children. All 15 bodies and aliases, plus every
remaining parser/runner/helper body in `main.py`, remained exact. The 18 focused
agent/Memory-aware, 169 complete CLI, and 17 guard tests passed.

The sixth CLI extraction moved 11 invocation/trace/turn-step payload renderers
into a 304-line leaf. `main.py` ratcheted to 4,894 lines and `app/cli` moved to
eight source children. Three source-oriented architecture proofs moved with the
implementation and remained substantive; their compaction also lowered
`test_architecture.py` and its exact ceiling from 13,406 to 13,403 lines. All 11
identities, 169 CLI, three mapped architecture, and 17 guard tests passed.

The seventh CLI extraction moved 20 conversation, message, context-window, and
provenance renderers into a 633-line leaf. `main.py` ratcheted to 4,335 lines
and `app/cli` moved to nine source children. The context-bound conversation and
two provenance architecture scanners followed the exact implementation owner
without raising the 13,403-line architecture-test ceiling. All 20 moved bodies,
their runtime identities, and all 134 remaining `main.py` bodies were unchanged;
91 focused conversation, 169 complete CLI, three mapped architecture, and 17
guard tests passed.

The eighth CLI extraction moved 18 connection, secret, plugin-settings, and
plugin-lifecycle renderers into a 349-line leaf. `main.py` ratcheted to 4,049
lines and `app/cli` reached its exact ten-source-child endpoint. Both lifecycle
architecture scanners followed the new owner line-neutrally, while the public
`main.print_json_map` compatibility identity remained a direct alias. All 18
moved bodies, all 116 remaining `main.py` bodies, and every runtime identity
were unchanged; 265 focused lifecycle/settings, 169 complete CLI, four mapped
architecture, and 17 guard tests passed. Repository-wide Ruff, the architecture
policy over 924 source files and 96 packages, and the diff check also passed.

The coherent eight-slice CLI batch then passed all 4,557 tests in 2,384.294
seconds with the same three expected skips and unchanged test-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
Repository-wide Ruff lint and format checks, the architecture policy, and the
diff check passed again before the next production split began.

The SQLite computer-execution split retained the 717-line public store and all
writes/transaction checks, moved scalar SQL records and codecs into a 240-line
leaf, and moved canonical-event/quarantine proof into a 532-line SELECT-only
collaborator. The public class, defining module, package export, all 13 public
signatures, dynamic page-size test seam, and exception behavior remained exact.
All 97 focused behavior tests and 276 relevant architecture/guard tests passed.
The store's 1,367-line debt entry was removed, the architecture scanner now
covers all three files non-vacuously, its own ceiling ratcheted from 13,403 to
13,402 lines, and the policy passed over 926 source files with 134 warnings.

Capability provider-return normalization then moved from the 1,083-line
invocation query module into a 240-line result leaf, leaving an 863-line query
owner for preparation, runtime loading, typed sinks, handler execution, and
revalidation. The moved constant, six function bodies, runtime aliases, three
public package identities, four query-owned patch seams, and all 20 remaining
query functions stayed exact. All 243 direct/surface consumer tests and 20
relevant architecture/guard tests passed; the exact query debt entry was
removed without adding an exception or architecture allowlist.

Memory provider-database binding evidence then moved from the 1,132-line query
owner into a 208-line leaf, leaving 947 lines of current-state discovery,
runtime/lifecycle/stage/migration validation, preparation, and custody. All five
moved objects remain exact query aliases, every remaining definition is
byte-identical, and the three existing source digests remain unchanged. All 215
direct and indirect consumer tests, three mapped architecture tests, and 17
policy tests passed. Package fanout moved from four to five, the query debt
entry was removed, and the architecture-test ceiling ratcheted from 13,402 to
13,400 lines.

Memory revectorization target admission then moved from the 1,125-line command
owner into a 208-line leaf, leaving 948 lines of entrypoint, source-pin,
eligibility, embedding-binding, Job, persistence, idempotency, and transaction
orchestration. All ten moved definitions, all 26 remaining definitions, public
entrypoints, exact exceptions/types, and the three caller-local patch seams
remain identical. The 48 core and 27 CLI/server/HTTP tests, three mapped
architecture tests, and 17 policy tests passed. Package fanout moved from 14 to
15, the command debt entry was removed, and no policy exception was added.

Memory revectorization immutable provider-context contracts then moved from the
1,328-line effectful owner into a 385-line leaf, leaving 996 lines of provider
facades, controller state, transactions, embedding, cutover, promotion, and
reconciliation. All 22 moved definitions, four remaining effectful classes,
type identities, helper/constant aliases, consumer imports, and the live
embedding patch seam remain exact; the contracts leaf has no private-database
context or composition. The focused 75 tests, complete 226-test
revectorization family, three mapped architecture/private-database tests, and
17 policy tests passed. Fanout reached its exact 16-child ceiling, so no
further module may be added before the atomic Memory agenda migration; the
provider-context debt entry was removed.

The coherent five-split production batch then passed all 4,557 tests in
2,252.092 seconds with the same three expected skips and unchanged test-ID
digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
Repository-wide Ruff lint and format checks, the architecture policy over 930
source files and 96 Python packages, and the diff check all passed. The
architecture ledger is now 97 entries: 87 source-line debts and 10 package
fanout debts.

Plugin-runtime registration then moved into an 884-line declarative leaf,
reducing the mixed runtime command owner from 4,251 to 3,457 lines. The new
owner contains only `RuntimeRegistrationContext`, its two validation constants,
and generic provider descriptor/handler/contract-claim normalization; runtime
loading, entrypoint execution, retained callbacks, publication, snapshots,
contract validation, exceptions, import locking, and every loader patch global
remain in `commands.py`. Eight moved and 51 retained definitions, ten
compatibility identities, two constants, and three loader globals remained
exact. All 235 focused runtime tests, 18 architecture/policy tests, the
architecture guard, repository-wide Ruff, compilation, TOML, import-DAG, and
diff checks passed. Package fanout moved from nine to ten; the existing command
debt ceiling ratcheted to 3,457 without adding an exception.

Model-embedding static binding evidence then moved into an 809-line leaf,
reducing the currentness/orchestration owner from 1,404 to 700 lines and
removing its debt entry. Both public resolver bodies and hashes, both
profile-currentness classes, option-resolver invocation, artifact verification,
route comparison, and the live capture patch seam remain in `bindings.py`; the
new leaf owns only immutable evidence contracts, static discovery, integrity
checks, and materialization. All 15 retained and 23 moved definitions remained
byte-identical, and all 24 compatibility aliases remained same-object
identities. The 186-test consumer matrix and 45 mapped architecture/policy
tests passed, as did the guard over 932 sources and 96 packages,
repository-wide Ruff, the diff check, and the unchanged 4,557-test identity
digest. The ledger is now 94 entries: 84 source-line debts and ten package
fanout debts.

Plugin-runtime inspection then moved into the existing 727-line query owner,
ratcheting the command owner from 3,457 to 3,240 lines without adding a module.
The two inspection limits, loading-result value object, and seven callback-free
projection helpers now have one true read-side owner; `queries -> commands` was
eliminated in favor of the acyclic `commands -> queries` direction. All seven
moved bodies and nine historical command aliases remained exact, while package
exports and `mount.py` now import the true owner. All 595 scoped tests passed,
the 4,557-test identity digest remained unchanged, and fanout stayed exactly
ten. The guard, repository-wide Ruff, and diff check passed.

The coherent registration, model-binding evidence, runtime-inspection, and
four-fixture batch then passed all 4,557 tests in 2,238.569 seconds with the
same three expected skips and unchanged test-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
Repository-wide Ruff lint and format checks, the architecture policy over 932
source files and 96 Python packages, and the diff check all passed. This is the
settled post-refactor boundary before the next production migration.

The SQLite provider-database adapter then split into a 744-line public
controller/transaction owner, a 601-line unified provider access/authorizer
owner, and a 350-line binding/filesystem-custody owner. SQL authorization,
quotas, and read/write/maintenance facades remain together; binding path,
file-identity, open-database, and migration-ledger revalidation remain together;
public sealing, faults, `time.monotonic`, terminal outcome classification, and
transaction lifecycle remain in the original module. Fifty-one original
definitions were preserved: 50 byte-exact and one with only the audited private
Protocol annotation substitution. Exact historical class/error identities,
public signatures, four pinned source hashes, patch seams, and the acyclic
access-to-bindings/controller-to-both graph passed. All 135 direct consumers,
the fresh-process restart proof, and 276 architecture/policy tests passed.
The guard passed over 934 sources with warnings reduced from 135 to 134;
repository-wide Ruff, the diff check, and the unchanged 4,557-test digest
passed. Package fanout moved from three to five, the obsolete debt entry was
removed, and the ledger is now 91 entries: 81 source-line debts and ten package
fanout debts.

The next CLI slice moved only the 123 administrative parser-declaration
statements for plugins, plugin settings, secrets, and connections into a
410-line stdlib-only leaf. All 21 command handlers, service/rendering globals,
sanitization, and patch seams remain in `main.py`, which ratcheted from 4,049
to 3,703 lines. The registration call kept its exact position between `serve`
and `permission-grants`; the recursive parser tree remains 110 nodes with
ordered help hash
`8b157d71626db9aa103448345dfb98f3bda5da2ae158d017603fab7eeaa5f689`,
and every leaf callback remains the exact `main.run_*` object, including under
a live patch-before-build proof. All 169 CLI, 17 plugin-settings, 148 mapped
architecture, and 17 guard/policy tests passed. Package fanout moved from ten
to eleven, `test_architecture.py` remained exactly 13,400 lines, and the guard
passed over 935 sources and 96 packages with no new warning or debt.

The coherent SQLite provider-database and administrative CLI parser batch then
passed all 4,557 tests in 2,251.700 seconds with the same three expected skips
and unchanged test-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
Repository-wide Ruff lint and format checks, the architecture policy over 935
source files and 96 Python packages, and the diff check all passed. This is the
next settled full-regression boundary.

Memory-aware context data contracts then moved into the existing DTO owner
without adding a file or increasing the 19-child `agent_runs` fanout. The
context owner fell from 1,053 to 779 lines and the DTO owner grew from 92 to
375 lines. All 15 moved definitions, 17 retained context definitions, six
constants, the complete export list, and nine historical same-object aliases
remain exact. Imports from the coordinator and direct context test now name the
true DTO owner; their existing ceilings also ratcheted from 1,217 to 1,212 and
from 1,415 to 1,413 through AST-exact compaction. The 38 primary context tests,
complete 200-test Memory-aware family, 34 CLI/HTTP surface tests, and 17
architecture-policy tests passed. The guard passed over 935 sources and 96
packages with warnings reduced from 134 to 133; repository-wide Ruff, format,
and diff checks passed; and the exact 4,557-test identity digest remained
unchanged. The obsolete context debt entry was removed, leaving 90 entries:
80 source-line debts and ten package-fanout debts.

The next CLI slice moved the complete agent-run parser subtree into a 136-line
stdlib-only leaf, reducing `main.py` from 3,703 to 3,609 lines. Registration
remains between Memory and model-provider-option commands, while all handlers,
service/rendering globals, and live patch seams remain in `main.py`. All 34
moved parser statements are AST-identical; the recursive parser tree remains
110 nodes with the same ordered-help hash, all seven leaf callbacks remain the
exact live `main.run_*` objects, and patch-before-build behavior is unchanged.
All 340 focused CLI, agent-run, architecture, and policy tests passed. The
guard passed over 936 sources and 96 packages with the same 133 warnings;
scoped Ruff and format checks and the diff check passed. Package fanout moved
from eleven to twelve and the existing main-file ceiling ratcheted to 3,609
without adding an exception.

The complete Memory revectorization parser subtree then moved into a 92-line
stdlib-only leaf, reducing `main.py` from 3,609 to 3,545 lines. All 22 moved
statements remain AST-identical, the global parser tree remains 110 nodes with
byte-identical ordered help, and all three callbacks retain live
patch-before-build identity. The exact 334-test CLI, revectorization,
architecture, and policy matrix passed. The guard passed over the live 938
sources and 96 packages with 132 warnings; repository-wide Ruff and format
checks, the diff check, and the unchanged 4,557-test identity digest passed.
CLI fanout moved from twelve to thirteen and the existing main-file ceiling
ratcheted to 3,545 without adding an exception.

Plugin-runtime requirement normalization then moved into a 329-line leaf,
reducing the mixed command owner from 3,240 to 2,957 lines. The new owner
contains exactly the three typed requirement normalizers and their three
malformed-detail projectors; loading, entrypoint execution, callbacks,
publication, inspection, and contract admission remain in `commands.py`. All
six moved definitions retained exact source hashes, signatures, and
same-object command aliases. The dependency graph remains acyclic through
`requirement_normalization -> registration/dtos/kernel`, with no reverse edge
or package-root export. All 289 plugin-runtime tests and the complete
276-test architecture matrix passed. The guard passed over 937 sources and 96
packages with the same 133 warnings; repository-wide Ruff and format checks,
the diff check, and the unchanged 4,557-test identity digest passed. Package
fanout moved from ten to eleven and the existing command ceiling ratcheted to
2,957 without adding an exception.

The three callback-free staged-facet normalizers then moved into a 293-line
leaf, reducing the plugin-runtime command owner from 2,957 to 2,694 lines.
Computer-resource, active-generation-pin, and lifecycle contributions retain
exact source hashes, signatures, and same-object command aliases. They only
validate staged immutable references; resolver/handler execution, contract
admission, publication, registry sealing, and failure containment remain in
`commands.py`. The dependency graph remains acyclic through the existing
computer-facet, DTO, lifecycle, registration, and kernel owners. All 289
plugin-runtime tests and the complete 276-test architecture matrix passed. The
guard passed over 939 sources and 96 packages with 132 warnings;
repository-wide Ruff and format checks, the diff check, and the unchanged
4,557-test identity digest passed. Package fanout moved from eleven to twelve
and the existing command ceiling ratcheted to 2,694 without adding an
exception.

The coherent two-CLI-parser, two-plugin-runtime-normalization, and two-test-debt
batch then passed all 4,557 tests in 2,227.750 seconds with the same three
expected skips and unchanged test-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
This is the settled full-regression boundary before computer-execution service
decomposition.

Computer-execution persistence then split into a 972-line effect-owning facade,
a 425-line process-local DTO owner, and a 313-line read-only validation and
proof owner. Every public persistence function, connection and transaction
scope, challenge mutation, idempotency write, T1/T2 effect ordering, exception
normalization, and existing patch target remains in `persistence.py`. The proof
leaf cannot open a connection or perform a write; it only validates closed
inputs, reads already-open evidence, and projects duplicate or readback
results. Eighteen moved DTO/helper definitions and eight proof helpers remain
AST-identical, all ten public signatures and 19 same-object facade aliases
remain exact, and all process-local non-pickle guards remain enforced. The
exact 138-test persistence, command, presenter, surface, architecture, and
policy matrix passed. The guard passed over 941 sources and 96 packages with
132 warnings; repository-wide Ruff and format checks, the diff check, and the
unchanged 4,557-test identity digest passed. Package fanout moved from eight to
ten, `test_architecture.py` remained exactly at its 13,400-line ceiling, and
the obsolete persistence entry was removed, leaving 86 ledger entries: 76
source-line debts and ten package-fanout debts.

Process-gate primitives then moved into a 556-line private leaf, reducing the
synchronized manager owner from 1,464 to 989 lines. Errors, enums, process-local
leases/handoffs/results, and pure identity/timeout validators moved as exact
class objects or AST-equivalent helpers. `ComputerExecutionProcessGates`
remains the sole owner of locks, conditions, wait scheduling, slot mutation,
physical-resource serialization, quarantine, orphan recovery, shutdown, and
finalizer validation. Module-level `os` and `threading` patch behavior and all
nine public facade class identities remain exact; the primitive leaf imports
no plugin, persistence, runtime, data-layer, or manager implementation. All 117
focused process-gate, command, parity, CLI, and HTTP tests and the complete
276-test architecture matrix passed. The guard passed over 942 sources and 96
packages with 132 warnings; repository-wide Ruff and format checks, the diff
check, and the unchanged 4,557-test identity digest passed. Package fanout
moved from ten to eleven, `test_architecture.py` remained exactly 13,400
lines, and the obsolete process-gate entry was removed, leaving 85 ledger
entries: 75 source-line debts and ten package-fanout debts.

The coherent computer-execution persistence and process-gate decomposition
then passed all 4,557 tests in 2,256.993 seconds with the same three expected
skips. The sorted live test-ID sequence is byte-for-byte equal to the saved
pre-structural inventory with zero additions or removals and reproducible
digest `591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
The guard, repository-wide Ruff and format checks, diff check, and exact
75-source plus ten-fanout ledger audit also passed after the full run. This is
the settled full-regression boundary after computer-execution service
decomposition.

Plugin-runtime contribution publication and contract admission then moved into
a 768-line cohesive private owner, reducing the mixed runtime command module
from 2,694 to 2,004 lines. The leaf retains atomic publication, both registry
sealing paths, provider admission, sidecar validation, Memory-pin validation,
and risk validation. Runtime entrypoint execution and effectful callbacks
remain in `commands.py`; all eleven command aliases are the exact leaf objects
with identical signatures. The dependency graph remains one-way through the
existing computer-facet, DTO, lifecycle, and registration owners, and the leaf
cannot reach the command module. All 194 focused consumers, all 289
plugin-runtime tests, and the complete 276-test architecture matrix passed.
The guard passed over 943 sources and 96 packages with 132 warnings;
repository-wide Ruff and format checks and the diff check passed. Package
fanout moved from twelve to thirteen, the command ceiling ratcheted to 2,004,
`test_architecture.py` remained exactly 13,400 lines, and the ledger remained
85 entries. The current 4,557-test identity sequence remains byte-for-byte
equal to the saved pre-structural inventory with reproducible digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The complete capability-route parser subtree then moved into a 42-line
stdlib-only leaf, reducing `main.py` from 3,545 to 3,527 lines. All eight moved
statements remain AST-identical, the global parser tree remains 110 nodes with
byte-identical ordered help, and the callback retains live patch-before-build
identity. The exact 345-test CLI, capability-route, architecture, and policy
matrix passed in 63.656 seconds. The guard passed over 944 sources and 96
packages with 132 warnings; repository-wide Ruff and format checks and the
diff check passed. CLI fanout moved from thirteen to fourteen, the existing
main-file ceiling ratcheted to 3,527 without adding an exception, and the
4,557-test identity sequence remains exactly equal to the saved baseline.

Compatibility re-exports may exist only inside a leaf package during one
coordinated migration. They must not preserve an obsolete flat catalog or
create a mixed hub. Exact-object re-exports preserve identity but do not
preserve a moved function's module-global monkeypatch lookup. Patch targets
must move to the exact owner module or dependencies must become explicit. When
a leaf becomes a hub, no obsolete root compatibility module remains merely to
preserve the former private catalog.

### Wave 4A — application-service agendas

`app/services` is already a hub. Create an agenda only in the same atomic change
that moves all of its selected leaves; pre-creating empty agendas would only
increase root fanout.

Use the monotone root/global-fanout endpoints:

```text
42/42
→ substrate_inspection 37/37
→ plugin_management 33/33
→ capabilities 26/26
→ models 24/24
→ agent_runs repartition 24/24
→ local_access 16/16
→ memory repartition 14/14
```

The original Memory-first ordering was a convenience, not an invariant.
Read-only graph and reference preflights proved that `local_access` may move
first without a reverse dependency or selected-set cycle. A later Memory
cutover then rewrites exactly two imports in the already-moved
`http_memory_aware_agent_runs/commands.py`. This order allows the cleared
topology work to continue while the six oversized Memory modules remain behind
their same-cutover decomposition gate.

The final root retains seven already coherent bounded composition primitives:
`computer_executions`, `connections`, `conversations`, `permissions`,
`plugin_runtime`, `runtime_connection_context`, and `secrets`. Wrapping those
leaves would reduce no required policy debt while rewriting 414 imports and
538 exact path references across more than 200 Python files.

The new hubs are:

- `substrate_inspection`: `branes`, `events`, `objects`, `relations`,
  `runtime`, and `settings`;
- `plugin_management`: activated contracts, contract inspection, lifecycle,
  settings, and settings schemas;
- `capabilities`: catalog, admissions, bindings, invocation envelopes,
  preflights, traces, invocations, and routes;
- `models`: embedding, inference, and provider options;
- `agent_runs`: `core` and `memory_aware`;
- `memory`: operation contracts, authority, coordination, databases,
  invocations, provider databases, and revectorizations; and
- `local_access`: command idempotency, HTTP authority and feature commands,
  setup, and shell-authority handoff.

Each parent initializer remains structural, every old private path disappears
in the atomic move, and no compatibility facade remains. The best first move
is the six query-only `substrate_inspection` leaves: it affects 18 imports
across 12 production files, has no direct test importer, and ratchets the root
ceiling from 42 to 37. The current static app-service graph already contains
three strongly connected components, so the topology gate is exact
graph-isomorphism with no new or widened SCC, not an inaccurate zero-cycle
claim. Every active import, patch string, architecture literal, and external
acceptance/probe reference moves with its owner; historical records retain
their historical paths.

The first agenda move is complete. All six query-only packages and their 18
files moved atomically under the structural-only `substrate_inspection` hub;
the six DTO/query pairs remain byte-identical and no old path, facade, or
re-export remains. Eighteen imports and four architecture literals moved with
their owners. The normalized pre/post import graph is exactly equal at 47
unique semantic edges with zero additions or removals and deterministic
sorted-tab-separated digest
`a50ec7f0e8320790cab2ad0728f2b9cd1f02b763dc392b36299ce055d9f13d34`.
The layout assertion now distinguishes structural hubs from service leaves
generically rather than naming the new package; it remains line-neutral and
`test_architecture.py` remains exactly 13,400 lines. All 34 HTTP consumers, 34
focused import/policy tests, and the complete 276-test architecture matrix
passed. The guard passed over 946 sources and 97 packages with 131 warnings;
repository-wide Ruff and format checks and the diff check passed. The
app-service root ceiling ratcheted from 42 to 37 while the 84-entry ledger and
exact 4,557-test baseline sequence remained unchanged.

The combined computer-execution result extraction and first application-service
agenda move then passed all 4,557 tests in 2,371.768 seconds with the same
three expected skips. This is the settled full-regression boundary before the
next test-fixture consolidation or application-service agenda move.

The second agenda move is complete. Seventeen files moved atomically from the
five former root packages into the semantic `plugin_management` leaves
`activated_contracts`, `contract_inspection`, `lifecycle`, `settings`, and
`settings_schemas`; the parent is a docstring-only structural hub,
`plugin_runtime` remains a separate root service, and no old path, facade, or
shim remains. Exactly 89 active imports, 21 dotted literals, and ten segmented
path literals moved with their owners. All 12 byte-preserved leaves retain
their exact hashes, the five import-only leaves retain normalized definitions,
and the complete 17-leaf manifest digest is
`1006426e053dc83abaed35a03c7d52632bb613a1890297ab69c2b1e52c2d95b5`.
The normalized production graph remains exactly 551 logical modules and 2,450
edges; the affected member-aware set is 160 edges, with the one formerly
implicit `from branespace.app.services import plugins` edge now explicit, and
nontrivial SCCs remain exactly 17, 7, and 2 nodes. All new module imports and
facade-to-owner identities pass while all 17 old identities fail. The stricter
901-test consumer and architecture matrix passed in 484.170 seconds with two
expected skips. The guard passed over 947 sources and 98 packages with 131
warnings; repository-wide Ruff and format checks, stale-reference and import
checks, and the diff check passed. Services-root fanout ratcheted from 37 to
33. Ruff-clean direct lifecycle-module aliases plus AST-identical assertion
compaction lowered the Ollama and OpenAI provider-test ceilings to 1,573 and
1,577 lines. The ledger remains 83 entries: 73 source-line debts and ten
package-fanout debts. The sorted live and saved 4,557-test sequences remain
byte-for-byte equal with canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The capability-contract fixture consolidation and second application-service
agenda move then passed all 4,557 tests in 2,362.638 seconds with the same
three expected skips. This is the settled full-regression boundary before the
separate capabilities-agenda migration or test-tier implementation.

The third agenda move is complete. All 26 capability-service files moved
atomically into the eight semantic `capabilities` leaves `catalog`,
`admissions`, `bindings`, `invocation_envelopes`, `invocation_preflights`,
`invocation_traces`, `invocations`, and `routes`; the parent is a
docstring-only structural hub and no old package, broad parent export, facade,
or shim remains. Exactly 122 imports across 56 files, 38 patch targets across
ten tests, and 54 architecture/path literals across five tests moved to their
exact child owners. Fourteen source files remain byte-identical; normalized
source for the complete 26-file set retains digest
`4b45ac714c04f9703c9d1fd9a7d76bd05c4ddff1c5bac3c539a34cfb3e2b14f9`;
all 45 leaf facade exports retain exact owner-object identity. The normalized
application-service graph remains exactly 243 modules and 669 edges, the
selected set remains 26 nodes with 78 incident and 35 internal edges, and
nontrivial SCCs remain exactly 17, 7, and 2 nodes. The exact 973-test consumer,
proof, and architecture matrix passed in 415.138 seconds. The guard passed
over 948 sources and 99 packages with 131 warnings; repository-wide Ruff and
format checks over 907 files, fresh imports, stale-path and patch-owner gates,
and the diff check passed. Services-root fanout ratcheted from 33 to 26;
line-neutral literal rewrites lowered `test_architecture.py` from 13,400 to
13,392 lines and `test_model_inference_invocation.py` from 2,603 to 2,602.
The ledger remains 83 entries: 73 source-line debts and ten package-fanout
debts. The sorted live and saved 4,557-test sequences remain byte-for-byte
equal with canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The capabilities agenda then passed the canonical full regression: all 4,557
tests completed in 2,376.044 seconds with the same three expected skips. This
is the settled full-regression boundary before the models-agenda migration or
test-tier implementation.

The fourth agenda move is complete. All 23 model-service files moved atomically
into the three semantic `models` leaves `embedding`, `inference`, and
`provider_options`; the parent is a one-line, docstring-only structural hub,
and no old package, broad parent export, facade, or shim remains. All active
imports, patch targets, and architecture/path literals moved to the exact new
owners. All 62 public exports preserve exact object identity, and the
production source, semantic, AST, definition, and per-leaf manifests match
their frozen projections. The physical production graph is exactly 554 nodes
and 2,452 edges; its path-normalized form remains exactly 551 nodes and 2,452
edges, with nontrivial SCCs unchanged at 17, 7, and 2 nodes. The exact
1,179-test consumer, semantic, and architecture gate passed in 496.497 seconds
with two expected skips. The guard passed over 949 sources and 100 packages
with 131 warnings; repository-wide Ruff and format checks over 908 files,
fresh imports, stale-reference and patch-owner gates, and the diff check
passed. Services-root fanout and its exception ceiling ratcheted from 26 to
24, while the ledger remains 83 entries: 73 source-line debts and ten
package-fanout debts. Formatter-neutral path spelling removed four lines from
the two bound-model architecture tests without changing behavior or any
production invariant; the complete affected reference corpus is 98,138 lines
with digest
`4a11f347f0b1e681b3b6671c38b7a3a5708af0efdc60975a039a28766e95a6a9`.
The sorted live and saved 4,557-test sequences remain byte-for-byte equal with
canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The models agenda then passed the canonical full regression: all 4,557 tests
completed in 2,343.319 seconds with the same three expected skips. This is the
settled full-regression boundary before the agent-runs agenda migration or
test-tier implementation.

The fifth agenda move is complete. All 19 agent-run implementation modules
moved atomically into the two semantic leaves `agent_runs/core` and
`agent_runs/memory_aware`; the parent is a docstring-only structural hub, the
leaf facades expose their exact 17 and 16 bounded exports, and no old module,
parent export, forwarding alias, facade, or shim remains. The two shared
Memory-aware result DTO definitions intentionally remain in `core/dtos.py`
during this topology-only move and are exact-object exports from the
Memory-aware leaf. All active imports, module aliases, eight patch targets,
embedded imports, architecture/path literals, and twelve function-local
imports moved to or remained with their exact owners. Ruff-canonical import
grouping changed only the representation of
`memory_aware/coordinator.py`, without changing bindings, semantics, or its
1,212-line size; the complete 19-file implementation manifest is
`ba9107c7b2c421118fe6ab8e5ba3a09906099723257726a013552c263941accf`.
The physical production graph is exactly 556 nodes and 2,454 edges; its
path-normalized form is exactly 554 nodes and 2,451 edges. One obsolete
`memory_aware.context` dependency on the former parent facade was deliberately
deleted, so the nontrivial SCCs contract from 17, 7, and 2 nodes to 10, 7, and
2 nodes; the agent-run portion now contains only the genuine three-module
cycle among Memory-aware bindings, coordination, and execution. The exact
836-test consumer, semantic, and architecture gate passed in 744.541 seconds
after a 35-test policy repair gate proved the CLI remained at its existing
3,527-line ceiling. The guard passed over 951 sources and 102 packages with
130 warnings; repository-wide Ruff and format checks over 910 files,
old-path rejection, stale-reference and patch-owner gates, and the diff check
passed. Services-root fanout remains 24, while `agent_runs` ratcheted from 19
direct modules to two child packages and its fanout debt was retired. The
ledger now contains 82 entries: 73 source-line debts and nine package-fanout
debts. `test_architecture.py` ratcheted from 13,392 to 13,373 lines and
`test_local_http_memory_aware_agent_runs.py` from 1,208 to 1,206. The sorted
live and saved 4,557-test sequences remain byte-for-byte equal with canonical
digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The agent-runs agenda then passed the canonical full regression: all 4,557
tests completed in 2,335.184 seconds with the same three expected skips. This
is the settled full-regression boundary before test-tier implementation or a
separately proved Memory decomposition.

The Memory agenda preflight is a hard stop against a topology-only move. Six
files would otherwise transfer non-byte-identical
source-size debt: `plans.py` (2,698 lines),
`active_generation_pins.py` (7,900), `profile_scoped_callers.py` (1,508),
`fanout.py` (1,350), `observe_invocations.py` (2,354), and
`recall_invocations.py` (1,950). The active-generation-pin owner also contains
individual 1,695- and 2,502-line custody classes, so a superficial
top-level-definition split is insufficient. The eventual seven-leaf Memory
agenda remains architecture-green, but it may proceed only after all six
decompositions are designed and proved for one atomic cutover. The frozen
1,055-test focused matrix has digest
`97ad0c2e2be105b4b2abd06dd271c71dc0de45ab77c289f450528a94bf14b0b6`;
no ADR is needed for the behavior-preserving topology, while any custody,
authority, provider-selection, or state-machine change remains a hard stop.

The exact decomposition review later cleared five of those six source owners:
`plans.py` has an acyclic four-owner split, `profile_scoped_callers.py` has an
acyclic three-owner split, and fanout/Observe/Recall have a 12-owner
file-only invocation leaf whose largest projected owner is 938 lines.
`active_generation_pins.py` remains blocked. Its 1,695-line lane-custody class
and 2,502-line coordination-capsule class cannot be split by ordinary
top-level relocation. A conditional ten-owner design would require installing
method descriptors from donor modules into the two real slotted classes.
That unsupported runtime class-assembly idiom changes source inspection and
patch globals, is not atomic under partial import, conflicts with ordinary
reload behavior, and has no repository precedent. Do not implement it as
cleanup. The Memory move now requires a separate, explicit custody-state
design decision that preserves the exact concurrency, revocation, database,
and fatal-exception invariants before the atomic agenda cutover may proceed.
The conditional package arithmetic is otherwise valid:
`operation_coordination` would have 15 direct modules and every Memory leaf
would remain within the 16-child policy.

The independent `local_access` preflight cleared the next agenda move. It
contains 29 Python files and 3,469 lines across the nine exact leaves
`command_idempotency`, `http_command_authority`, `http_agent_runs`,
`http_capability_invocations`, `http_connections`,
`http_memory_aware_agent_runs`, `http_secrets`, `http_setup`, and
`shell_authority_handoff`. Every individual file is below 1,000 lines; 17 may
move byte-identically and the other 12 need import-path-only rewrites with a
maximum size of 776 lines. The cutover requires 86 active textual rewrites
across 37 Python files, preserves all 43 facade-to-owner identities, retains
2,454 production import edges and the exact `10/7/2` SCC sizes, and needs no
new exception, facade, or shim. Its expanded frozen gate contains 748 tests
with digest
`ba6781b03927c0654b4b2a2e4b201a9bb9bfecac3efb51910696d525eb426791`.

The sixth agenda move is complete. The nine former root packages moved
atomically beneath the docstring-only `local_access` hub using the exact leaf
names above; no old source path, active dotted reference, compatibility
facade, shim, or broad hub export remains. All 43 leaf-facade objects retain
exact owner identity, all 12 relative imports remain leaf-local, and the
intentional HTTP-authority `commands`-to-`service` split remains substantive
and tested. Seventeen leaf files are byte-identical after inverse path mapping;
the other 12 have only planned import-path rewrites. Ruff changed import order
only in `http_connections/commands.py` and `http_secrets/commands.py`; both
retain identical imported bindings and byte-identical non-import source. The
fresh framed 29-file target manifest is
`2f6925fda802d6881f3636192e5bd771db361e9ba8d51a43c5963d5171bc9cec`,
with byte-exact forward and inverse reconstruction.

The production graph is exactly 557 modules and 2,454 member-aware edges with
digest
`9d8a16e80cb9d957e9225c2f2d11dd4235dac0429a9c0749b0ef8a0fd246dee1`;
nontrivial SCC sizes remain `10/7/2`. Services-root fanout fell from 24 to
exactly 16, which resolves rather than merely ratchets its exception. The
ledger therefore fell from 82 to 81 entries: 73 source-size and eight fanout
debts. The four affected oversized tests remained exactly 13,373, 1,036,
1,206, and 1,932 lines. The frozen 49-module gate passed all 748 tests in
127.963 seconds, and the explicit fast lane passed all 1,177 tests in 19.225
seconds. The guard passed over 953 sources and 103 packages with 129 warnings;
repository-wide Ruff and formatting over 912 files, compilation, exact
4,557-ID tier validation, and the diff check passed.

The `local_access` agenda then passed the canonical full regression: all 4,557
tests completed in 2,388.073 seconds with the same three expected skips. This
is the settled topology boundary before the independently audited
Memory-aware coordinator, outer-binding-evidence, and kernel agent-run-fact
decompositions.

The three independently audited decompositions then removed their exact
source-size debts without changing a public facade or adding a compatibility
shim. Memory-aware callback-result classification moved from
`coordinator.py` into `callback_results.py`, leaving substantive owners of 986
and 261 lines. Immutable outer-role evidence and its acquisition logic moved
from `bindings.py` into `outer_evidence_values.py` and `outer_evidence.py`,
leaving owners of 821, 212, and 655 lines while authority, custody, and
prebinding remain in `bindings.py`. The exact frozen coordinator gate passed
36 tests; the bindings gate passed 138 tests in 539.328 seconds with digest
`3ee4702d56a0b11a12c09475b2a9268ee4e27ba56963beaf656c108da685e525`.
The two architecture confinement allowlists now name only the exact evidence
owners and removed the obsolete `bindings.py` allowances; this kept
`test_architecture.py` at its existing 13,373-line ratchet.

The kernel agent-run fact classifier then split into
`fact_contracts.py` (408 lines), `parent_facts.py` (409),
`memory_facts.py` (413), `child_facts.py` (623),
`terminal_shapes.py` (718), and a substantive 303-line `facts.py`.
The package facade remained byte-identical with digest
`a0001d42a97775eb2b64145ad133379be8aa74364e10c991ee1abe02afd41f30`.
The exact 65-definition and 11-assignment AST bijection, all 20 public
identities, the 15-edge acyclic leaf graph, the 99-binding external import
union, and the same nine read-only port calls passed. Its exact 93-test gate
passed in 41.866 seconds with digest
`56427256edc14553e54c6cb483bb4d4d0b372ce6b5c6c1d69c01bb0e61a7229d`.
The explicit fast lane subsequently passed all 1,177 tests in 19.398 seconds,
and the frozen 43-module agent/architecture matrix passed all 804 tests in
685.559 seconds with digest
`6301377652992510296601902f67d4d4b193523ac0258a3e5306526c964fb420`.
The guard is green over 961 sources and 103 packages with 128 existing
warnings. The debt ledger fell from 81 to 78 entries: 70 source-size and eight
package-fanout debts.

The coherent coordinator, outer-evidence, and agent-run-fact batch then passed
the canonical full regression: all 4,557 tests completed in 2,385.519 seconds
with the same three expected skips.

### Wave 4B — public plugin facade

1. Add and verify the exact 35-object versioned plugin-author facade.
2. Migrate and version the affected OpenAI, Ollama, macOS computer, and
   non-deployed agent adapter imports.
3. Refresh only current production acceptance pins, reactivate from declared
   artifacts, restart, and pass cross-repository acceptance.
4. Add a production-source guard preventing external plugin artifacts from
   importing private `branespace.kernel.*` paths.

This cutover gates the domain topology move; it does not gate application
service agendas.

### Wave 4C — atomic kernel-domain topology and blocked splits

After the exact Wave 4B facade cutover, perform one atomic change using the
sole eight-context, 44-to-72-module map under **Target Taxonomy / Kernel
domain**.
The same change decomposes the seven oversized owners named there so every
resulting handwritten module is at most 1,000 physical lines. There is no
topology-only intermediate and no later debt-transfer step.

The final `kernel/domain` root has exactly eight child context packages.
`computer` is itself a pure two-child hub; the remaining contexts and both
computer children are leaves, with a maximum fanout of twelve. The resulting
72-module graph and eight-context graph are acyclic. Update every changed Core
production, test, facade-internal, architecture-literal, and pinned external
acceptance consumer in that coordinated change. Versioned `plugin_api` leaves
remain exact aliases of the relocated canonical objects; no former flat module
survives through a root compatibility module, forwarding initializer, dynamic
alias, broad re-export, or shim. Preserve canonical bytes where ownership does
not require a split, and preserve digest vectors, exact types, authority
transitions, and fact shapes across every decomposition.

The final pre-edit freeze contains 1,657 old-module import records across 614
consumer files, digest
`3f8bdd3af28b27b39d0209fce46cbedcc71d3593796cfff9fcfae77dff5fd459`,
and 41 old-path mentions across six source consumers. The complete
symbol-owner and normalized-body manifests contain 1,784 records with digests
`dff5c8fec7814677cc7b99b9321b9ec2117d7dd97b5fc895277d4de060835aec`
and
`b2fd23d9fba65b98f5931ab586320768e1833a1311eadb8c3b088f208e09f810`.
The deterministic focused gate contains 296 modules and 4,294 IDs, with
module-list digest
`65da466f60979d3a78c1a44af4c5b9e3296a093d5b43c72d2c07763a0990ae22`
and test-ID digest
`b0120d788943a2015fef0a9a9e02988809f7b8b8c0de6e8068e290aa39c909dc`.
Remove the domain fanout exception and all seven domain source-size
exceptions without replacement. No Accepted ADR amendment is required.

This is the minimum architecture-green unit: a partial context move would
create the forbidden mixed root, while pre-splitting a flat domain file would
exceed the exact 44-child ceiling. Complete the ten application service files
that remain independently blocked by their pre-migration leaf ceilings.

Wave 4C is complete. `kernel/domain` now contains 83 Python files—eleven
structural initializers and 72 canonical modules—under the exact eight
contexts `agents`, `capabilities`, `computer`, `extensions`, `governance`,
`memory`, `models`, and `substrate`. `computer` is a pure two-child hub, the
maximum leaf fanout is twelve, the largest handwritten module is 960 lines,
and the 247-edge module graph has 72 singleton strongly connected components.
The ownership audit maps all 1,784 symbols to one true owner, proves raw-AST
equality for all 771 split nodes, and resolves all 6,070 domain references
directly to their canonical owners. All 35 versioned `plugin_api` identities
remain direct same-object bindings. The final 59-constant, 64-mention old-path
inventory contains only eight reviewed negative fixtures, with no live old
path, compatibility module, shim, wrapper, or broad re-export. The stable
audit-envelope digest is
`17daf516857f3eda4b35cdbaac534d98ec2578d140e0d3b55e5eb92dc9d05e1e`.

The domain fanout exception and all seven domain source-size exceptions were
removed without replacement. The architecture ledger fell from 66 to 58
entries; its only retained-entry change is the measured
`memory_operations/observe_invocations.py` ceiling ratchet from 2,354 to 2,352
lines. Architecture policy passes over 1,035 source files and 134 Python
packages with 117 existing warnings. The 301-test architecture and project
policy gate passed in 16.291 seconds, tier validation retained all 4,557 IDs
and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`,
and the 1,177-test fast lane passed in 22.193 seconds. Repository-wide Ruff,
formatting, compilation, and diff checks passed.

The frozen focused gate was reproduced exactly at 296 modules, module-list
digest
`65da466f60979d3a78c1a44af4c5b9e3296a093d5b43c72d2c07763a0990ae22`,
and 4,294 test IDs, test-ID digest
`b0120d788943a2015fef0a9a9e02988809f7b8b8c0de6e8068e290aa39c909dc`;
all 4,294 tests passed in 2,022.011 seconds with two expected skips. The
canonical full regression then passed all 4,557 tests in 2,289.556 seconds
with the same three expected skips.

### Wave 5 — HTTP/server vertical grouping

Move `surfaces/http` one feature at a time. Convert the complete 28-module
`app/server` leaf atomically into its application/composition hub. Preserve
CLI/HTTP service parity and the ADR-005 dependency direction.

The `app/server` cut is complete. Its root is now a structural hub containing
only `application` and `features`. `application` is a two-module leaf
(`main.py`, 412 lines; `lifespan.py`, 218 lines). `features` is a structural
hub over twelve bounded contexts: substrate inspection, plugin management,
capabilities, models, agent runs, memory, local access, computer executions,
connections, permissions, plugin runtime, and secrets. Eleven contexts have
one substantive `composition.py`; plugin management has two true owners,
`composition.py` and the import-inert `settings_schemas.py`. All fifteen
initializers are structural. The resulting 30-node graph has fifteen
implementation modules, fifteen initializers, fifteen internal edges, thirty
singleton SCCs, no mixed or empty package, and a maximum direct fanout of
twelve. All 28 former direct module paths are absent, with no compatibility
shim, re-export, dynamic alias, or plugin import. The current server inventory
digest is
`30c037df10340c2668fa24c0330525cc453bafaac0fd37c7dbca9c124f162a9e`;
the node and internal-edge digests are respectively
`4c57374f14e22e6bd08ac3f1319c6538e6cc34487810ee1fbf19e6319302b970`
and
`699f37a836dbf89bb6888b96a3121a91db2c51650b6a0d5b923d49e96804dbce`.

Because the authoritative pre-cut server files contained approved dirty-tree
work not represented by `HEAD`, their exact bytes were independently
recovered from the recorded Codex patch telemetry before acceptance. The
persisted frozen donor set contains 29 files and 3,735 lines with exact
inventory digest
`fa4ba3d327686bdec98f49dfe78c374ef800e77291b89f0b399fa8604017c769`.
Reverse partitioning proved all 117 non-import top-level AST nodes and all 96
public identities one-to-one, with zero missing or extra definitions. All 385
import bindings were accounted for: 351 retain their original module and 34
are intentional server-topology retargets. The independent verification,
reverse-partition, and owner-map evidence digests are respectively
`8b0c0bc42bb833a718c2d2d95719ca84dd751e661973e81663513d68ae379fe5`,
`92ca579846f41e1fbba4612a122114fabac1fcdea65ed601d80aed64538bb16c`,
and
`3a92b36f204037603d03963cedce6cba30e75c3f6b9d6de69d8dba9d743d6a3d`.
Six donor files remain byte-identical to `HEAD`; the other 23 differ only in
imports. This resolves the donor-snapshot incident without treating `HEAD` as
the dirty-tree baseline or accepting an approximation.

The CLI now imports the true `application.main` owner, and all 45 monkeypatch
sites target the actual use sites. Their 21-test patch-sensitive selection
passed, as did the 42-module, 784-ID frozen server selection in 166.306
seconds with digest
`8bdc27ebe1cdb925a75bfa23cd81c319fd2fbbeb3df1f7a8a833958b414ed156`.
The 301-test architecture/project-policy gate passed in 18.278 seconds; tier
validation retained all 4,557 IDs and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`;
the 1,177-test fast lane passed in 22.928 seconds; the architecture guard
passed over 992 sources and 124 packages with 126 existing warnings; and
repository-wide Ruff, formatting, compilation, import, stale-path, and diff
checks passed. The sole 28-child server exception was removed without
replacement. The canonical full regression then passed all 4,557 tests in
2,510.663 seconds with the same three expected skips.

### Wave 6 — test tiers and oversized test modules

1. Establish explicit fast unit/contract/architecture lanes and slower
   integration/system/live lanes without moving tests.
2. Move nondiscovered support into a temporary, autonomous `test_support`
   owner; eliminate test-to-test fixture imports and normalize
   location-sensitive paths while discovered tests remain flat.
3. Move the complete discovered test root byte-identically into its seven
   bounded hubs under one reviewed bijective identity map, then move support
   to the final `tests/support` owner and delete the temporary package before
   Wave 6 closes.
4. Split files above 1,000 lines by contract/context with explicit per-ID maps.
5. Keep external proof and subprocess paths stable until their consumers are
   migrated deliberately.

A read-only timing-backed tier audit identified a conservative lossless
three-lane scheme without moving or renaming tests. Its semantic rescan fixed
an AST blind spot for `from tests import ...`, demoted two mounted-runtime
Memory suites, the concrete object-store adapter suite, and one mixed
repository-topology suite, and independently promoted the pure Memory
observation-envelope suite. A strict flat-root manifest therefore classifies
1,177 unit, contract, and architecture tests as `fast`, with 19.046 seconds of
historical recorded per-test time; 3,379 integration and system tests as
`extended`, with 2,259.606 seconds; and the single explicitly opt-in Ollama
smoke test as `live`. The three selections are pairwise disjoint and cover all
4,557 IDs. These historical timings describe likely feedback cost and are not
runtime gates. Default unittest discovery remains the required full alpha gate
because separate lane processes cannot prove suite-order or shared-state
isolation. The first implementation must use a strict checked-in manifest plus
a standalone unittest selector/validator, extend the existing repository-policy
test without adding a discovered method or growing test-root fanout, and retain
one exact live-test override. Category placement is semantic, not a runtime
target; ambiguous or mixed modules remain `integration` until split.

The strict tier slice is implemented in `test-tiers.toml` and the 633-line,
stdlib-only `tools/test_tiers.py`. The manifest classifies exactly 328 modules:
32 unit, 32 contract, 10 architecture, 221 integration, and 33 system. It
declares and validates every category and operational-lane count/digest before
execution, keeps the exact live method separate, and leaves ordinary unittest
discovery unchanged. The frozen module-map digest is
`8939355cfafb89812983dcec407b50af8e2485135ebbcb2d1e1746732b0dccb1`.
The `fast` lane passed all 1,177 tests in 19.247 seconds with digest
`850653abdf434e5967f367148842b9702cdd0e5144cdb33e4f6903d34319763d`;
the complete validator reproduced all 4,557 IDs and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
The existing repository-policy test gained the manifest and partition proofs
inside its one existing test method, so neither discovery count nor test-root
fanout increased. The guard passed over 952 sources and 102 packages with 130
warnings, and repository-wide Ruff, formatting, compilation, and diff checks
passed.

The tier slice then passed the canonical full regression: all 4,557 tests
completed in 2,753.557 seconds with the same three expected skips. This is the
settled full-regression boundary before the `local_access` agenda migration.

A separate test-root topology preflight proved that a direct move is not
currently safe. Sixty-three modules derive paths from their present depth,
five use sibling companion paths, six contain exact module-identity literals,
and the semantic fixture graph still contains 184 test-to-test pairs. Thirty
affected oversized files total 68,222 lines; combining their splits with the
move would touch at least 183 modules and provide no useful diagnostic
checkpoint. The required staged route is therefore: establish a real,
non-shim temporary support owner; reduce test-to-test imports to zero; remove
all depth-sensitive and old-identity assumptions in place; byte-move all 328
discovered modules with a bijective 4,557-ID map; finalize `tests/support` and
remove the temporary owner; then split the remaining oversized contexts. The
final root contains only `support`, `unit`, `contract`, `architecture`,
`integration`, `system`, and `live`, with structural initializers and no mixed
leaf.

Two zero-fanout fixture extractions are complete before the root-to-hub test
migration. The HTTP plugin lifecycle-record fixture moved into the existing
support owner, reducing `test_http_plugins.py` from 1,016 to 995 lines while
all 12 tests remained in their original class and module. The shared Memory
embedding runtime-source fixture moved into the existing embedding-provider
fixture owner, reducing `test_memory_recall_embedding_invocation.py` from
1,052 to 963 lines and removing the observe suite's test-to-test import; the
still-oversized observe suite ratcheted from 1,699 to 1,694 lines. The 12 HTTP,
9 recall, and 22 observe tests passed, as did all 17 architecture-policy tests,
Ruff, the guard, and the diff check. The discovery set remains exactly 4,557
tests with digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`;
that batch lowered the debt ledger to 95 entries.

Two further existing-support extractions removed no test classes or methods.
The reusable fake HTTP response moved into `support_http.py`, reducing the
OpenAI embedding-provider suite from 1,007 to 994 lines while preserving its
17 IDs and exact fixture source. The read-only durable-home snapshot moved into
`support_home.py`, reducing the agent-run terminalization suite from 1,018 to
999 lines while preserving its 13 IDs and exact helper source. All 30 focused
tests and 17 policy tests passed, as did the guard, repository-wide Ruff, and
the diff check. Root fanout remains exactly 345, the complete discovery set and
digest remain unchanged, and the ledger is now 92 entries: 82 source-line
debts and ten package-fanout debts.

A third existing-owner extraction moved the Memory revectorization handler,
job-state, and runtime-child fixtures into the already imported start-command
suite. The runner fell from 1,035 to 993 lines while the fixture owner remained
below the hard limit at 938 lines. Its redundant authorization wrapper was
removed in favor of the existing authorization-row helper; no alias, wrapper,
test class, or test method moved. All 32 IDs from the two modules remained
exact and their focused suite passed. The complete 276-test architecture
matrix, guard over 935 sources and 96 packages, repository-wide Ruff and
format checks, and the diff check passed. The complete discovery set remains
4,557 tests with the same digest, and the obsolete runner entry was removed,
leaving 89 ledger entries: 79 source-line debts and ten package-fanout debts.

The coherent Memory-aware context and revectorization-fixture batch then passed
all 4,557 tests in 2,214.510 seconds with the same three expected skips and
unchanged test-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
This is the settled full-regression boundary before the next CLI extraction.

Two agent-run fixture APIs then moved directly into
`support_plugin_lifecycle.py`, which remains a 418-line non-discoverable
support owner. The invocation suite fell from 1,067 to 866 lines, the strict
model-child suite from 1,085 to 981, and capability admission from 831 to 798.
All consumers now import the true support owner: no compatibility test facade
or stale old-owner import remains. Fifteen moved helper bodies and eight
generated fixture variants remain exact; all TestCases and test methods remain
in their original modules. The expanded 186-test matrix, 55-test ratchet
rerun, 18-test private-import rerun, and 17 policy tests passed. Unique
test-to-test pairs fell from 174 to 162 and corresponding import statements
from 178 to 166, while test-root fanout stayed 345. The guard passed over 937
sources and 96 packages with warnings reduced from 133 to 132; repository-wide
Ruff and format checks, the diff check, and the exact 4,557-test identity
digest passed. Both obsolete donor entries were removed, leaving 87 ledger
entries: 77 source-line debts and ten package-fanout debts.

The shared Memory plugin-settings fixture then became the broader 593-line
`memory_plugin_fixture.py` owner and absorbed the reusable active-generation
materialization setup. The discoverable materialization suite fell from 1,110
to 625 lines while retaining all nine TestCase methods and exact IDs; semantic
invocation ratcheted from 1,072 to 1,069 and the revectorization consumer from
938 to 936. Thirteen consumers now import the true fixture owner directly,
with no compatibility facade or stale old-owner import. Eight concrete
test-to-test dependency pairs disappeared, none were added, and the
comprehensive graph fell from 197 to 189 pairs. The 145 affected tests and
complete 276-test architecture matrix passed. The guard passed over 944
sources and 96 packages with warnings reduced from 132 to 131;
repository-wide Ruff and format checks and the diff check passed. The
materialization exception was removed, leaving 84 ledger entries: 74
source-line debts and ten package-fanout debts. The live 4,557-test sequence
remains byte-for-byte equal to the saved baseline with reproducible digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The coherent plugin-runtime publication, capability-route parser, and Memory
fixture-ownership batch then passed all 4,557 tests in 2,234.458 seconds with
the same three expected skips. This is the settled full-regression boundary
before the next computer-execution command decomposition.

Pure computer-execution result construction then moved into a 212-line leaf,
reducing the command service from 1,534 to 1,355 lines. Only fixed reason
codes, the preparation-state map, provider-response snapshot validation, and
duplicate, preparation, non-written-T1, and direct-result projectors moved.
Every persistence call, process gate, custody and quarantine transition,
catalog operation, provider effect, policy check, timestamp, and public
service identity remains in `commands.py`; the private command seam is an
exact same-object leaf alias. All 185 focused command, persistence,
supervision, presenter, CLI, HTTP, server, and parity tests and the complete
276-test architecture matrix passed. The guard passed over 945 sources and 96
packages with 131 warnings; repository-wide Ruff and format checks and the
diff check passed. Package fanout moved from eleven to twelve, the command
ceiling ratcheted to 1,355, the ledger remained 84 entries, and the exact
4,557-test baseline sequence remains unchanged.

A follow-up split audit deliberately deferred further mechanical decomposition
of the 1,355-line command service. Reducing it below 1,000 in one extraction
would require moving the 398-line supervised execution spine that owns packet
verification, duplicate classification, HTTP and physical gates, quarantine,
resource preparation, T1/provider/T2 ordering, custody release, and output
disclosure. That would either move the ADR-122 effect-ordering authority out of
the command service or create a large cross-module effect-dependency bag. The
largest broadly pure remaining validation slice is only about 89 physical
lines and cannot retire the debt. Retain the ratcheted ceiling until an
explicit execution/custody ownership redesign is reviewed; do not force a
threshold-only split.

The capability-contract fixture boundary then broadened without changing test
ownership. The former Memory-specific 383-line fixture became the general
674-line `capability_contract_fixture.py` owner and absorbed exactly 24 pure
package, schema, budget, reference, and manifest builders. All moved function
bodies remain AST-identical; every TestCase and test method remains in its
original discoverable module; all seven consumers import the true support
owner directly; and no compatibility facade or old module reference remains.
The limits suite fell from 1,082 to 885 lines, retiring its hard-limit debt,
while the contracts, manifest, catalog, and declaration-matrix suites fell to
395, 458, 438, and 225 lines respectively. Test-root fanout remained 345,
test-to-test dependency pairs fell from 189 to 184, test-to-support pairs rose
from 127 to 132, and the total test-origin dependency graph remained 316
pairs. All 120 affected tests and 306 architecture/project-metadata tests
passed. The guard passed over 946 sources and 97 packages with 131 warnings;
repository-wide Ruff and format checks, the stale-reference scan, and the diff
check passed. The ledger now contains 83 entries: 73 source-line debts and ten
package-fanout debts. The sorted live and saved 4,557-test sequences remain
byte-for-byte equal with zero additions or removals and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The first autonomous external-support batch then established the temporary
top-level `test_support` leaf required before the discovered test-root move.
The reusable HTTP response/status fixture moved byte-identically from
`tests/support_http.py` to `test_support/support_http.py` with source digest
`1322a8e085f95977713f0cf2b3a95f9e3af4c0b6088b1b9c0d3df1bbd51da1e5`;
all fifteen consumers now import that true owner, production imports from both
`tests` and `test_support` are explicitly rejected, and the tests-root fanout
ratcheted from 345 to 344. Its 212-test focused gate, the exact 4,557-ID
loader inventory, the 1,177-test fast lane, the architecture guard, and
repository-wide Ruff, format, and diff checks passed.

The shared conversation fixture followed as a four-node exact extraction:
`PROJECT_ROOT`, `CONVERSATION_PLUGIN_SOURCE_ROOT`,
`write_stale_core_conversations_manifest`, and `message_text_blocks` now
belong to the 58-line `test_support/conversation_fixture.py`, whose source
digest is
`80af783a822899757d7ceb03de6c31dc80e8498b699276449c9b0e48fbcbcac2`.
All nine provider tests and every consumer test body remain in place. The
eight-module 58-ID inventory retained digest
`453b7a1badb14af301d424c03d714aa976441fc15b6b0748e7168979cc75afcc`;
the focused gate plus the production-import guard passed all 59 tests.
Test-to-test dependency pairs fell from 184 to 177, statements from 189 to
182, importers from 104 to 102, and providers from 61 to 60, with zero cycles.
The exact 4,557-ID inventory, 1,177-test fast lane, 128-warning architecture
ratchet, and repository-wide static gates remained green.

The coherent autonomous-support batch then passed the canonical full
regression: all 4,557 tests completed in 2,410.927 seconds with the same three
expected skips and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
This is the settled full-regression boundary before splitting the oversized
agent-run Core command owner.

The 2,158-line agent-run Core command owner then split into five true owners:
641-line orchestration `commands.py`, 403-line admission and authority
`invocation.py`, 226-line immutable `terminal_values.py`, 226-line read-side
`terminal_facts.py`, and 775-line transactional `terminalization.py`. All
61 original assignments, functions, and classes appear exactly once with
unchanged definition bodies; the frozen ownership digest is
`3dd9c14000d451de2ac6cb9568b016711f6ea17ac49e3074a4c2e87f96a91a37`.
The owner graph is acyclic, both success and failure persistence protocols
remain together, the package facade remains byte-identical with digest
`2205c65ffb4f83dfdf7b3c507da3b22572e49a52e0c47d4929d2edb14aac69a7`,
and all production consumers and ten white-box patches now name their true
lookup owners. No compatibility facade, wrapper, duplicate definition, broad
alias surface, new architecture exception, or warning-sized owner remains.
The former 2,158-line exception was removed; Core now has twelve counted
direct modules. Import-only compaction kept the touched terminalization suite
at 999 lines rather than creating new debt.

The frozen 14-module focused inventory remained exactly 392 IDs with digest
`a4db8b63762e72428767a6a3fa3911b83720d9d1d26b8b23b6d428561d5ed787`
and passed all 392 tests in 608.104 seconds. The compacted 13-test
terminalization suite reran in 9.217 seconds; all sixteen guard tests and the
repository-policy gate passed. The architecture guard passed over 967 sources
and 104 packages with warnings reduced from 128 to 127. Repository-wide Ruff,
format, and diff checks passed, the exact 4,557-ID inventory remained
unchanged, and the 1,177-test fast lane passed in 20.539 seconds.

The agent-run Core ownership batch then passed the canonical full regression:
all 4,557 tests completed in 2,449.718 seconds with the same three expected
skips and unchanged canonical digest. This is the settled full-regression
boundary before the next autonomous test-support extraction.

Two more autonomous fixture owners then removed eight test-to-test edges
without moving or deleting a test. The 202-line
`memory_provider_database_fixture.py` owns the exact nine-node provider,
contract-drift, runtime-source, and JSON-writing closure with source digest
`74f66f237ef5130247337d94e412e2e3a35566d7064c020cb0f32d3ff36ccf1a`;
its discoverable provider fell from 989 to 806 lines while preserving all
fourteen methods. The five-module inventory remained exactly 36 IDs with
digest
`9c3297d8537fe57451fefc7774a6fbcddefd84722da2d9f3f6d32decaec5d71c`,
and all 37 focused and production-import-guard tests passed.

The 51-line `local_http_capability_fixture.py` then became the exact owner of
four database/event inspection helpers with source digest
`0883bb86b32e2d222409969685e08e4c4f61ceb4c21a76e9826921b40020cad9`.
Its discoverable provider fell from 418 to 376 lines while retaining all ten
methods and the affected 50-ID digest
`bd66ca359e90bd3ed7bd220f3e033280aa33247c21b2b9ac91fbc31e3c159dd6`.
All 51 focused and production-import-guard tests passed. Across both
extractions, test-to-test pairs fell from 177 to 169, statements from 182 to
174, providers from 60 to 58, and importers from 102 to 99, with zero cycles
and no inbound edge to either former provider. The exact 4,557-ID inventory,
276-test architecture matrix, 1,177-test fast lane, architecture guard,
repository-wide Ruff and format checks, and diff check passed.

The two-fixture autonomous-support batch then passed the canonical full
regression: all 4,557 tests completed in 2,366.821 seconds with the same three
expected skips and unchanged canonical digest. This is the settled
full-regression boundary before the next fixture-ownership cut.

The 243-line `agent_run_binding_fixture.py` then became the autonomous owner
of the exact 24-definition agent/model provider, authority-digest, runtime
snapshot, and prepared-binding fixture closure, with source digest
`121029e1594f589bc5666dfb793a6c611d25a2af64a4f91fe406dbe57ae0e1bf`.
The discoverable binding provider fell from 745 to 549 lines while retaining
all three TestCases and ten IDs. Ruff's one-line first-party import regrouping
was reproduced in memory against the frozen 550-line simulation and proved
import-only; all TestCase source and AST identities remain exact. The
four-module inventory retained all 47 IDs and digest
`69a21c85310642aafb07d18ca19884d8b4b66d26c55eb85709b500a18c18ab10`.
All 47 focused, 276 architecture, and 1,177 fast tests passed; the architecture
guard, tier validator, Ruff, format, and diff checks passed. Test-to-test pairs
fell from 169 to 166, statements from 174 to 171, importers from 99 to 97, and
providers from 58 to 57, with zero cycles and no inbound edge to the former
provider.

The agent-run binding fixture cut then passed the canonical full regression:
all 4,557 tests completed in 2,395.794 seconds with the same three expected
skips and unchanged canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
This is the settled full-regression boundary before the next isolated
production or test-support ownership cut.

The 2,720-line clean-exec computer supervisor then split into four acyclic
runtime owners: the 928-line Manager and public facade, 777-line Proxy/lease
owner, 501-line exact-process custody owner, and 632-line wire-protocol owner.
All 59 original classes/functions and thirty assignments appear exactly once.
Their normalized ownership digests are respectively
`b52d6707a9b055f94b8a0c7e3e5ef8fc647eec38aa04d46022c1c35b1d612a9d`,
`a4cc8827ee3361df63a498dffd6f9eb6a15c4870646e27cf2891eebe9a21ec79`,
`a6a8acacbf5d3f317d29fb6d41ad760b792fb58a034c1d0121004b2395ee998f`,
and
`3c50a5662d9076507a566d6c6afef780b0bd551ada71f18c94caa1c6a824c54f`.
The sole `register_at_fork` block retains digest
`1c850105472937629d181d135fc51d7a883bc9a058fa90e71eb8cdc7b5faf164`;
all six lock and nine registry lookups remain live-qualified through the
Process owner, and the module graph is exactly Manager to Proxy, Process, and
Protocol plus Proxy to Process and Protocol, with both leaves independent.

The existing `computer_mounts.py` public boundary remained byte-identical
with digest
`3e6d77ebf0964910248d9e69210abcfb72c4158ec939f5bab503a01c1a05a6a8`.
Lease, Proxy, and both public errors are exact facade aliases rather than
wrappers or duplicate classes, and the worker now imports its six private
wire helpers directly from the Protocol owner. Architecture admission was
narrowed to the exact Manager, Process, Proxy, Worker, and verified snapshot
paths; Protocol remains runtime-inert. The 2,720-line production exception was
removed without replacement. Import-only Ruff normalization reduced the two
already-oversized supervisor suites to 1,675 and 1,465 lines, and their
existing debt ceilings ratcheted down to those exact counts.

The frozen ten-module supervisor inventory remained exactly 436 IDs with
digest
`c2326cefe71ca82d7bef6e0f7a387c5e8ef7892de5073eb143bf7881267a1c2a`
and passed in 22.489 seconds. The exact 4,557-ID inventory remained unchanged;
the 1,177-test fast lane passed in 19.934 seconds; the architecture guard
passed over 973 sources and 104 packages with the warning count unchanged at
127; and repository-wide Ruff, format, and diff checks passed. The supervisor
ownership cut then passed the canonical full regression: all 4,557 tests
completed in 2,414.950 seconds with the same three expected skips and
unchanged canonical digest. This is the settled full-regression boundary
before the next topology-compatible ownership cut.

A post-supervisor oversized-file audit found 68 remaining handwritten Python
files above 1,000 lines: seventeen production and 51 test/support files.
Three production Memory owners remain part of the already-recorded atomic
Memory hard stop. The lowest-coupling remaining production candidate,
`kernel/domain/computer_execution_facts.py`, was deliberately not split:
turning only that module into a package would make the 44-module domain leaf
a forbidden mixed package, and `package_shape` is intentionally unwaivable.
This independently confirms the Wave 4C order: establish the public
plugin-author facade, then atomically move all 44 domain modules while
decomposing all seven oversized domain owners below the 1,001-line violation
threshold in that same cut. The later complete ownership and cycle proof
refined the earlier twelve-context draft into the governing eight-context,
72-module topology recorded above. The final root fanout is eight; the largest
leaf fanout is twelve; and both module and context graphs remain acyclic. No
guard exception, old root module, forwarding initializer, dynamic alias,
broad re-export, or compatibility shim will be introduced to evade that
topology gate.

The Core-local portion of Wave 4B then established the exact four versioned
plugin-author leaves admitted by the 2026-07-28 amendment to ADR-004. Their
ordered exports comprise 35 exact aliases of the canonical private owners:
ten model-inference objects, nine model-embedding objects, fifteen trusted-host
computer objects, and one computer-execution provider-context object. All six
intermediate packages are structurally empty. The OpenAI and Ollama runtime
artifacts now import only through the exact inference and embedding leaves and
were versioned to `0.1.5` and `0.1.6`, respectively. The architecture guard
now scans every manifest-declared runtime artifact and rejects private kernel,
broad or non-leaf plugin-api, and all other unapproved Core imports; its
synthetic policy proof distinguishes declared runtime artifacts from
undeclared files and closes dynamic import bypasses.

The frozen facade/provider slice retained the exact 4,557-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
Its 106 focused provider tests, 31 focused architecture and project-metadata
tests, 1,177-test fast lane, tier validator, architecture guard, repository-wide
Ruff and format checks, and diff check passed. The canonical full regression
then passed all 4,557 tests in 2,434.389 seconds with the same three expected
skips. The external macOS computer provider and non-deployed agent adapter
remain intentionally gated on writable-repository authority, clean commits,
pin refresh, reactivation, and restart evidence; the atomic kernel-domain move
must not begin while that gate remains unresolved.

The next topology-compatible production candidate is the 1,355-line direct
computer-execution command owner. Its reviewed ownership cut keeps the public
service class, constructor, signatures, module, qualname, command preparation,
and approval surface in `commands.py`, while a private
`execution_lifecycle.py` base owns the existing execution, T1/T2, quarantine,
cleanup, and custody lifecycle. Repository-wide inspection found no subclass,
serialization, source-reflection, MRO, private-descriptor, or private-custody
consumer. The resulting change to the public class's private MRO and to moved
private methods' defining metadata is therefore accepted as an internal
ownership consequence, not a supported compatibility break. The 30-method and
36-edge bijections, public object identity, exact focused inventories, import
DAG, authority ordering, and custody semantics remain hard gates for the
implementation.

That reviewed cut then produced the exact preflighted 440-line public command
owner with digest
`c179b1fa1fc996be74b0ef1e887cefe0bb94a76faa952c78c1242fa4a97a7f6a`
and 953-line private lifecycle owner with digest
`71b7b12e156a98e52623b6e5779fdc6d88ddd39ac3f4e9db64f7f93666944392`.
All twenty preserved top-level nodes, thirty method bodies, and 36 self-call
edges remained exact. The public class and all use-site identities remained
owned by `commands.py`; execution-path test patches now target the real
lifecycle globals, while preparation-path patches remain command-owned. The
resolved 1,355-line exception was removed without replacement.

The exact 185-test computer-execution behavior matrix passed in 23.042
seconds, the 276-test architecture matrix passed in 16.853 seconds, the
1,177-test fast lane passed in 21.545 seconds, and the architecture guard
passed over 984 sources and 110 packages with 128 existing warnings. Tier
validation retained the exact 4,557-ID digest; Ruff, format, and diff checks
passed. The canonical full regression then passed all 4,557 tests in
2,439.770 seconds with the same three expected skips. This is the settled
full-regression boundary before the plugin-runtime loading/materialization
ownership cut.

The 2,004-line plugin-runtime command owner then split into four substantive
owners: 677-line command and retained-scope primitives, 527-line artifact and
entrypoint loading, 728-line contribution materialization, and 457-line
requirement normalization. Their digests are respectively
`d74326a390140011623a3cacc2571f9f9228906f0828ff7c0a20c7156155f343`,
`2f1e134916b871b0b60bc60c3f8d47e2dc78e6a199efbb47f489af623d0240a4`,
`cd9acfb69682489bdb9f3b410b62cd7aee8298c92776a5f5648dd4b57ef4a9c6`,
and
`1077526400bbb5f1f1d7474d41644e86ba929c0bbedbee85eae3be55a8439777`.
All 24 non-loader definitions remained exact, and the original loader body
partitioned exactly into its nine-statement staging prefix and 46-statement
materialization tail. The package graph remained acyclic at fifteen direct
modules, and the ordered 55-name facade digest and all direct owner identities
remained unchanged. A separate static audit found no stale import, attribute,
dynamic lookup, or monkeypatch owner. The resolved 2,004-line exception was
removed without replacement.

The exact 289-test plugin-runtime matrix passed in 32.883 seconds, the
276-test architecture matrix passed in 14.108 seconds, and the 1,177-test fast
lane passed in 18.362 seconds. The architecture guard passed over 986 sources
and 110 packages while reducing known warnings from 128 to 127. Tier
validation retained the exact 4,557-ID digest; Ruff, format, and diff checks
passed. The canonical full regression then passed all 4,557 tests in
2,296.365 seconds with the same three expected skips.

The remaining 1,787-line computer-mount owner requires method-level
decomposition because its catalog class alone occupies 1,044 lines. The
reviewed one-sibling cut is accepted only in its closed-base form: a private
state owner holds all thirteen slots, construction, the catalog lock, host and
resource materialization, identity validation, and 21 low-level transitions;
the final substantive catalog owner retains handoff, public, freeze, and
orchestration behavior in fourteen methods. The dependency direction is
strictly concrete-to-state with 42 downward calls, zero upward calls, and no
subclass hooks. Protected inherited-state access under the one original lock
is an internal implementation boundary inside one bounded service, not
inter-plugin coupling. Any reverse call, duplicate type, compatibility-only
wrapper, seventeenth package module, or exact-type/slot/signature delta remains
a hard stop.

That cut then produced an 831-line substantive public catalog owner with
digest
`3da84f1afe69396464e6167c4171b0981575eeed3ddadebaa7a54c441188cea1`
and a 901-line private state owner with digest
`6f976040e3a031a27d079ba620fcf05a0d581c635a03aa88955c792484a6ce0a`.
The state base owns the original thirteen slots, exact constructor, shared
lock, host/resource materialization, identity validation, and all 21
low-level state transitions. The final public catalog declares no additional
slots and retains fourteen handoff, public, freeze, and orchestration methods.
All 25 non-catalog nodes and all 35 catalog methods remained exact; the
dependency graph retains 42 concrete-to-state calls, zero state-to-concrete
calls, and no subclass hook. All ten consumed public names resolve to their
exact original objects.

The package reached its hard ceiling of sixteen direct modules without
creating a child package or mixed package shape. Architecture proofs now
inspect both substantive owners and patch sites target the globals that
actually own the patched behavior. The resolved 1,787-line production
exception was removed without replacement. The exact 147-test behavior
matrix, 276-test architecture matrix, and 1,177-test fast lane passed; tier
validation retained the exact 4,557-ID digest; and the architecture guard,
repository-wide Ruff, format, and diff checks passed. The warning count rose
from 127 to 128 only because the former single hard violation became two
warning-level files of 831 and 901 lines. The canonical full regression then
passed all 4,557 tests in 2,263.967 seconds with the same three expected skips.
This is the settled full-regression boundary before the atomic CLI
decomposition.

The 3,527-line CLI owner then split atomically into seven substantive command
owners while preserving `branespace.app.cli.main:main` as the physical public
entrypoint with its exact signature. Their line counts and digests are:
`main.py` 712,
`825e13b42f01af5aa043d5a1f68dc85aeb855a6bd725e31b80ff814f16c74898`;
`administration.py` 911,
`0018820e62ebc42230328a9491286604491b69e34554078c2cae5a5b72018c17`;
`agents.py` 671,
`cba00d557690fabfd32e38e9547ebbe9354e3b6f87a95cd980ad73afb3602f35`;
`capabilities.py` 746,
`a04b4ccdb87edc698edfb1e7cbc7f05e5bf5c2dadb39a5adc7235ef23057ae0c`;
`conversation_parsers.py` 534,
`862ba40d486740723ffc4aa49a6efaaaee6c2be11eb2ee1fe991d6566fc143d2`;
`conversations.py` 454,
`42e8ac129611ca861dc446ca4f9d593c174ad19e218487284e300221bf319f20`;
and `memory.py` 178,
`ff7f4d2aae48ec71b0733d61d969f779adc684f6a95966cc4db9101e7da5b745`.
The four earlier parser-only files were replaced by their substantive
vertical owners; no old parser shim, runner wrapper, dynamic alias, or reverse
import into `main.py` remains.

The CLI package is now an exact sixteen-module leaf with no child package,
26 internal dependency edges, and sixteen singleton SCCs. All 115 extracted
original functions remain one-to-one with normalized AST digest
`229d5f3ff676f4d57142058f31a64a30e6095090a810318293ca19c4b3fe2447`.
The rebuilt parser retains all 110 nodes, the exact action/default contract
digest
`8508202fbca2b1cd36533ad1b187fe46623a33c15d5a9f9794bf6599c2bbf4ed`,
path digest
`5812738af84cf76e6fa8dc69ac87e2fbb1e4209223ee7bfbe61dc498fbfc39ca`,
79,386-byte help digest
`16000f91519ba916f71e5be8e11688e654301fa2c827ba2f8bfe87fb636b727d`,
and 79-name callback/signature digest
`6959c4ed1587aab6c84372ef7789e0d553161cad208d5893a7c8dc02fa76807a`.
Patch sites and source-reflective architecture proofs target the new true
owners; the doctor and server patch seams correctly remain in `main.py`. The
resolved 3,527-line exception was removed without replacement.

The exact 226-test CLI/surface matrix passed in 54.925 seconds, the historical
276-test architecture matrix passed in 14.837 seconds, and the 1,177-test fast
lane passed in 19.901 seconds. The worker's expanded 576-ID focused union,
including the complete 350-test architecture lane, also passed with digest
`b6b92be5c204c2525d8a3ba341990bb922036304123866e018e596ea281f6f22`.
Tier validation retained all 4,557 IDs and canonical digest; the architecture
guard passed over 989 sources and 110 packages with 128 existing warnings;
and repository-wide Ruff, format, and diff checks passed. The canonical full
regression then passed all 4,557 tests in 2,264.607 seconds with the same
three expected skips.

A post-CLI production-debt audit confirms that the only six oversized
non-kernel owners are the already-frozen `memory_operations` files. None can
move safely in isolation: that twenty-module leaf and the two adjacent Memory
leaves must become one structural `memory` hub with the exact seven leaves
already recorded above. The only auditable conditional arithmetic remains
fifteen direct modules in `operation_coordination`—ten active-pin owners,
four plan owners, and `retention_dependencies`. The active-pin lane-custody
and coordination-capsule classes still lack an ordinary reproducible
decomposition below 1,001 lines. Runtime donor-descriptor installation remains
rejected as cleanup because it changes globals, source inspection, reload, and
partial-import behavior. The next Memory step is therefore an explicit
custody-state design proof before any atomic code move.

The next autonomous-support batch then moved the exact 38-line
`support_home.py` and 418-line `support_plugin_lifecycle.py` owners from the
discovered-test root into `test_support`, with source digests
`9c42112c1a6f718f358a2408ee49d45be450ee67f5b5805eb1e8d4255295589c`
and
`18690b4a7daa1e0533c1754a28a67f0c8b226c75a526dc214444c243c803fe0e`.
The complete reusable Memory plan setup API became the 567-line autonomous
`memory_operation_plan_fixture.py`, digest
`7d761cb52ef9b405907d490485519594f543038ee4701ae4e975f2783c593e85`;
`test_memory_operation_plans.py` fell from 1,239 to 728 lines with final digest
`525a67e13cfbc8e914a22a16e774e0041d75b6d65407ba2e430644fbb423025e`.
All 109 affected imports target the true support owners, while the 1,157-line
profile-fanout consumer retained its test bodies and identities unchanged.

A second six-definition setup cut moved the symmetric fanout fixture,
builder, selection pair, and plan pair into the 86-line
`memory_operation_fanout_fixture.py`, digest
`716a11d803d890b54803ac9f3f0c290b8293335bf41859535cafc7fedae2828e`.
The fanout suite retained both TestCase classes and all eighteen IDs in its
original module while falling from 1,037 to 969 lines, final digest
`e9131c758e0cc763697127e5e5161993f3c6de33828d515e3e980a09d993901a`.
The tests root ratcheted from 344 to 342 direct modules; `test_support` is a
nine-module autonomous leaf; test-to-test dependency pairs/statements fell to
145/147; support-to-test edges and graph cycles remain zero. Both resolved
source-size entries were removed without replacement, leaving exactly 70
temporary exceptions: 62 source-size and eight package-fanout entries.

The exact 259-test Memory-plan/profile fixture gate passed in 495.441 seconds,
the 36-test fanout/consumer gate passed in 30.168 seconds, and the 301-test
architecture/project-policy gate passed in 18.920 seconds. Tier validation
retained all 4,557 IDs and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`;
the 1,177-test fast lane passed in 23.793 seconds; the architecture guard
passed over 991 sources and 110 packages with 127 warnings; and Ruff,
formatting, compilation, and diff checks passed. The combined support batch
then passed the canonical full regression: all 4,557 tests completed in
2,470.206 seconds with the same three expected skips.

The next atomic fixture-ownership batch moved the complete 385-line model
embedding fixture into `test_support` byte-identically, digest
`1eeb48e2b9e8090238a83250bf34f9e506677eb814f089e098995403022bbd45`,
and moved the complete 593-line Memory plugin fixture there with only its
true-owner model-fixture import changed, final digest
`496100f492008b46f5ee4136f230d2fef3f840031f75875c82c851b605e26148`.
The shared Memory semantic fixture became a separate 479-line support owner,
digest
`fa9e0c48b92d3db2b5e7bb9284b76f6d99e814687c1bf9d757f874a80eec1754`.
Its exact fourteen-node source/AST manifest has digest
`a72662644ae433ca6653bd5a862471ae3ed21f6412615e51b4dd77afaaaa7509`;
test-local invocation, database, retained-state helpers and the entire
TestCase remain in the discovered module. That module fell from 1,069 to 625
lines, final digest
`0c0b626c6b0897d74eed2c108c340a400a5b425a698e7829251999bd4fe019f3`,
while all fifteen class methods, all eleven test IDs, and canonical ID digest
`65461989f6131db3fc77e79c8f82e1b8845d9edc95ee363ee5659877109efdae`
remained exact.

All 44 former-owner imports across 25 files now target the true support
owners; no old dotted or filesystem path, compatibility module, re-export, or
duplicate module object remains. The tests root ratcheted from 342 to 340
direct modules, while `test_support` grew from nine to twelve direct modules
and remains an autonomous acyclic leaf. Discovered test-to-test dependency
pairs/statements fell from 145/147 to 143/145; direct and transitive
support-to-test edges remain zero. The resolved semantic source-size entry was
removed without replacement and the tests fanout ceiling was ratcheted to 340,
leaving 68 temporary exceptions with ledger digest
`1232a83d0c08e9a7c5c62d0243ebb4a8514c6bafbd7daeb7d48831de5462e8c1`.

The exact 24-module, 253-test consumer matrix passed in 346.644 seconds with
canonical ID digest
`dccfe3b3e29a1315dd8e22e0af2baeb4df9016060bd6d5edca36f8b4ae7a9d3b`.
The 301-test architecture/project-policy gate passed in 17.874 seconds; tier
validation retained all 4,557 IDs and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`;
the 1,177-test fast lane passed in 21.977 seconds; the architecture policy
passed over 993 sources and 124 packages with 125 existing warnings; and
repository-wide Ruff, formatting, compilation, and diff checks passed. The
batch then passed the canonical full regression: all 4,557 tests completed in
2,482.251 seconds with the same three expected skips.

The next narrow support cut moved only the immutable computer-resource fixture
values and their two factory functions out of
`test_computer_execution_facts.py`. The six unchanged source/AST nodes have
manifest digest
`1b34627e25c79501cc25d8f3f0d96507823548fbea166f1969d3912b06ed9dbf`
and now live in the 142-line
`computer_execution_resource_fixture.py`, digest
`1794e43eb90256de77fb2d62caedb9cfb213fa9e884d05824d6eddb32624767c`.
All test-local intent, response, event, and assertion behavior remains in the
discovered suite. Its three TestCases, all fifteen methods, and canonical ID
digest
`42eedd182f695df31a064f78e4b6b7d03e5b4b41998f96fb19693ae303fe51d9`
remain exact while the file fell from 1,029 to 900 lines, final digest
`652da78c9466b909bce2b1b72dfc245f14b32c4cc16944165985d702b5166d6e`.

The resolved 1,029-line exception was removed without replacement, leaving 67
temporary exceptions with ledger digest
`1dc14abbfee2dfa9d8f319fd8b5e99b371866bb0edd722da8dacc3ff0db01528`.
The tests root remains at 340 direct modules; `test_support` is now a
thirteen-module autonomous leaf with no support-to-test edge. The exact
15-test suite passed in 0.169 seconds; the 301-test
architecture/project-policy gate passed in 17.546 seconds; tier validation
retained all 4,557 IDs and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`;
and the 1,177-test fast lane passed in 22.097 seconds. Architecture policy
passed over 994 sources and 124 packages with 125 existing warnings, and
repository-wide Ruff, formatting, compilation, and diff checks passed. The
batch then passed the canonical full regression: all 4,557 tests completed in
2,503.018 seconds with the same three expected skips.

The final autonomous-support batch moved three complete reusable fixture
closures without moving a TestCase or deleting a test. The 36-node capability
admission closure now belongs to the 191-line
`capability_admission_fixture.py`, digest
`c71998d67daf73ced65c69515e3917418b34bf994d2a9b1a92a216b14a3322d5`;
the thirteen-node connection closure belongs to the 97-line
`connection_fixture.py`, digest
`03d4502f9fac79f78a7ee77bbb5c141584ec0dfed15c67f21d4429503acc2613`;
and the 34-node capability-invocation closure belongs to the 445-line
`capability_invocation_fixture.py`, digest
`e960a99078d946043e56698dae88dec5b36569a60ee8990060d21d6d06f5afbe`.
The handlerless-preflight fixture remained in its discovered suite, and every
live consumer—including the nested trace import—now targets the true support
owner. No compatibility alias, re-export, old owner import, or support-to-test
edge remains.

After final Ruff import normalization, the retained suites are respectively
656, 585, and 832 lines with digests
`41335ef16997e59fde89ea9eb7c72f32851918ac5fbbb7febb66a6731e6b2a73`,
`94671591fb1b771f444238d7710bbfd0ed527be6d29ae30837f5022844b84e48`,
and
`000ac802aa37f1022e0f89bbbd7aea7ceb8ec21ef18d3369fdb879a9c600bd75`.
Their retained TestCase source and AST bodies remain exact, with 18, 20, and
19 methods and all 57 canonical test IDs unchanged, digest
`c2ca93987327860a7177ce43c2938e58203a57eace784047de3b57ee9ede5573`.
The invocation suite's 1,240-line exception was removed without replacement.
The ledger now contains 66 entries—59 source-size and seven package-fanout
entries—in seventy physical lines, digest
`54e818fc85f994d959d4a6c6251777a8b48d03602fc02284c6c4cceb0c98eeb5`.

The tests root remains at 340 direct modules. `test_support` is now a frozen
sixteen-module autonomous leaf: its graph contains sixteen singleton SCCs,
and it has zero direct or transitive edge into `tests`. Discovered
test-to-test dependencies fell from 143 pairs and 145 statements to 118 and
119, with pair digest
`3253a4876353275ed6f2f82d0cdd658c19b9911a400fe81de7aef845ad8bdadf`.
The exact 24-module, 396-test consumer matrix passed in 130.530 seconds with
two expected skips and canonical ID digest
`4c2ed2ed6f99fc407ff725b4fe5483d02f06225f7f2c53c2ce646093619c2b1b`.
The 301-test architecture/project-policy gate passed in 17.087 seconds; tier
validation retained all 4,557 IDs and canonical digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`;
and the 1,177-test fast lane passed in 21.679 seconds. Architecture policy
passed over 997 sources and 124 packages with 125 existing warnings, and
repository-wide Ruff, formatting, compilation, and diff checks passed. The
batch then passed the canonical full regression: all 4,557 tests completed in
2,506.304 seconds with the same three expected skips.

Three further true-owner normalizations removed discovered suites as fixture
owners without adding a support module or moving a test identity. The immutable
local-model-caller plugin ID now has one owner in the 419-line
`test_support/support_plugin_lifecycle.py`; the OpenAI and Ollama runtime suites
import it there. Their exact 51-test selection passed with digest
`980208e4d2a7339a08677876dcd8493fb3218db40c74ba155fbd86e97082ed01`,
and discovered test-to-test dependencies fell from 118 pairs/119 statements to
116/117, digest
`f27ab249a9de9ef7c62244c84efedeaeceab7a29a8996221b3133bdd66e535f0`.
The local-HTTP event-origin value now has one owner in the 100-line
`test_support/connection_fixture.py`; its exact 20-test selection passed with
digest
`428fe71c1a01745d6472de1d9a161416cc7cccda79d2e14173bfa536ec42806e`,
removing `test_local_http_secrets -> test_secret_commands`. The complete
permission-decision fixture bundle now comes from the existing 191-line
`test_support/capability_admission_fixture.py` and lifecycle support owner.
`test_permission_decision_inspection.py` fell from 700 to 528 lines, while its
seventeen tests and the ten HTTP permission-decision tests passed as an exact
27-ID selection with digest
`b3a868aa1219b7cf75cf77e4614b6a651379d68e5d5d92e75ef21cf0c4416a2f`.
That removed `test_http_permission_decisions ->
test_permission_decision_inspection`. The canonical current graph is therefore
114 pairs/115 statements, 78 importers, and 48 discovered targets, digest
`ed94ebad477922dee577617186f8a364641adfde43dd3ee905a4cd302cf472d9`.
`test_support` remains a sixteen-module autonomous leaf with no direct or
transitive edge into `tests`.

The depth-sensitive repository-root prerequisite is also complete. The new
24-line, standard-library-only `tools/repository_paths.py`, digest
`3ac4b10d41381cc622a185e32c9d9e41eb0f6e33ab1d8c038e87f69afc011b96`,
discovers the repository through the exact `pyproject.toml`,
`BRANESPACE_PROJECT_BLUEPRINT.md`, and `branespace/__init__.py` marker set.
All 63 fixed-parent expressions across 62 files now use that stable owner;
zero `Path(__file__).resolve().parents[1]` expressions remain under `tests` or
`test_support`. An existing repository-policy test proves discovery from a
simulated deeply nested future test path without adding a test ID. The five
sibling probe/fixture paths remain intentionally sibling-owned and are reserved
for atomic co-moves rather than being converted to repository-relative paths.

The exact nine-module root-sensitive selection passed all 159 tests in 90.096
seconds. Tier validation retained the 328-module map and all 4,557 canonical
IDs; the 1,177-test fast lane passed in 20.610 seconds; architecture policy
passed over 1,036 sources and 134 packages with 117 existing warnings; and
repository-wide Ruff, format, compilation, and diff checks passed. Import
normalization also ratcheted the exact temporary ceilings for
`test_memory_operation_bindings.py` from 1,312 to 1,310,
`test_model_inference_capability_contract_package.py` from 1,125 to 1,124,
and `test_plugin_runtime_contract_sidecar_integration.py` from 1,381 to 1,380.
No ceiling increased. The ledger remains 58 entries, digest
`ddd46b0b2de2a52f6cf8d1694dbee1754fefe1367bb68a504eca120845db74f3`.

The next three fixture closures removed another ten discovered-test
dependencies without moving or deleting a test. Permission-grant and
plugin-lifecycle read helpers, plus the handlerless and raising-provider
generated-plugin fixtures, now have one true owner in the 357-line
`test_support/capability_admission_fixture.py`. The complete deterministic
Memory-aware durable-profile constructor now belongs to the 349-line
`test_support/agent_run_binding_fixture.py`. The three former discovered
owners import those definitions from support, and all external consumers
target the support owners directly; no compatibility alias or support-to-test
edge was introduced. The exact thirteen-module selection passed all 175 tests
in 60.765 seconds. The canonical current graph is now 104 pairs/105
statements, 70 importers, and 45 discovered targets, digest
`cea1ec3d0d3d1d6573d4df218ff149023c0817549e17cd73e2c6b39d3b6442fe`.
Tier validation retained all 328 modules and 4,557 canonical IDs, including
the unchanged 1,177-test fast lane and whole-inventory digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.

The frozen sixteen-module temporary support leaf then became a ten-context
pure hub before any further extraction. Its 4,308-line pre-move inventory had
digest
`0f59adbdd00395f59d2ac3981deeda1ce4565109778035a58aecee936f0e4067`;
the reviewed mapping had digest
`06ab2658affad2985662a184042660fd26c985704c651d056ed96a366fba225e`.
The new `agents`, `capabilities`, `computer`, `connections`, `conversations`,
`http`, `memory`, `models`, `plugins`, and `substrate` packages are inert
structural owners. The root contains only its initializer and those child
packages; `capabilities` has three substantive modules, `memory` has five,
and every other leaf has one. No alias, re-export, compatibility module,
substantive initializer, or mixed hub/leaf package was introduced.

All 239 static support imports across 117 files were retargeted atomically.
Nine moved support modules remained byte-identical; seven changed only their
internal support-import nodes. Zero old direct-leaf import, root-level
`from test_support import ...`, dynamic import, patch string, or
support-to-test edge remains. The resulting sixteen-module support graph has
eleven acyclic edges and sixteen singleton SCCs. Tier validation retained the
same 328 modules and all 4,557 IDs, and the discovered test-to-test graph
remained exactly 104 pairs/105 statements with digest
`cea1ec3d0d3d1d6573d4df218ff149023c0817549e17cd73e2c6b39d3b6442fe`.
Architecture policy passed over 1,046 sources and 144 packages with the same
117 existing warnings; all thirteen touched oversized importers remained at
their exact recorded line ceilings.

The 1,177-test fast lane passed in 20.057 seconds, and the seventeen
repository-policy/guard tests passed in 1.286 seconds. The exact 110-module
direct-importer gate executed 1,372 rooted tests in 968.021 seconds, including
the configured local Ollama live smoke, and passed with two expected skips;
its rooted-ID digest was
`e0b5b738defe73007739c012b9586bf8d414cfd96d7958dcc82a33ecf679e63b`.
Compilation, Ruff checking, and formatting passed for the complete support
and test trees.

Two model-inference fixture closures then removed eighteen further
discovered-test dependencies. The 442-line
`test_support/models/inference_provider.py` owns the fifteen-definition
provider/caller/request/grant closure, with definition-AST digest
`138ccb5faa7b94a9eee059e8f6177a7aa379baf4ee1ef0ed89e6edfcd2325da5`.
The 172-line `test_support/models/scoped_authority.py` owns the separate
ten-definition scoped-authority closure, digest
`15a12f18f17e60af363b434a7506dc6515895803bd6e793ef0ddb6fffedbb603`.
Their differently shaped scoped-grant helpers remain distinct. Generated
provider behavior and every TestCase stayed in place; every consumer and the
two former discovered owners now import the true support definitions, with no
compatibility re-export or support-to-test edge.

`test_model_inference_invocation.py` fell from 2,602 to 2,190 lines and its
exception ceiling ratcheted to that exact value;
`test_model_inference_scoped_authority.py` fell from 412 to 262 lines. The
exact fifteen-module selection passed all 347 tests in 184.002 seconds with
ID digest
`273c1592cfaac4ca6c298c4f0fa5c510e76aa382a474c0592516a8fb5d5e3345`.
The dependency graph is now 86 pairs/87 statements, 62 importers, and 43
targets, digest
`678d0001844665e039bcdd7c6f4b67d6a6f94b7bda85a5972e4bb1c43de666ec`.
Tier validation retained all 4,557 IDs; the eighteen-module support graph
remains acyclic with eleven internal edges and zero edge into `tests`.
Architecture policy passed over 1,048 sources and 144 packages with the same
117 warnings, and Ruff, format, compilation, and diff checks passed.

Two Memory planning/profile fixture closures then removed eight more
discovered-test dependencies. The 304-line
`test_support/memory/operation_plan_dependencies.py` owns the exact
fourteen-symbol model-provider, requirement, runtime-source, and call-count
closure formerly hosted by `test_memory_operation_plan_dependencies.py`;
`_drifted_embedding_options` remains local because it is not shared. The
204-line `test_support/memory/profile_routes.py` owns the exact seven-symbol
profile-route/model-only-caller closure formerly hosted by
`test_memory_profile_plan_helpers.py`. All eight consumers now import the
support owners directly, with no compatibility re-export or support-to-test
edge. The former owners fell to 175 and 363 lines. The scoped-plan admission
ceiling also ratcheted from 2,606 to its exact 2,601 lines.

The exact nine-module selection passed all 103 tests in 186.634 seconds. Tier
validation retained the same 328 modules and all 4,557 IDs. The independently
recomputed dependency graph is now exactly 78 pairs/79 statements, digest
`f0acbe422f30a981bbbbe424bc9c348572f488c87817bddbf6d9c4873a087ba4`.
The 31-module support graph has eighteen acyclic internal edges and zero edge
into `tests`; no mutable module state or TestCase moved. Architecture policy
passed over 1,050 sources and 144 packages with the same 117 warnings, and
Ruff, format, compilation, tier, and diff checks passed.

The next HTTP-facing support cut removed seven more discovered-test
dependencies while preserving the boundary between inbound HTTP fixtures,
capability-database readers, connection projections, secret-vault behavior,
and Memory revectorization projections. New true owners are the 54-line
`test_support/capabilities/local_http_surface.py`, the 14-line
`test_support/http/local_server.py`, the 24-line
`test_support/secrets/local_http.py`, and the 83-line
`test_support/memory/http_revectorization.py`; the existing connection and
HTTP-fake owners grew only to 134 and 57 lines. Three exact duplicate closures
were consolidated, removing forty net fixture-definition lines. Mutable
authorization/idempotency dictionaries remain suite-local, guarded readers
remain distinct from strict readers, and semantically different vault fakes
remain separate. No compatibility alias, re-export, or support-to-test edge
was added.

The exact twelve-module gate passed all 130 tests in 39.766 seconds. Tier
validation retained all 4,557 IDs across 328 modules. The independently
recomputed canonical graph is now 71 pairs/72 statements, digest
`9524df93ffb623f1efc212eceb55e9caead94446d9f1fda2f2e02433aa77fb54`.
The 36-module support topology has nineteen acyclic internal edges and zero
edge into `tests`. Architecture policy passed over 1,055 sources and 145
packages with the same 117 warnings, and repository-wide Ruff, formatting,
compilation, and diff checks passed. The two computer/HTTP dependencies remain
intentionally deferred because their complete fixture closure still crosses a
computer-suite owner.

The first residual Memory profile batch then removed 26 pairs and 27 import
statements. Four autonomous owners now hold the exact scoped-caller,
plan-admission, profile-coordination, and profile-fanout closures; the existing
provider-database support owner gained only the exact authority-grant helper.
All seventeen consumers import the true owners directly. The former six suites
contain neither duplicate definitions nor compatibility exports, and the
four-line provider-call wrapper was deleted in favor of its existing true
owner. Module-object patch seams, import-time captures, generated runtime
strings, and exact authority behavior remain intact.

The exact seventeen-module gate passed all 188 tests in 1,086.099 seconds with
ID digest
`02606930ed584cfd3f9d58fb4cbc9c7dc247e22e02c36549c3b2df4c9957e5bf`.
The independently recomputed graph is now 45 pairs/45 statements, digest
`9bf1a0ac4cccb53cbc84ceba0482092cb7ce0b2e0b79d4bc5e096820160c54c2`.
Tier validation retained all 4,557 IDs. The 40-module support graph has 26
acyclic internal edges and zero edge into `tests`; architecture policy passed
over 1,059 sources and 145 packages with 117 existing warnings. Repository-wide
Ruff, formatting, compilation, and diff checks passed. The profile-fanout
suite fell below the hard limit at 979 lines and its exception was removed;
the remaining affected ceilings ratcheted to 1,335, 1,466, and 2,296.

The second Memory batch removed the nine residual Memory-aware agent
fixture dependencies. Exact outer-authority/prebinding, prepared-execution,
and coordination closures now belong to three autonomous modules under
`test_support/agents`; all seven affected suites import those owners directly.
The five audited transfer hashes reproduce, including the required restoration
of two decorators outside the raw definition slices. Module-object patching,
import-time captures, generated runtime strings, grant/revoke behavior, and
zero-lane authority semantics remain intact. No compatibility alias, re-export,
or TestCase moved.

The exact seven-module gate passed all 60 tests in 510.229 seconds with ID
digest
`036ac7af9dcf97050a79ea4e3541d3eb29da59450aaaf5f2426fc7c4feb8b719`.
The independently recomputed graph is now 36 pairs/36 statements, digest
`cb436691d50b8e981c91bf3e84f13bc86779b1d77b7dd53b6c315b1122b477a8`.
Tier validation retained all 4,557 IDs. The 43-module support graph has 32
acyclic internal edges and zero edge into `tests`; architecture policy passed
over 1,062 sources and 145 packages with 115 existing warnings. Repository-wide
Ruff, formatting, compilation, and diff checks passed, and every affected
source/support file is below 1,000 lines.

The third Memory batch removed its final five non-revectorization seams.
Operation-binding, operation-database, and Recall fixtures gained autonomous
owners; the existing fanout and provider-database owners gained only their
exact certified-plan and profile-route closures. The Memory support leaf now
contains fifteen substantive modules, below the sixteen-child review bound,
and remains a leaf rather than a mixed hub.

The pre-edit Recall audit exposed and corrected an evidence defect. The prior
claimed 377-line hash could not be reproduced, and its cited class range
omitted `_Fixture`'s `@dataclass(frozen=True, slots=True)` decorator because
`ast.ClassDef.lineno` begins at the class declaration. Two independent reads
proved the source-preserving closure is 378 lines with digest
`b613b01efef68bd345fa8cb3ca1258ee6fd8917b25ab7230250770a60f82f461`;
that exact decorated closure moved. The other four transfer hashes reproduce
unchanged, with only the required self-owner type-annotation qualification
removed in fanout.

The exact ten-module gate passed all 120 tests in 56.851 seconds with ID digest
`60ae722ccc0096d02b08a608909890171e4e79792418ead24496080cf5b76885`.
The independently recomputed graph is now 31 pairs/31 statements, digest
`2290ab433670bb16199cfb0bc99eef4f748055bbd0507ead40829970fb440f9a`.
Tier validation retained all 4,557 IDs. The 46-module support graph remains
acyclic with zero edge into `tests`; architecture policy passed over 1,065
sources and 145 packages with 114 existing warnings. Repository-wide Ruff,
formatting, compilation, and diff checks passed. The two touched oversized
ceilings ratcheted to 1,210 and 1,471, while the Recall owner fell to 410
lines.

The seven Memory-revectorization dependencies then moved into a separate pure
support context rather than overfilling the Memory leaf. The new sibling
`test_support/memory_revectorization` leaf contains exact start-command,
authorization, acquisition, and HTTP-projection owners. The existing HTTP
owner moved there byte-for-byte, and `test_support/memory` fell from fifteen
to fourteen substantive modules. The root remains a pure hub, both children
remain pure leaves, and neither requires a fanout exception.

All three audited revectorization closures reproduce their source hashes:
`ec239e6c5c42282e46244808b5efc1bdd47620d60a47a707090aa5bab240e339`,
`6abd246c723f176651a966970f5012a4dca508ebe0f7532713e95a9fee36b2a7`,
and
`e16e7274c1d01b5b327284c84d5464cc6fbf65ce7c2491e452dd0d29b1656a16`.
All seven discovered consumers and both HTTP consumers import the new owners
directly, with no alias, re-export, or TestCase move.

The combined twelve-module gate passed all 142 tests in 87.040 seconds; the
canonical 127-ID Memory subset retained digest
`e91c980db3115e6b21c2a0ce24d53f916f78da47abaaab7ba00dcaa507bf3041`.
The independently recomputed graph is now 24 pairs/24 statements, digest
`b85b741bc9ad62d7bda73ca5fefd6740d9d69468f7888a75128c99ce9e00d688`.
Tier validation retained all 4,557 IDs. The 50-node support graph has 51
acyclic internal pairs, zero edge into `tests`, and zero mixed package.
Architecture guard and its seventeen focused policy tests passed, along with
repository-wide Ruff, formatting, compilation, and diff checks.

The next fixture-ownership batch removed eleven unrelated agent-run,
conversation, model-embedding, and model-inference dependencies from the
discovered-test graph. Six bounded owners now live under the existing
`test_support/agents`, `test_support/conversations`, and
`test_support/models` leaves. All eighteen former owners and consumers import
those owners directly; no alias, re-export, TestCase move, or support-to-test
edge was introduced.

The exact eighteen-module gate retained 324 rooted test identities with digest
`3751d9d9743b9fe865718ab4ff4f6866949d810b861c66aa2064290b99a7e070`
and passed all 324 tests in 130.170 seconds. The canonical discovered-test
graph is now thirteen pairs/thirteen statements, digest
`19c125f21c9d3a84b97cd40285f2160c6cf721777e39720715b637bbe06efe8c`;
the residual graph contains only the ten audited computer-suite dependencies
and three Ollama-runtime dependencies. Tier validation retained all 4,557 IDs
across 328 modules. The 56-node support graph has 58 acyclic internal edges,
zero edge into `tests`, and zero mixed package. Architecture guard and its
seventeen focused policy tests passed over 1,075 sources and 146 packages with
112 existing warnings. The temporary CLI-test ceiling remains exactly 7,692
lines. Repository-wide Ruff, formatting over 1,034 files, compilation, and
diff checks passed.

The non-HTTP computer fixture batch then moved process-supervisor,
controlling-terminal, and runtime-mount fixtures into three exact owners under
the existing `test_support/computer` leaf. All former owners and consumers
import them directly. The literal generated runtime source was exhaustively
compared across 512 option combinations before its former owner was removed;
the distinct terminal and supervisor fake types remain distinct.

The exact eight-module gate retained 164 test identities with digest
`9b19e330d5f607c13cce121562cd3d214597babbe192a519bfb49a296096da11`
and passed all 164 tests in 9.223 seconds. Tier validation again retained all
4,557 IDs across 328 modules. The discovered-test graph is now seven
pairs/seven statements, digest
`2b6ad50b0641daa22deff70de857e749113f372a2c37c5546190b63029949763`;
only the four HTTP-computer and three Ollama-runtime dependencies remain.
The 59-module support topology remains a pure hub with bounded leaves, zero
cycle, zero edge into `tests`, and zero mixed package. Architecture policy
passed over 1,078 sources and 146 packages with the same 112 warnings.
Temporary test-size ceilings fell from 1,387 to 1,314 lines for the presenter,
1,675 to 1,299 for the supervisor, and 3,395 to 3,027 for runtime mounts;
the manager-lifecycle ceiling remained exactly 1,465. Repository-wide Ruff,
formatting over 1,037 files, compilation, and diff checks passed.

The Ollama fixture batch then established one bounded
`test_support/models/ollama_runtime.py` owner for shared activation, identity,
model-tag, show-model, and embedding HTTP fixtures. The concrete provider
runtime remains unimported, its distinct byte-response fake remains local, and
no inbound-HTTP fixture leaked into model support. Four former owners and
consumers now import the exact support owner directly.

The exact four-module gate retained 64 test identities with digest
`a772131a768ba06600244295f97c02a55dc19175e093bc7bbe4e97e7530f19f6`
and passed all 64 tests in 9.675 seconds with two expected skips. Tier
validation retained all 4,557 IDs across 328 modules. The discovered-test
graph is now the final four HTTP-computer pairs/four statements, digest
`6d3e3d66ab8793498668d964815cbee86dd41d8eb356a5e331b4c832d53c1559`.
The 60-module support topology has 70 acyclic internal edges, zero edge into
`tests`, and zero mixed package; the model leaf has seven direct modules.
Architecture policy passed over 1,079 sources and 146 packages with the same
112 warnings. The Ollama provider test ceiling fell from 1,573 to 1,556
lines, and the embedding-runtime ceiling fell from 1,671 to 1,579 lines. The
embedding result is one line below the read-only projection because that
projection retained the old test-to-test import while also counting its
replacement; the implementation correctly removed it. Repository-wide Ruff,
formatting over 1,038 files, compilation, and diff checks passed.

The final HTTP-computer fixture cut moved the exact direct-supervision,
resource-descriptor, and local-HTTP result closures into three peer owners
under `test_support/computer`. Mutable authorization/idempotency objects,
sealed binding values, result-construction chains, and production patch seams
remain exact; the superficially similar execution-resource fixture was not
substituted because its sealed identity differs.

All 88 affected tests retained their IDs, combined digest
`6da4021b4fc267c41d649b3d528150d1f61dc2a9b0bd39ab59aa7e8907490aee`,
and exact test-method ASTs. All 88 passed in 2.191 seconds. Tier validation
retained all 4,557 IDs across 328 modules. The discovered-test dependency
graph is now empty: zero pairs, zero statements, canonical digest
`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.
The 63-module support topology has 61 unique internal edges, is acyclic, has
zero static/dynamic/patch-string edge into `tests`, has zero mixed package,
and has no leaf above sixteen modules. Architecture policy passed over 1,082
sources and 146 packages with the same 112 warnings. The two touched
oversized test ceilings ratcheted to 1,031 and 1,198 lines. Repository-wide
Ruff, formatting over 1,041 files, compilation, and diff checks passed.

The canonical pre-move full regression then passed all 4,557 tests in
2,363.133 seconds with 4,554 passes, three expected skips, zero failures, and
zero errors. The post-run inventory remained exact at 328 modules: module-map
digest `8939355cfafb89812983dcec407b50af8e2485135ebbcb2d1e1746732b0dccb1`
and all-ID digest
`591db791119da6b2a8203aa4fcd1c83f55fabf074d2cad04f691e7b6b4a16b1f`.
This closes the required behavioral gate after the discovered-test dependency
graph reached zero and before the reviewed byte-move begins.

### Wave 7 — semantic consolidation

Consolidate only candidates that pass the lossless test gate. Perform ADR and
evidence-corpus work in documentation-only changes after production and test
structure is stable.

The fresh-byte read-only ADR corpus audit, over corpus digest
`7dc818f54e123e30ad9ab0aa54a0d74fe063e18a405be6c84abfbf2fe706ebc9`,
found 35 Accepted decisions totaling 7,443 lines, one Rejected decision, no
Proposed or Superseded decision, and no exact cross-file duplicate normalized
paragraph of at least 25 words or sentence of at least 12 words. The prior
7,396-line snapshot became stale only because ADR-004 gained a legitimate
47-line plugin-author import amendment already consumed by the OpenAI and
Ollama production plugins; that amendment is not reduction material.
No Accepted ADR is presently proven redundant or safely removable. Rejected
ADR-120 is the sole defensible optional retirement candidate, but it cannot be
removed from the current dirty tree: it requires explicit user approval, a new
clean committed annotated baseline tag that actually contains ADR-120, a
cohort-aware `LEGACY-MAP.md` row with replacement `None`, current-reference
rewording in ADR-121, companion demotion to non-authoritative historical
evidence, and generalized multi-cohort structural tests. Until those
preconditions are deliberately authorized, retain ADR-120 and record the ADR
reduction review as complete with no Accepted-authority reduction.

The post-tier lossless test audit likewise proves no deletion. Across the
frozen 328 modules and 4,557 IDs there are zero byte- or AST-identical test
files, zero duplicate test bodies after removing names and locations, and zero
duplicates after alpha-renaming locals while preserving constants. The 36
tests taking at least ten seconds consume 28.61% of recorded runtime, but none
shares even a constant/local-normalized shape with another slow test. Similar
architecture and behavioral proofs cover distinct runtime/source, route,
custody, restart, provider, or failure dimensions. The safe consolidation
target is therefore fixture ownership, not test deletion: the current graph
contains 184 test-to-test pairs, and the first Memory, model/connection, and
capability fixture batches can remove 112 while retaining every test identity.
Actual deletion remains gated on branch/context coverage plus representative
mutation or fault-seed evidence that does not yet exist.

### Wave 8 — alpha freeze report

Run the complete Core and external-plugin verification matrix, update every
row with exact evidence, and report remaining functional gaps without
converting them into structural success claims.

#### 2026-07-31 current-state alpha checkpoint

The dated supporting record
`docs/superpowers/specs/2026-07-31-integrated-alpha-acceptance-matrix.md`
captures the current worktree's exact pass, host-only, missing, intentional,
and externally gated rows. It is release evidence, not architecture authority
or a claim that the integrated alpha is complete.

The post-structure complete regression passed all 4,557 tests in 2,321.923
seconds with three expected skips, zero failures, and zero errors. The
reconciled tier manifest classifies those identities across 421 explicit
modules with all-ID digest
`3ba1ae0bfefd590cbf0847d8b400f6a158624104a6ee42cfe2693e02c31371ce`
and module-map digest
`4cd3518fc3e04274d02b4a99263385e1fadbc97e73b881050a3f926262f92b7f`.
The architecture guard passes over 1,338 sources and 303 Python packages with
84 warnings and zero errors. Its final sixteen exact exceptions are one
coordinated Memory unit: one package fanout, six production files, and nine
dependent test files.

Live local evidence proves the current model-provider vertical slice without
inflating it into a four-plugin claim. The opt-in
`qwen3-embedding:0.6b` Ollama smoke passed, trusted CLI inference through
`ai.branespace.provider.ollama.local` returned exactly
`branespace-live-ok`, and one-time HTTP shell authority successfully read the
live Ollama `model.infer` options. Generic local HTTP model invocation remains
deliberately denied, and no model-specific HTTP route exists; the intended
HTTP product path is agent invocation.

The integrated alpha remains functionally blocked because the current
repository ships no production sequential agent provider, Memory
strategy/private-vector-database provider, or local-computer resource
provider. HTTP also lacks plugin lifecycle mutation and browser-compatible
high-risk computer approval. Those feature tasks are recorded explicitly in
the matrix and are not being smuggled into this behavior-preserving refactor.

#### 2026-07-31 approved Memory cut completion

The approved atomic Memory cut completed the final repository-local structural
unit. The former flat `memory_operations`, `memory_provider_databases`, and
`memory_revectorizations` owners now form the exact seven-child
`app/services/memory` hub: operation contracts, operation authority, operation
coordination, operation databases, operation invocations, provider databases,
and revectorizations. The three legacy package paths are absent and
non-importable; no forwarding initializer, compatibility alias, or reverse
import remains.

The active-generation split retains one canonical slotted lane-custody class
and one canonical slotted coordination-capsule class. Their private slot
descriptors exactly match the approved baseline. Seven uniquely named
stateless mixins own the bounded implementation facets; there is no duplicate
same-named class identity, dynamic class assembly, or descriptor donation.
The two database-lane validation functions remain module-owned, with exact
custody types supplied by the canonical caller and no reverse import. All 75
Memory production modules import, their 303-edge internal graph is acyclic,
all fourteen active-generation modules keep empty public exports, and every
Memory production file is below 1,000 physical lines.

The nine dependent oversized test owners were split without moving or adding a
test identity. The tier inventory remains exactly 4,557 tests across 421
modules, with all-ID digest
`3ba1ae0bfefd590cbf0847d8b400f6a158624104a6ee42cfe2693e02c31371ce`
and module-map digest
`4cd3518fc3e04274d02b4a99263385e1fadbc97e73b881050a3f926262f92b7f`.
The reconstructed frozen Memory matrix maps 75 legacy keys to 102 current
modules and retains 1,055 unique canonical identities with digest
`97ad0c2e2be105b4b2abd06dd271c71dc0de45ab77c289f450528a94bf14b0b6`;
all 1,055 tests passed in 1,608.185 seconds with zero skips, failures, or
errors. One stale post-split test patch was corrected to target the exact
Recall execution consumer binding; production behavior did not change.

The architecture lane passed all 350 tests in 23.637 seconds, and the fast lane
passed all 1,177 tests in 24.942 seconds, both with their frozen hashes
unchanged. The canonical full regression passed all 4,557 tests in 2,541.627
seconds with the same three expected skips and zero failures or errors.
Repository-wide Ruff, formatting over 1,361 files, compilation, diff
integrity, and tier validation pass. The architecture guard passes over 1,402
source files and 310 Python packages with 77 warning-only notices, zero errors,
and an empty exception ledger.

This closes the repository-local structural work. It does not claim the
four-plugin product alpha is complete. A clean commit and a fresh verification
run from that immutable commit remain release-baseline work and require an
explicit commit decision.

## Completion Gate

This plan is complete only when:

- all 35 original production source-size entries and every original test
  source-size entry are removed;
- every exact package-fanout entry is removed and the architecture guard passes
  with an empty temporary ledger;
- no handwritten governed file exceeds 1,000 physical lines;
- every Python package satisfies hub-versus-leaf shape;
- every governed Python package has at most 16 direct children;
- crowded packages use the approved bounded categories;
- no obsolete compatibility module remains solely to preserve a former flat
  private catalog;
- every Core object imported by an external production plugin artifact is
  imported through an approved versioned `plugin_api` leaf;
- test support, tiers, identities, timing lanes, and focused commands are
  documented and executable;
- every removed or consolidated test passed the lossless gate;
- every ADR/evidence change passed its governance and history-preservation
  gate;
- Core and affected external repositories pass focused and complete
  verification from clean pinned commits; and
- the alpha matrix distinguishes every current pass, gap, and externally gated
  requirement with exact evidence.
