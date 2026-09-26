# iMessage R&D verification — 2026-09-25

This record covers the implemented standalone plugin, local CLI setup, remote
conversation host and original Run approval owners. It is focused development
evidence, not release qualification or proof of Apple interoperability. All
homes, conversations, providers and native-helper subprocesses used by the tests
are disposable. No real Messages account was accessed.

## Remote conversation and approval checks

Run from the Core repository:

```sh
.venv/bin/python -B -m unittest discover -s tests/unit/app/channels -q
.venv/bin/python -B -m unittest \
  tests.integration.governance.channels.test_records \
  tests.integration.governance.channels.test_runtime \
  tests.integration.governance.channels.test_submission -q
.venv/bin/python -B -m unittest \
  tests.integration.governance.channels.test_conversation_host -q
.venv/bin/python -B -m unittest \
  tests.integration.governance.channels.test_tool_decision -q
.venv/bin/python -B -m unittest \
  tests.integration.governance.channels.test_computer_decision -q
```

Results, in the same order: **28, 22, 7, 7 and 3 tests pass**. The host suite
completed in approximately 107 seconds. Tests with an actual local MCP fixture
require permission to bind its loopback socket in the development sandbox.

The unit and canonical-record checks cover separate route consents, CLI display
of immutable records, malformed controls, exact account/chat/direction,
message deduplication, atomic admission rollback, concurrent decisions, expiry,
revocation, complete review delivery, bounded guesses, ordered output chunks,
and retaining uncertain sends across database reopening. Mounted-runtime checks
exercise actual lifecycle activation, registered transport risk, missing/revoked
grants and pausing on receiver failure.

The host suite starts real isolated function-tool Agent Runs from admitted phone
messages. It verifies canonical replies, no duplicate turn, atomic `/new`,
original-owner `/cancel`, factual status after an unfinished turn, a phone-approved
typed tool, bound Memory recall and observation, and native search/image output.
The Memory cases check that remote execution creates no permission grants and
cannot reactivate a revoked scope. Generated images remain canonical local
artifacts; outbound text only reports their availability.

Computer and tool decision tests consume the phone response through the original
approval CAS and dispatch owner. They cover allow-once, denial, wrong/stale
presenters and revocation between consent and effect. A route grant review is
not accepted as operation approval custody. Local Profile grants remain required.

## Actual installed plugin rehearsal

```sh
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -B -m unittest \
    tests.integration.governance.channels.test_imessage_plugin \
    tests.integration.governance.channels.test_installed_conversation -q
```

**Two tests pass** in approximately 34 seconds after the protocol correction
below. Both copy, install, enable and activate the actual independent
plugin into disposable homes. A real child process speaks the helper's stdio RPC.
The transport test covers receive/send custody, durable accepted delivery and no
resend. The conversation test additionally admits a phone request into the
original session, runs the real Agent worker, delivers the complete computer
action review, receives its control reply, executes the synthetic computer action
once and sends the canonical final answer. The model and computer provider are
synthetic; the plugin and Core owners are the implementation under test.

A final protocol review found that the adapter used `reactions` where upstream
requires `include_reactions`. The focused subscription test first reproduced the
failure, then passed after correction. Both installed-helper fixtures now reject
undocumented subscription keys. This is source/documentation conformance, not
native runtime evidence. The upstream
[RPC reference](https://github.com/openclaw/imsg/blob/main/docs/rpc.md) and
[JSON fields](https://github.com/openclaw/imsg/blob/main/docs/json.md) were checked
on 2026-09-25; a real executable has not been qualified.

From `branespace_plugins/channel.imessage`:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest discover -s tests -q
/Users/ivansivak/dev/projects/branespace/.venv/bin/ruff check --no-cache imessage_channel tests
```

**Twenty tests and Ruff pass.** Disposable subprocesses exercise malformed and
oversized frames, duplicate JSON fields, stderr pressure, stalled input/output,
deadlines, subscription overflow and cleanup. Adapter checks cover account drift,
route direction, self echoes, exact send targets, disabled SMS fallback, uncertain
acknowledgements, inert registration, exact manifest contract digests, required
host receive context, attachment metadata, threads and identified forwards.

## Existing owner and migration compatibility

```sh
.venv/bin/python -B -m unittest \
  tests.integration.agents.runs.sequential.computer.test_operation_approval_sqlite_projection \
  tests.integration.governance.channels.test_migrations -q
.venv/bin/python -B -m unittest \
  tests.unit.agents.run_contracts.test_function_tool_implicit_initial \
  tests.unit.agents.run_contracts.test_function_tool_initial_challenges \
  tests.unit.agents.run_contracts.test_sequential_computer_operation_approvals \
  tests.unit.agents.run_contracts.test_sequential_computer_executions -q
.venv/bin/python -B -m unittest \
  tests.integration.agents.function_tool_preparation.coordinators.test_memory.FunctionToolMemoryTests.test_real_worker_recalls_into_model_then_observes_one_completed_turn -q
```

Results: **10, 33 and 1 tests pass**, respectively. The migration/projection
checks retain old local Job/delegation payload behavior alongside the additive
remote schemas. The existing local Memory round trip still recalls into the
model and observes one completed turn.

## Architecture and source checks

```sh
.venv/bin/python -B -m unittest \
  tests.unit.app.services.agent_tools.test_bound_invocations \
  tests.unit.app.services.agent_tools.test_native_tool_callback \
  tests.architecture.repository.test_import_and_core_boundaries \
  tests.architecture.plugins.test_source_catalog_boundaries \
  tests.architecture.memory.test_memory_runtime_boundaries -q
```

The first run had **68 passes and one stale Core Conversations manifest inventory
expectation**. After updating that inventory for the three channel contracts and
canonical channel record types, the following focused rerun passed all **20**
tests. The other 49 passing tests were not rerun unnecessarily.

```sh
.venv/bin/python -B -m unittest \
  tests.architecture.plugins.test_source_catalog_boundaries \
  tests.unit.app.services.agent_tools.test_bound_invocations -q
.venv/bin/python -B tools/repository/architecture_guard.py --check
```

The repository structural guard passes its hard limits (4,554 source files and
985 directories at that check; 345 existing size warnings). Runtime discovery
remains inert and feature providers import only public plugin APIs.

Fifteen ADR register/precedence/companion checks pass using this exact selection:

```sh
.venv/bin/python -B - <<'PY'
import unittest
from tests.architecture.repository import test_project_metadata as module
suite = unittest.TestSuite(
    module.ProjectMetadataTests(name)
    for name in unittest.defaultTestLoader.getTestCaseNames(module.ProjectMetadataTests)
    if any(term in name for term in ('adr', 'decision_spine', 'companion'))
)
result = unittest.TextTestRunner(verbosity=0).run(suite)
raise SystemExit(not result.wasSuccessful())
PY
```

Ruff reported zero diagnostics across the 274 changed Core Python files at the
final source review. `git diff --check` and the channel documentation's local
link check pass. CLI parser/help and setup command flags
were checked; no live setup or native permission prompt was run.

## Other observed repository failures

The working tree includes substantial unrelated concurrent work. These broader
failures were observed outside the passing channel checks; unrelated suites were
not rerun as concurrent work continued:

- `tests.architecture.application.test_app_service_package_layout` reported three
  unrelated unlisted modules: `relevance/query/settlement.py`,
  `relevance/query/response_validation.py` and `relevance/runtime/query_recovery.py`
  under `branespace/app/services`. The channel and Memory metadata modules have
  been added to the relevant inventory.
- `tests.integration.agents.function_tool_preparation.initial_consent.test_implicit_initial_owner`
  ran six tests with one failure: the `profile` subcase of
  `test_profile_or_presenter_changes_after_eligibility_cannot_approve_the_challenge`
  patches a Profile store `get` method that the retained immutable Profile lease
  no longer reads. The same failure was reproduced with the unchanged HEAD initial
  owner loaded in memory; the real Profile writer is fenced. This was not a clean
  checkout/full-suite comparison, and no unrelated production code was altered to
  satisfy the obsolete patch seam.
- An earlier full `tests.architecture.repository.test_project_metadata` run had
  35 tests with three failures and one error: Pillow dependency metadata disagreed
  with expected dependency sets/release inputs, and ADR-162 had 304 lines against
  its existing 300-line limit. These inputs were not changed by this task. The 15
  relevant ADR register/precedence/companion checks were rerun and pass.

## Remaining native and product work

- Select a compatible immutable `imsg` build and verify launcher-specific macOS
  permission attribution. No helper was installed or selected on this account.
- With an explicitly selected test chat and harmless content, test a real
  Mac/iPhone request/reply, approval, denial, revocation, helper loss and restart.
  The simulator cannot establish Apple delivery or account/device authentication.
- This slice uses local CLI setup and a foreground host. A combined setup UI,
  login service, offline catch-up, attachments and broader Profile modes are not
  implemented. The supported scope is described in the
  [integration guide](imessage-integration.md).
- Release qualification requires separate owner approval after native validation.
  No publication, dependent-repository repinning, compatibility-lock generation,
  release artifacts or canonical release evidence were produced. The entire
  repository test suite was not run.
