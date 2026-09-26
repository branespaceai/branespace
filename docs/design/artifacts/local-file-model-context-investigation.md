# Local file to model context: investigation and implementation

Date: 2026-09-26. R&D evidence, **not architecture authority or release
qualification**. The initial diagnosis below preceded the user's approval to
implement. The implementation follows the accepted 2026-09-26 amendment to
[ADR-159](../../adr/decisions/agents/ADR-159-profile-bound-agent-tools-and-resilient-invocation-boundary.md)
and its reciprocal computer, sequential Run and contextual-model boundaries.
The live incident remains unresolved; its original uncertain operation was not
repeated. The implementation and its bounded verification are recorded below.

## Observed incident

Read-only inspection identified session
`e83773ce-0a2a-48d4-b56b-f02409a5cda4`. Its first turn listed Desktop files and
completed, including a completed computer-execution Move. The next turn asked
to recognize one of those images. Both turns selected OpenAI `gpt-6-sol` and
`agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2`.
The second turn had zero accepted artifacts.

Its Job `ca7aca55-1e29-45a7-867f-f14530cd74d9` contains:

| Sequence | Operation | Durable outcome |
| --- | --- | --- |
| 1 | Memory recall | Completed |
| 2, 4, 6 | Model inference | Completed |
| 3 | Cloudflare Docs Search | Succeeded, effect confirmed |
| 5, 7 | Cloudflare API Spec Search | Succeeded, effect confirmed |
| 8 | Model inference | Running, no terminal receipt |

No computer operation was attempted in the image-recognition turn. The three
MCP operations are settled; the uncertainty belongs to the following model
Move. Its canonical tail records input selection, model intent and
`kernel.model.invocation.started`, followed by the conversation's unknown
outcome. No model completion/failure or Run closure was recorded. Invocation
start is not proof that a provider dispatched an external request. The user
reported no terminal diagnostic beyond server startup.

Content-free inspection evidence is retained at
`/private/tmp/local-image-run-inspection-20260926.json`. The exact image was not
opened, copied, imported or sent to a model during this investigation. No live
Run was retried, resolved or otherwise modified.

## Findings and limits

**Confirmed baseline capability gap: new material could not become model context
within the same Run.** `_BoundFunctionToolModel` validated and froze the accepted
artifact tuple at preparation, then reuses it for every model invocation
(`branespace/app/services/agents/tools/execution/model.py`). Computer execution
returns bounded stdout/stderr bytes encoded as base64; the engine frames that
result as text context. A filename, path or base64 string in stdout does
not become a contextual artifact. The operation workspace prepares accepted
inputs and collects bounded output files only after successful Run completion
(`branespace/app/services/agents/sessions/context/operation_workspace.py` and
`runtime/function_tool_execution.py`). Copying an image into that workspace
therefore does not admit it to the ongoing model requests.

This is distinct from initial attachment support. Accepted ADR-136 defines
exact artifact/version/content verification and provider-owned contextual
encoding. ADR-159's current optional contextual profile accepts zero to eight
initial artifacts, but does not grant dynamic local-file acquisition. Its
normative companion's MCP result lane admits text and bounded structured JSON,
not images, binary data or embedded resources. A Cloudflare tool cannot bridge
this missing local-file path.

**Observed unrelated tool selection.** The image turn chose Cloudflare search
tools instead of a local computer operation. Core did not contain a routing
rule mapping local images to Cloudflare. The engine exposes native computer
execution separately from model-proposed function tools. Raw private model
responses and tool arguments are not retained in the inspected history, so the
precise rationale for those choices is not recoverable. Tool selection needs a
targeted strategy evaluation; it must not be patched with a Cloudflare or
filename exception list.

**Unconfirmed root cause of the final model failure.** The durable evidence
identifies the unresolved model Move but cannot distinguish all failures
before handler entry, during provider execution or while settling its result.
Deterministic tests distinguish known revocation and malformed returned replies
from provider exceptions with uncertain outcomes. A separate diagnostic probe
also found that a context-construction exception inside the provider membrane
can be conservatively classified unknown despite zero handler calls. That is
a concrete classification/diagnostic gap; it is not proof that this live Run
encountered it. Adding file support alone must not be claimed to repair this
unknown outcome or justify replay.

## Recommended design

Extend the existing computer, artifact and contextual-model owners with a
bounded **acquire exact material → admit exact model input** path. Do not add a
parallel file store, model-provider filesystem access or a general URI fetcher.

1. The engine proposes acquisition of a particular file from its selected
   computer resource. The computer provider owns path interpretation, file
   opening and the read implementation. An additive typed operation must use
   existing capability policy and approval, with exact resource and operation
   binding. A directory listing grants no blanket content-read authority.
2. Acquire a bounded immutable byte snapshot. File replacement, symlink
   traversal, special files, truncation and resource changes need explicit
   behavior. The proof binds the bytes actually acquired, not merely the
   pathname that existed earlier. Do not encode material into command stdout
   and then heuristically reinterpret it.
3. The host admits that snapshot through existing artifact/object-store
   boundaries, with exact digest, size, media type, artifact/version identity
   and acquisition provenance. The Agent receives a Run-bound reference and
   safe metadata; it receives no ambient object-store access. Record acquisition
   as an input fact, independently of whether the Run later completes.
4. Separately admit disclosure of that exact version to the selected model
   destination. Local read and model disclosure are distinct decisions; trusted
   UI can present them together when both are required. Existing initial-input
   grants must not silently widen to arbitrary future files. New scope or
   reviewed consent must make the additional authority explicit.
5. The next model Move materializes only the currently admitted exact set.
   Reuse existing provider-neutral contextual request encoding where its
   contract already fits; version the new acquisition/custody/authority
   boundary, rather than changing old package meanings in place. Revalidate
   grants, provider compatibility and cumulative Run budgets before disclosure.
   Do not scan the workspace or attach every output automatically.
6. Preserve the artifact's exact version and provenance for later conversation
   reuse under the existing context rules. The Shell projects the attachment,
   approval, acquisition failure or unsupported media clearly. It does not
   decide custody or turn an unresolved attempt into a completed result.

The initial source can be a local computer plugin. The same host-owned artifact
and model-disclosure stages can serve another admitted computer or content
source without knowing its provider implementation. Remote MCP media would
still need its own separately reviewed source contract; this proposal does not
silently enable it. Images, documents and other media use the same identity and
custody mechanism, but each model/provider must explicitly support the selected
media. Universal composition does not imply that every model understands every
file format.

The approved implementation amended ADR-159 and the reciprocal ADR-122/123/136
boundaries. It adds no numbered ADR, separate canonical file store or generic
kernel file-reading service. The exact wire and custody rules reside in the
existing ADR-159 companion.

## Separate reliability slice

Record bounded content-free phase and failure-class evidence for model-step
failures, correlated with the existing Move/invocation. Preserve exception
details, request bodies, responses, credentials and image bytes outside public
diagnostics. Where the host can positively prove failure before dispatch, record
that known outcome; where dispatch or settlement is uncertain, preserve unknown
and prohibit automatic replay. A stage label alone is not no-effect proof.

Give the engine truthful capability descriptions and a bounded stop/clarification
path when required material cannot be acquired. Test unrelated distractor tools
alongside the valid file workflow; do not hardcode tool brands or model names.

## Bounded verification plan

| Scenario | Required evidence |
| --- | --- |
| List directory → select image → approved read/disclosure → next model Move | Exact image bytes reach a synthetic contextual provider through the admitted reference |
| Same flow with unrelated MCP tools selected | Correct available source can satisfy the request; no required reliance on a remote search tool |
| Initial upload versus in-Run acquisition | Same contextual encoding for the same exact bytes; independent acquisition authority |
| Different computer or contextual provider | Contract substitution works without concrete imports or special-case dispatch |
| Missing/replaced file, symlink, special file, oversized or unsupported media | Bounded explicit failure, no unapproved bytes released |
| Revocation or profile/resource drift between acquisition and disclosure | No model disclosure and no silent substitute |
| Lost acquisition reply, restart, model exception, lost settlement | Exact receipts/current state preserved; no automatic repeat of uncertain work |
| Two concurrent Runs and cumulative material limits | No cross-Run handle use, leakage or per-call budget reset |
| Later conversation reuse | Exact retained version and current disclosure authority, not a reread of a changed path |

Run focused contract tests first, then a disposable installed-plugin rehearsal
with a synthetic image, isolated ports and a recording model-protocol fixture.
Actual paid-provider or personal-image testing remains a separately authorized
step. No release qualification or artifact repinning is required for diagnosis.

## Baseline verification performed before implementation

Existing focused tests ran without real provider calls. Commands from the Core
repository unless a different working directory is stated:

```bash
PYTHONPATH=.:../branespace_plugins/provider.openai:../branespace_plugins/provider.openai/tests .venv/bin/python -m unittest -v test_function_tools.OpenAIFunctionToolTests.test_contextual_tools_preserve_existing_images_files_and_explicit_model test_function_tools.OpenAIFunctionToolTests.test_optional_contextual_tools_with_one_real_artifact_preserve_exact_format test_function_tools.OpenAIFunctionToolTests.test_optional_contextual_tools_reject_invalid_version_bytes_or_tools_before_access
# 3 passed, 0.008s. Actual OpenAI adapter encoding; recording transport.
.venv/bin/python -m unittest -v tests.contract.tools.agent.test_model_exchange.ToolAwareModelContractTests.test_contextual_request_keeps_existing_exact_artifact_custody_checks tests.contract.tools.agent.test_model_exchange.OptionalContextToolContractTests.test_one_exact_v2_accepts_text_only_and_real_artifacts_in_order tests.contract.tools.agent.test_model_exchange.OptionalContextToolContractTests.test_v2_uses_existing_artifact_integrity_and_custody_bounds
# 3 passed, 0.011s.
.venv/bin/python -m unittest -v tests.integration.agents.function_tools.execution.test_model_moves.OptionalAttachmentModelMoveTests.test_same_optional_profile_keeps_exact_model_contract_with_zero_or_one_artifact
# 1 passed, 26.566s. Disposable mounted provider and SQLite custody.
.venv/bin/python -m unittest -v tests.integration.agents.function_tools.execution.test_model_moves.FunctionToolModelMoveTests.test_late_revocation_before_handler_settles_known_failure_without_provider_call tests.integration.agents.function_tools.execution.test_model_moves.FunctionToolModelMoveTests.test_mixed_response_is_invalid_and_persists_no_private_provider_fields tests.integration.agents.function_tools.execution.test_model_moves.FunctionToolModelMoveTests.test_provider_exception_preserves_running_move_and_prohibits_retry
# 3 passed, 40.070s. Zero-call known denial, invalid reply, and uncertain exception/no replay.
```

From `/Users/ivansivak/dev/projects/branespace_plugins/agentic_engine`:

```bash
BRANESPACE_REPO=/Users/ivansivak/dev/projects/branespace /Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest -v tests.test_function_tool_runtime_provider.FunctionToolStrategyTests.test_native_computer_and_function_tools_keep_separate_callbacks
# 1 passed, 0.006s. Initial invocation from the wrong directory failed at import;
# the corrected documented runner above executed the test.
```

These 11 checks establish existing attachment encoding/custody, separate native
computer callbacks and current failure semantics. They do not establish visual
recognition quality, implement dynamic material admission, or reproduce the
unknown live model exception. Independent review found no concrete correction
needed in this bounded diagnosis and proposal. Documentation scope and
`git diff --check` were checked; the skill's default structure check passed for
`docs/design` without exceptions. At that stage no product source, live home, Profile,
permission or service was changed.

An additional offline probe exercised the actual local artifact import and
OpenAI encoder with a synthetic image and recording transport:

```bash
.venv/bin/python /private/tmp/branespace-local-image-capability-20260926/probe.py > /private/tmp/branespace-local-image-capability-20260926/probe-result.json
# Exit 0. Exact imported bytes became native image input; provider received no
# canonical artifact identifiers. Paths and image-shaped computer output stayed
# text. Arbitrary paths were rejected as artifact inputs; agent-origin use of
# the trusted local import was denied. No network/computer effect; home removed.
```

A separate in-memory probe used `FunctionToolModelMoveTests` and patched only
two deterministic failure sites, with disposable setup/cleanup in each case:

| Failure injection | Provider calls | Recorded Move | Raised result |
| --- | --- | --- | --- |
| Second `_BoundFunctionToolModel.request` call raises `ValueError` | 0 | Failed | `SequentialAgentModelCallbackUnavailable` |
| `queries.ProviderInvocationContext` constructor raises `ValueError` | 0 | Running | `SequentialMoveOutcomeUnknown` |

The probe exited 0; it was run as a heredoc and no standalone script/log was
retained. Its result identifies the phase-classification distinction, not the
cause of the user's missing model receipt. No live recovery follows from it.

## Implemented slice

The contextual function-tool v2 Run can now offer an optional exact-file
acquisition callback when its selected computer provider explicitly implements
the separate critical `computer.artifact.acquire.v1` contract. The engine asks
for one absolute path. Core presents separate signed, one-use reviews for the
read and for disclosure of the captured artifact version to the exact selected
model. Neither a directory listing nor a previous file approval authorizes a
new read. The ordinary computer execution and initial attachment contracts are
unchanged.

The macOS computer plugin owns descriptor-relative file opening, symlink and
special-file rejection, bounded reading and observed-mutation checks. Core
retains an acknowledged acquisition Move, then publishes the exact bytes through
the existing artifact and object-store owners. The next model invocation
receives only explicitly admitted versions, after currentness and disclosure
checks. Initial and acquired inputs share the existing eight-file/16 MiB Run
limit. The worker receives metadata, never raw file bytes or object-store
access. Files on disk and command output are never scanned for attachments.

Conversation inspection shows verified snapshots in a separate “Files acquired
during this run” section, including after a later failure or unknown outcome.
“Use in next prompt” explicitly queues the saved exact version as a draft
attachment; preview and download use the same captured bytes. This does not
submit the prompt or change the selected profile. An incompatible profile keeps
the existing visible compatibility recovery. Acquired-only history is never
automatically selected; later explicit submission follows ordinary attachment
and history-selection rules.

Read approval denial performs no acquisition. Disclosure denial retains the
local acquisition fact but supplies no new model material. Revocation, expired
reviews, missing receipts and uncertain commits cannot confer disclosure.
Unknown acquisition is retained and stops without automatic repetition. This
does not provide resumed approval authority after Core restart, or claim the
cross-restart physical quarantine of the separate computer-execution contract.

The separate invocation defect is fixed by distinguishing context construction
before provider entry from provider execution and cleanup after entry. A proven
zero-dispatch construction failure now settles as a known failure. Exceptions
after entry remain conservative; an uncertain external effect is not retried.
Diagnostics contain only bounded phase/outcome/code fields and correlation IDs,
never exception text, arguments, credentials or file bytes.

## Disposable integrated results

The full hosted HTTP rehearsal installed, enabled and activated the actual
Agentic Engine and macOS computer plugin in disposable homes. It used the real
approval endpoints and signed proofs, supervised workers, artifact owner,
recording model adapter and durable Run lifecycle. The model decisions were
deterministic; no paid or external model was called.

| Scenario | Expected and observed | Evidence |
| --- | --- | --- |
| Exact read and disclosure | Subsequent model receives original bytes and Run completes | Hosted HTTP regression, real computer plugin |
| Source changes after acquisition | Model receives the captured version, not changed path contents | Same HTTP regression overwrites the synthetic source before disclosure |
| Read denied | No acquisition event and no file material at model | Hosted HTTP denial regression |
| Disclosure denied | Acquisition remains local; no admitted-disclosure event or file material at model | Hosted HTTP denial regression |
| Actual engine plus computer provider | Engine requests acquisition, model receives exact bytes, completion review finishes | Normal lifecycle integration with both actual plugins |
| Missing or oversized file | Explicit bounded unavailable response; no partial bytes | Native and supervised provider regressions |
| Unknown callback or malformed worker result | Stop without repeat or finalizer | Real worker IPC regressions |
| Changed receipt/content/Run/disclosure | Reject materialization | Artifact custody adversarial regressions |
| Desktop and narrow-screen approval panels | Both reviews and actions remain reachable; denial submits no effect | Actual browser with controlled protocol fixture |

The first hosted rehearsal preserved a useful failure: its newly completed
acquisition Move was rejected by the older model-prefix validator. The validator
now admits this exact role only under the optional v2 profile, with sequence and
binding checks. The same HTTP scenario passed after correction. The safe
failure evidence is `/private/tmp/computer-artifact-http-failure.json`; it is a
separate synthetic failure, not the explanation for the original live Run.

Reproducible commands, measured results and cleanup evidence are retained in:

- `/private/tmp/computer-artifact-http-verification.md` — 56 SDK/worker tests,
  57 Engine strategy/IPC tests and four full hosted HTTP cases.
- `/private/tmp/computer-artifact-supervisor-20260926/verification.md` — 63 Core
  DTO/registration/supervisor checks, 17 native reader tests and three actual
  supervised acquisitions; all children reaped.
- `/private/tmp/computer-artifact-approvals-verification.md` — signed HTTP
  read/disclosure decisions, idempotence, expiry, revocation, restart and lost
  acknowledgement fences.
- `/private/tmp/browser-artifact-approval-20260926/evidence.md` — desktop and
  narrow browser presentation; owned browser fixture process stopped.
- `/private/tmp/browser-acquired-reuse-20260926/evidence.md` — actual Shell
  preview, explicit reuse and exclusion with the draft preserved; zero effects,
  owned server and tab closed. Approval and acquired-file Shell suites passed
  55 and 64 tests respectively; final TypeScript checking passed.

Supported scope is the local trusted Web Shell, the optional contextual
function-tool v2 profile, and an explicitly linked acquisition provider. The
implemented source provider is macOS. Earlier profiles, CLI/remote approval
surfaces, other operating-system providers and MCP binary resources do not gain
this capability. Their missing support remains explicit. A model must still
support the admitted media through its provider contract. Native reads detect
observed mutation; they are not transactional filesystem snapshots against a
malicious same-user writer.

Source patches are applied to Core and the two sibling plugins. They are not
activated in the user's live home. No live file, home, permission, original Run
or running service was changed. Visual-recognition quality with a real model,
release qualification, registry publication and GUI upgrade are unrun gates.
