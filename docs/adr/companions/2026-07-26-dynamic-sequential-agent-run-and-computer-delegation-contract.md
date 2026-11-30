# Dynamic Sequential Agent Run And Computer Delegation Contract

Date: 2026-07-26

Status: Accepted normative companion to ADR-123

Authority: This document inherits ADR-123's Accepted status and only its
scope.

Governing ADR: ADR-123. No other ADR incorporates this file.

## 1. Scope And Precedence

This document fixes the mechanical contract for the generic
`agent.run.sequential.trusted_host.v1` profile and, through ADR-147's bounded
amendment and ADR-148's immutable-package correction, the frozen v1 and current
text-v4/contextual-v5 conversation-specific profiles named in Section 2.1. Exact identities,
closed records, limits, binding, trusted-presenter
consent, finite computer delegation, typed callback behavior, per-Move effect
ordering, worker custody, CLI/HTTP mapping, restart classification, and
conformance remain profile-correlated.

ADR-123's 2026-09-25 approval-absence amendment narrows only the live approval
GET's empty result: Section 12 permits another explicitly selected live
presenter to receive content-free `none` under the same actor, authority scope,
Shell Origin, and host generation. Pending packets, decisions, uncertain
outcomes, public package identities, and invocation authority remain unchanged.

ADR-159's 2026-09-16 optional-attachment amendment admits its additive
`agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2`
profile with request `agent.run.request.sequential_conversation_contextual.v4`.
That closed request retains goal/metadata and no inline artifact bytes, while
Core-private current-turn custody may contain zero to eight accepted artifacts.
It pairs only with `model.infer.contextual_tools.v2`, retains the existing v2
worker and flat/optional composed callbacks, and adds no grant conversion.
The nonempty-artifact rule and package bytes for all earlier contextual profiles
in this companion remain unchanged. ADR-159's exact companion owns the new
identities, package data and bounded replacement mechanics.

ADR-163 amends the governing ADR only for the non-authorizing composition
projection: options v1 remains an exact historical identity outside current
registration, while current options v2 adds the opaque restart-stable computer
selection id. No Agent execution package or operation-authority identity in
this companion changes.

ADR-116's model-only and Memory-aware profiles remain closed and unchanged.
ADR-121 continues to govern Memory operations, private custody, embeddings,
and post-terminal observation. ADR-122 continues to govern the trusted-host
provider request/response and platform contracts. Its direct-supervised
companion remains direct-only. When this document refers to an ADR-121 or
ADR-122 identity, that identity retains its accepted meaning unless this
document explicitly allocates a new profile-specific identity.

ADR-016's parent-process runtime-loading rules also remain unchanged except
for the one profile-specific child bootstrap fixed in Section 8.1. That child
bootstrap is the only later phase allowed to import the exact activated
dynamic-handler module named by its already-validated launch recipe.

The generic profile is direct-local-operator, synchronous, sequential, and
non-resumable. The conversation profiles reuse only its trusted-host execution
machinery under a Core-owned durable turn, exact conversation authority, and
refreshable presenter. No profile admits a plugin caller, a
generic role protocol, parallel Moves, a Core Move/token/cost/time budget,
checkpointing, rebinding, PTY, secret injection, child agents, provider
fallback, or hostile-plugin containment. Only the conversation profiles admit
the exact conversation metadata and workspace/output publication boundary
defined below; they do not widen either generic sequential profile.

## 2. Exact Identities

### 2.1 Agent profile

```text
capability                         agent.run
contract / execution profile      agent.run.sequential.trusted_host.v1
semantic profile                  agent.run.semantics.sequential.trusted_host.v1
request schema                    agent.run.request.v1
provider result schema            agent.run.provider_result.v1
public response schema            agent.run.sequential.response.v1
binding schema                    agent.run.sequential.binding.v1
binding digest                    agent.run.sequential.binding_digest.v1
authority scope schema            agent.run.sequential.authority_scope.v1
authority scope digest            agent.run.sequential.authority_scope_digest.v1
runtime requirement schema        agent.run.sequential.runtime_requirement.v1
runtime requirement digest        agent.run.sequential.runtime_requirement_digest.v1
composition options historical    agent.run.sequential.composition_options.v1
composition options current       agent.run.sequential.composition_options.v2
provider context                  agent.run.sequential.provider_context.v1
worker-handler facet              agent.run.worker_handler.sequential.v1
worker settings                   agent.run.sequential.worker_settings.v1
worker computer plan              agent.run.sequential.computer_plan.v1
worker Memory result              agent.run.sequential.memory_recall_result.v1
worker Memory size shadow         agent.run.sequential.memory_recall_size_shadow.v1
worker model result               agent.run.sequential.model_callback_result.v1
worker computer result            agent.run.sequential.computer_callback_result.v1
worker callback error             agent.run.sequential.callback_error.v1
Job metadata                      agent.run.sequential.job_metadata.v1
Move metadata                     agent.run.sequential.move_metadata.v1
model-input selection             agent.run.sequential.model_input_selection.v1
model inference intent            agent.run.sequential.model_inference_intent.v1
terminal closure                  agent.run.sequential.terminal_closure.v1
observation claim                 agent.run.sequential.observation_claim.v1
observation terminal              agent.run.sequential.observation_terminal.v1
inspection result                 agent.run.sequential.inspection.v1
Move inspection page              agent.run.sequential.move_page.v1
Move inspection item              agent.run.sequential.move_inspection_item.v1
```

ADR-147's first-published additive conversation identities are frozen:

| Variant | Contract and execution profile | Semantic profile | Request schema | Bound model contract |
| --- | --- | --- | --- | --- |
| text only | `agent.run.sequential.conversation_trusted_host.v1` | `agent.run.semantics.sequential.conversation_trusted_host.v1` | `agent.run.request.sequential_conversation.v1` | `model.infer.v1` |
| exact current-turn artifacts | `agent.run.sequential.conversation_contextual_trusted_host.v1` | `agent.run.semantics.sequential.conversation_contextual_trusted_host.v1` | `agent.run.request.sequential_conversation_contextual.v1` | `model.infer.contextual.v1` |

Their independently reproduced immutable component/package vectors are:

| Profile | Semantic profile digest | Request schema digest | Provider-result digest | Package digest |
| --- | --- | --- | --- | --- |
| text v1 | `sha256:a12a7ac5e66834efe0e859145f9531b5482f0efdf5161c32de31879489eec3ed` | `sha256:6479ee761a341a620b78dcd82daec156e3e880ed4158d53ca204b2c71d1db743` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:6ebd32c39dbda0ae9943390be4f1a8eadb2e388d0b9b11bb79582ac0e735bf33` |
| contextual v1 | `sha256:4c9c0a21f6e78ef1bbb1d746fbc0d752a2d97df182175ab1c6f0ffff2de4c9b0` | `sha256:fd8b27364bda0ec0d32d36fe6735b5a6fddc85ff2774d362843a2a78d0cc4226` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:8a1f8ca6f222b8b10233c25408ea4e7c4bc21520392f46829a42cdcae9030e71` |

These conversation-v1 rows are historical-only. They cannot appear in live
source registration, provider compatibility, a new preset/default, preparation,
or dispatch. The generic sequential and contextual v1 packages listed above
remain separately live and byte-exact for their already-admitted CLI/HTTP
callers; their generic request schemas still admit no conversation metadata.

The first public release, 0.1.0, binds the following two ordinary conversation
profiles to the host-owned history descriptor defined below. The five current
function-tool profiles use the same descriptor under ADR-159.

| Variant | Contract and execution profile | Semantic profile | Request schema | Bound model contract |
| --- | --- | --- | --- | --- |
| text only | `agent.run.sequential.conversation_tools_trusted_host.v4` | `agent.run.semantics.sequential.conversation_tools_trusted_host.v4` | `agent.run.request.sequential_conversation.v2` | `model.infer.v1` |
| exact current-turn artifacts | `agent.run.sequential.conversation_contextual_tools_trusted_host.v5` | `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v5` | `agent.run.request.sequential_conversation_contextual.v3` | `model.infer.contextual.v1` |

Every conversation profile reuses the provider-result, public-response,
binding, authority, runtime, worker, lifecycle, and inspection identities
listed above. The exact selected contract, execution profile, semantic profile,
request schema, and bound model contract must match one row. Managed-standard
ordinary conversations select only this text-v4/contextual-v5 pair. The
contextual v3 request contains the sealed accepted-turn and conversation
metadata but no `attachments` field or artifact bytes. Core privately retains
the exact accepted artifact blocks through challenge preparation and supplies
them to every contextual model callback. The existing generic
`agent.run.sequential.trusted_host.v1` and
`agent.run.sequential.contextual_trusted_host.v1` packages and their exact
semantic/request schemas retain their prior bytes, digests, and caller scope;
neither accepts the conversation metadata below.

The retired tool-capable packages keep these immutable historical package
digests and role meanings:

| Profile and native roles | Semantic digest | Request digest | Provider-result digest | Package digest |
| --- | --- | --- | --- | --- |
| `agent.run.sequential.conversation_tools_trusted_host.v2`; `agent.run.semantics.sequential.conversation_tools_trusted_host.v2`; image v1, search v1 | `sha256:06c45e94ea6184ffc5fe8a48133146ce8a3e9de226927d9879bc390caab67930` | `sha256:928d85a25cf08847273f66b8b8d6ee25bd777f8627d40b590dd40b63fbcb7c3a` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:76715e6209aca4b6c4132f6b656fed4abe070503d18232db658e39e6bc6f5a95` |
| `agent.run.sequential.conversation_contextual_tools_trusted_host.v2`; `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v2`; image v1, search v1 | `sha256:e0b5a8b65f430b197b6339aa15d677bee3fc652c6ff6cc4d9f239878bc71b325` | `sha256:358c782206f3a00509f21906110bdbe822c554b723efec01eb1d8a7dfc5e6773` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:9f7a07d03e644194ac774cbefeeed2cd8243bdc89c659b344af050c2e3881c9d` |
| `agent.run.sequential.conversation_tools_trusted_host.v3`; `agent.run.semantics.sequential.conversation_tools_trusted_host.v3`; image v2, search v1 | `sha256:b9f67a21fd4dae695c1416aecab918ac528cb55bf45ac5cf8ca27da221068674` | `sha256:928d85a25cf08847273f66b8b8d6ee25bd777f8627d40b590dd40b63fbcb7c3a` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:bf11d6b8a127ea292282b397fa13f9d5aaf1cd723a03860db92ec199c25798b8` |
| `agent.run.sequential.conversation_contextual_tools_trusted_host.v3`; `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v3`; image v2, search v1 | `sha256:61687a247881f59763a81516659c5f6718245f7c0261bc07f5b4a6c7a416ad02` | `sha256:358c782206f3a00509f21906110bdbe822c554b723efec01eb1d8a7dfc5e6773` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:0c26e10f178613d8fa2fb0f187b3d33ae3246ea614e0ec6887cced530f3d2782` |

The exact
`agent.run.sequential.conversation_contextual_tools_trusted_host.v4` and
`agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v4`
package is also immutable historical configuration. Its
package digest is
`sha256:de6d765cc45977e8eb5a8ef00baef8b9c4b8ba42115b94f00e152064d9b84afb`;
it retains request-schema
`agent.run.request.sequential_conversation_contextual.v2` and its original
inline artifact-byte meaning. It is absent from live registration and cannot
be mixed with either current row.

The current pair reproduces these exact component/package vectors:

| Profile | Semantic digest | Request digest | Provider-result digest | Package digest |
| --- | --- | --- | --- | --- |
| text v4 | `sha256:dd9adf6c034bf10e5358693740760bdb8e2fa9e434d7226cc976014bc732b873` | `sha256:f1b5e05b7ba09fa2b20433857a8e249a4cd65dc4a49615473019beb00b956911` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:d96b15136d82933a62cfe00199e876d365210e0ddbef7ceb85844f5a5b483454` |
| contextual v5 | `sha256:10d8e54cb39407796d54ec361d7d9184582cb6c56cd3c2d1bfcdcb491d43a945` | `sha256:0acedef25074e00286fb00317e8332f5bcbddda74c86a008535b83ab9f0731f4` | `sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70` | `sha256:129bdadad499982b74261eb470129c54bba1efc1dc6b3951ea5f8aab32492443` |

The conversation-v1, tool-capable v2/v3, and contextual v4 packages preserve their exact
component digests and request-schema bytes. V2/v3 request-schema-v1 bytes differ
from the restored first-published conversation-v1 components above. All seven
packages are absent from the live package catalog. Only a separate bounded
historical validator may select one, and only from an existing durable record
that seals the complete exact profile, schema ids, component digests, and
package digest. Historical recognition is read-only: it cannot register or
qualify a provider, satisfy a compatibility requirement, create or default a
preset, prepare or dispatch a Run, consume authority, or retry an effect.

The profile fixes these existing/new Memory mediation identities:

```text
recipient                         agent.memory_recipient.sequential_agent.v1
downstream flow                   agent.memory_downstream_flow.sequential_bound_model.v1
policy                            agent.memory_policy.persistence_admitted.v1
limits                            agent.memory_limits.bounded.v1
recall dependency                 agent.memory_dependency.recall.v1
observe dependency                agent.memory_dependency.observe.v1
```

ADR-123 fixes the intended contract/profile, request/response schema
identities, and steward `ai.branespace.core.agent_runtime`, but acceptance does
not publish an ADR-117 source package or allocate its four component/package
digests. The separate 2026-07-31 `core.agent_runtime` `0.1.3` implementation
now publishes that inert package. Its independently reproduced exact digests
are:

```text
semantic profile  sha256:fd5db7a7677f9583533356b0f91fb7523ab7894408b7a91b1859aa3bc8664a30
request schema    sha256:b02da89f694c594b3849398eb1e2f42baa95e9e7f3b629cb3bb7cf419bb7672e
provider result   sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70
package           sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6
```

This satisfies only the source-package and four-digest gate. Before any
provider may claim it, its exact reference, ADR-118 sidecar, immutable pins,
complete conformance matrix, and external evidence must independently match.
Package availability alone is neither provider conformance nor execution
authority.

The generic package and four digests above remain unchanged. The two frozen
conversation-v1 vectors are now equally normative. The steward must publish
each current closed package and its independently reproduced release-bound digests
in a new immutable release; a provider must claim those exact references,
sidecars, and pins in its own new immutable release before either current
profile is eligible. For Branespace 0.1.0 only, `core.agent_runtime` 0.1.15
replaces the development inline-history declarations for the two current rows
above and the five current function-tool rows named by ADR-159. Their contract,
execution profile, semantic profile and request-schema names retain their roles.
Their pre-release digests cannot satisfy a new exact binding. Historical records
retain their recorded digests and confer no new authority. Once public, each
package's component bytes and digests are fixed under its published identity.

The closed `agent.run.request.sequential_conversation.v1` object contains
exactly:

```text
schema_version: 1
goal: one or more exact ordered {type: text, text: non-empty string} blocks
metadata: exact non-empty historical conversation metadata object below
```

The closed `agent.run.request.sequential_conversation_contextual.v1` object
contains exactly the same three fields plus `attachments`. `attachments` is a
non-empty ordered list of at most eight exact current-turn artifact blocks.
Each block contains exactly `type=artifact`, canonical UUID `artifact_id` and
`artifact_version_id`, 64-lowercase-hex `content_object_id`, bounded non-empty
`display_name` and `media_type`, bounded nonnegative `size_bytes`,
`encoding=base64`, and non-empty canonical `data`. Its artifact shape and byte
ceilings are identical to the unchanged generic contextual sequential request;
the conversation schema adds no artifact selector, ambient lookup, or routing
field. Both complete conversation requests remain subject to the 1,048,576
canonical-byte ceiling.

The historical contextual-v4 package's contextual-v2 request retains its
original inline artifacts and permits non-empty free-form prior text. The
current text-v2, contextual-v3 and contextual-v4 requests contain exactly
`schema_version=1`, `goal` and `metadata`. Their conversation-turn metadata
commits the exact accepted turn. Core separately revalidates the turn's
artifact identities and retains the exact accepted blocks in private custody.
No attachment selector, object-store handle or artifact bytes enter the
bounded Agent request.

The current conversation requests have exactly these three metadata keys:

```text
branespace.conversation_turn.v1
branespace.conversation_context.v2
branespace.operation_workspace.v1
```

`branespace.conversation_turn.v1` contains exactly
`schema_version=1`, canonical UUID `turn_id`, `conversation_id`,
`accepted_event_id`, and `claimed_generation_id`, exact
`preset_<32 lowercase hex>` `preset_id`, exact `rev_<32 lowercase hex>`
`preset_revision`, and bounded non-empty
`conversation_authority_agent_provider_id` and
`conversation_authority_agent_provider_plugin_id`. It is host currentness and
lineage material only. The Agent strategy must not place it in Memory input,
model input, computer input, generated artifacts, activity, or public output.

`branespace.conversation_context.v2` is a closed object with exactly
`schema_version` (integer 2), `message_count` (integer 0 through
9,223,372,036,854,775,807) and `coverage_digest` (a 71-character string).
The semantic validator requires `sha256:` followed by 64 lowercase hexadecimal
digits. Neither integer accepts a Boolean. Core counts the selected messages in
canonical order. For each, it appends the UTF-8 bytes of
`message_id:content_object_id:role` followed by one LF byte to the SHA-256
input, in that order. The empty selection has count 0 and digest
`sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.
Core rejoins the bound turn and its authorized history and verifies the
descriptor before using that source. The Engine places every opaque handle
from `conversation_history_handles` exactly once in the bound model layout.
Core resolves the selected sources there under current model-disclosure
authority. Message bodies, ordered identifiers and content reads stay with
the host. A caller-supplied handle or digest grants no history access or
model disclosure.

The frozen historical rows use `branespace.conversation_context.v1` alongside
the other two metadata keys. Its only fields are `schema_version=1`, Boolean
`truncated` and an ordered `messages` list of at most 64 whole completed
messages. Each has exactly `role=user|assistant` and `content`, an ordered
array of one to 64 blocks. Each block contains exactly `type=text` and
non-empty `text` of at most 262,144 UTF-8 bytes. In the two original
conversation-v1 schemas each text value is a non-empty unpadded string.
Recognize each later retired schema's original whitespace rule only under
its exact historical package. The complete outer request ceiling also applies.

`branespace.operation_workspace.v1` contains exactly `schema_version=1`,
non-empty NUL-free platform-absolute `working_directory`, `input_directory`,
and `output_directory` strings of at most 16,384 UTF-8 bytes, `input_files`, and
`output_limits`. The three normalized directories share one Core-custodied
parent and have final names `work`, `inputs`, and `outputs`; `working_directory`
equals the separately approved computer cwd. `input_files` is an ordered list
of at most eight unique non-empty basenames of at most 255 UTF-8 bytes. A name
cannot be `.`, `..`, contain NUL, `/`, or `\\`, or identify anything except a
direct regular input file. `output_limits` contains exactly
`max_files=4`, `max_file_bytes=786432`, and
`max_aggregate_bytes=2097152`.

Every object above is closed. Missing, extra, malformed, duplicate, unsafe,
over-limit, profile-mismatched, or non-canonical content rejects before worker
launch. The generic request schemas retain their existing empty metadata
objects and reject this three-key envelope.

The accepted roles are:

```text
agent provider                    agent.run.agent_provider
leaf model                        agent.run.model_provider
Memory recall                     agent.run.memory_recall_provider
Memory observe                    agent.run.memory_observe_provider
computer resource                agent.run.computer_resource
```

The Job type remains `agent.run.v1`. The Move types are:

```text
Memory recall                     agent.run.memory_recall.v1
model inference                   agent.run.model_inference.v1
computer execution               agent.run.computer_execution.v1
```

The event source is `kernel.agent.runtime`. The profile-specific events are:

```text
model-input selection            kernel.agent.move.sequential_model_input_selection.recorded
failure closure                  kernel.agent.run.sequential.failure_closed
cancellation closure             kernel.agent.run.sequential.cancellation_closed
observation claim                kernel.agent.run.sequential.observation_claimed
observation terminal             kernel.agent.run.sequential.observation_terminal_recorded
```

Existing role-specific intent and terminal facts remain owned by their
contract families. The Move relations are:

```text
Memory recall                     core.move.attempted_memory_recall
model inference                   core.move.attempted_model_inference
computer execution               core.move.attempted_computer_execution
```

### 2.2 Computer Run delegation

```text
computer execution profile        computer.execute.run_delegated.agent_sequential.v1
private binding                   computer.execute.binding.trusted_host.run_delegated.v1
sealed limits                     computer.execute.limits.run_delegated.v1
sealed policy                     computer.execute.policy.run_delegated.v1
predicate                         computer.execute.predicate.run_delegated.v1
displayed plan                    agent.run.plan.sequential_trusted_host.v1
prepare request                   agent.run.prepare_request.sequential_trusted_host.v1
challenge packet                  agent.run.challenge_packet.sequential_trusted_host.v1
prepare result                    agent.run.prepare_result.sequential_trusted_host.v1
cancel request                    agent.run.cancel_request.sequential_trusted_host.v1
challenge                        agent.run.supervised_challenge.sequential_trusted_host.v1
delegation scope                 computer.execute.run_delegation_scope.v1
Run delegation                   computer.execute.run_delegation.v1
run-delegated operation          computer.execute.operation_record.run_delegated.v1
run-delegated inspection         computer.execute.operation_inspection.run_delegated.v1
run-delegated intent             computer.execute.intent.run_delegated.v1
run-delegated terminal           computer.execute.terminal.run_delegated.v1
command result                   agent.run.sequential.command_result.v1
warning                          agent.run.warning.trusted_host_delegation.v1
CLI presenter                    agent.run.presenter.local_cli_controlling_tty.v1
CLI approval method              agent.run.approval.controlling_tty_exact_phrase.v1
Web Shell presenter              agent.run.presenter.local_web_shell.v1
Web Shell approval method        agent.run.approval.local_web_shell_explicit_action.v1
Web presenter bootstrap          agent.run.web_shell_presenter_bootstrap.v1
Web presenter session            agent.run.web_shell_presenter_session.v1
Web presenter proof              agent.run.web_shell_presenter_proof.v1
Shell reattachment registration shell.session_reattachment_registration.v1
Shell reattachment material     shell.session_reattachment.v1
Shell reattachment proof        shell.session_reattachment_proof.v1
Shell reattachment result       shell.session_reattachment_result.v1
Run approval decision            agent.run.approval_decision.sequential_trusted_host.v1
Run approval result              agent.run.approval_decision_result.v1
operation approval packet        agent.run.computer_operation_approval_packet.v1
operation approval plan          agent.run.computer_operation_approval_plan.v1
operation approval record        agent.run.computer_operation_approval.v1
operation approval decision      agent.run.computer_operation_approval_decision.v1
operation approval query result  agent.run.computer_operation_approval_query_result.v1
operation approval result        agent.run.computer_operation_approval_decision_result.v1
operation approval commitment    agent.run.computer_operation_approval_commitment.hmac_sha256.v1
binding digest                   computer.execute.binding_digest.run_delegated.v1
limits digest                    computer.execute.limits_digest.run_delegated.v1
policy digest                    computer.execute.policy_digest.run_delegated.v1
plan commitment                  agent.run.plan_commitment.hmac_sha256.v1
operation commitment input       computer.execute.operation_request_commitment_input.v1
operation request commitment      computer.execute.operation_request_commitment.hmac_sha256.v1
delegation scope digest           computer.execute.run_delegation_scope_digest.v1
HTTP start digest                agent.run.http_start_request_digest.sequential.v1
HTTP cancel digest               agent.run.http_cancel_request_digest.sequential.v1
```

The following ADR-122 identities are reused unchanged:

```text
computer.resource.descriptor.trusted_host.v1
computer.execute.request.trusted_host.v1
computer.execute.response.trusted_host.v1
computer.execute.provider_context.v1
computer.execute.callback.trusted_host.v1
computer.resource.principal_digest.v1
computer.resource.physical_lock_digest.v1
computer.execute.resource_quarantine.v1
```

The run-delegated event source is `kernel.computer.execution`. Its event types
are:

```text
kernel.computer.execution.run_delegated.intent_recorded
kernel.computer.execution.run_delegated.terminal_recorded
```

The typed commands are:

```text
kernel.agent_runs.prepare_sequential_trusted_host
kernel.agent_runs.approve_sequential_trusted_host
kernel.agent_runs.invoke
kernel.agent_runs.decide_computer_operation_approval
kernel.agent_runs.cancel_sequential
kernel.agent_runs.inspect
```

Preparation and invocation admit `local.cli`; private HTTP composition may
supply authority-verified `local.http`. Approval admits the matching
host-owned CLI or Web Shell presenter; HTTP command authority alone never
approves. Cancellation admits both origins, with HTTP reaching only the
authority-verified private path. Inspection is a query.

## 3. Fixed Limits

All counts and byte limits are checked before copying across the relevant
trust boundary. Integers are non-Boolean signed 64-bit values. The 2026-09-22
amendment removes the fixed operation-allowance and delegation-lifetime ceilings;
those two quantities use current user-configured policy within the exact shared
representation described in Section 5.2. Other cardinality and byte bounds,
including the independent 16 computer predicates, are unchanged.

```text
selected agent providers                                      exactly 1
selected leaf-model providers/models                          exactly 1
selected Memory recall providers                                  0..1
selected Memory observe providers                                 0..1
selected computer resources                                   exactly 1
active Moves per Run                                           at most 1
Core semantic Move-count ceiling                                   none
Memory recall callback attempts                                at most 1
simultaneous computer operations per delegation                at most 1
computer predicate entries                                      1..16
computer operation allowance                      positive; current policy
delegation lifetime seconds                       positive; current policy
challenge lifetime seconds                                        300
challenge token entropy bytes                                      32
challenge token ASCII characters                                  43
presenter bootstrap/session key entropy bytes                      32
presenter bootstrap/session key ASCII characters                  43
presenter nonce entropy bytes                                      32
presenter nonce ASCII characters                                  43
presenter handoff lifetime seconds                                300
presenter session lifetime seconds                            28,800
reattachment key entropy bytes                                    32
reattachment key ASCII characters                                43
reattachment proof lifetime seconds                               30
active prepared/approved challenges database-wide                 256
active challenge per authority scope/physical resource               1
active computer-operation approval per Run                            1
computer-operation approval lifetime seconds                     1..300
identifier UTF-8 bytes                                            255
authority-scope UTF-8 bytes                                     8192
canonical agent request bytes                              1,048,576
canonical agent provider-result bytes                      1,048,576
canonical effective plugin-settings bytes                  1,048,576
canonical worker Memory size-shadow bytes                  2,097,152
canonical worker model-result bytes                        2,097,152
canonical worker computer-result bytes                     3,145,728
canonical prepare-request bytes                            2,000,000
canonical challenge packet bytes                           2,097,152
canonical displayed plan envelope bytes                    2,097,152
canonical prepare-result bytes                             4,194,304
canonical initial approval-decision bytes                  4,194,304
canonical operation approval plan or packet bytes             262144
canonical operation approval-decision bytes                    16384
canonical presenter-bootstrap request bytes                    16384
HTTP presenter-bootstrap body bytes                            16384
HTTP reattachment registration/proof body bytes                16384
HTTP prepare/start body bytes                              2,097,152
HTTP initial approval-decision body bytes                  4,194,304
HTTP operation approval-decision body bytes                    16384
HTTP cancel body bytes                                         16384
HTTP response body bytes                                   4,194,304
worker semantic IPC frame bytes                              4,194,304
worker frames awaiting response                                      1
worker graceful-close seconds                                       2
worker termination-grace seconds                                    2
HTTP Idempotency-Key bytes                                        128
inspection Move page size                                       1..256
```

The two Memory counts are correlated: disabled mode requires zero of both;
bound mode requires exactly one of both from the same plugin, artifact, and
scope. A half-pair is invalid.

The existing generic request, Memory, model, safe computer descriptor,
computer request/response, executable, cwd, argument, stream, and provider-
deadline limits remain in force. ADR-147's two conversation request schemas
remain inside the same 1,048,576 canonical-byte Agent-request ceiling and add
only the exact nested limits in Section 2.1. The run-delegated limit record
copies the exact ADR-122 provider-declared deadline, stream, argument,
command-line, and concurrency values and adds no request override. Concurrency
must equal one.

There is no Engine-default computer allowance or delegation lifetime in Core.
Direct preparation input supplies both explicitly. New ordinary conversation
submissions without an explicit envelope capture current computer policy at
acceptance as described in Section 5.2; they do not reuse historical v1 fallback.
There is no Core field for `max_moves`,
tokens, monetary cost, inference cost, or agent time. Generic plugin-settings
custody may carry an opaque validated agent-plugin document; Core does not
interpret its keys. Move sequence uses the existing positive signed-64-bit
domain; inability to allocate the next exact sequence is a fatal platform
failure, not a configurable Move limit.

These are additional profile ceilings. Request, settings, layout, generation,
and other callback inputs are checked before worker launch or the relevant
effect. A provider or handler result is necessarily checked after that effect
returns but before IPC encoding, worker disclosure, or public return.
Oversize or invalid results follow the exact role-specific
`response_invalid`/fatal grammar and are never truncated.

Every complete framed request or result must satisfy both its named
canonical/size-shadow ceiling and the 4 MiB IPC ceiling including private
envelope overhead. The larger result/size-shadow ceilings deliberately cover
the maximum valid nested Memory/model response plus wrapper metadata and the
maximum valid ADR-122 computer response plus its callback wrapper; they do not
widen those nested contracts. The IPC ceiling does not authorize content
persistence, expand a nested role schema, or claim a process memory limit.
Worker grace values control host custody after an already-required close or
termination; they are not an agent Run deadline.

## 4. Closed Profile Binding

Every object in this document is closed. Unknown or missing fields, coercion,
non-canonical UUIDs, unsupported enum values, lone surrogates, non-UTC
timestamps, or values beyond Section 3 are invalid. UUIDs use lowercase
canonical RFC 4122 text. Durable timestamps use UTC RFC 3339 seconds with `Z`.
Digests and keyed commitments use their exact Section 6 domain and lowercase
hexadecimal representation. Nullable fields are nullable only where this
document says so.

### 4.0 Non-authorizing composition options

The host may answer one authenticated, profile-scoped read-only query with
current `agent.run.sequential.composition_options.v2`, containing exactly:

```text
schema_id, schema_version: 2
execution_profile
host_generation_id
agent_provider_id
model_options
memory_disabled_available: true
memory_bound_options
computer_options
```

Each model option is the safe provider/model identity, provider class, and
egress class already admitted by the existing model-options projection. Each
bound-Memory option is one safe Recall/Observe/plugin/scope tuple that can
satisfy this profile without exposing a pin, private generation, setting,
database, dependency, authority, or content. Each computer option is one opaque
`computer_selection_id`, mounted `resource_reference`, and exact ADR-122 safe
descriptor. The id is absent from that generic safe descriptor and inspection
record. Options v1 remains byte-exact historical state and is not callable;
there is no version negotiation.

The result is a momentary candidate projection, not discovery or authority.
The agent plugin and its UI may store non-secret preferred model, Memory mode,
Memory participant, and computer resource inside its own settings, but those
values are inert proposals. The trusted CLI or Shell submits an exact prepare
request; the host independently resolves, revalidates, and seals every role.
The worker receives only the final binding and never this projection, a
registry, or provider discovery. An empty candidate set never causes fallback.

### 4.1 Runtime requirement

`agent.run.sequential.runtime_requirement.v1` contains exactly:

```text
schema_id, schema_version: 1
execution_profile
model_role: agent.run.model_provider
model_contract_steward: ai.branespace.core.models
model_contract_id: model.infer.v1
model_contract_digest:
  sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391
model_minimum_participants: 1
model_maximum_participants: 1
memory_recall_role: agent.run.memory_recall_provider
memory_recall_contract_steward: ai.branespace.core.memory
memory_recall_contract_id: memory.recall.v1
memory_recall_contract_digest:
  sha256:0d88def57056d52f3c71d3534054882422849303cd2be73d9bfab4299a163ba9
memory_recall_minimum_participants: 0
memory_recall_maximum_participants: 1
memory_observe_role: agent.run.memory_observe_provider
memory_observe_contract_steward: ai.branespace.core.memory
memory_observe_contract_id: memory.observe.v1
memory_observe_contract_digest:
  sha256:2f1a14b811a5c8f20643c658260d7e383e6a9bd21eeb0541a28bb0aa0fd741b5
memory_observe_minimum_participants: 0
memory_observe_maximum_participants: 1
memory_modes: [disabled, bound]
memory_participant_correlation: disabled_zero_or_bound_exact_pair
computer_role: agent.run.computer_resource
computer_contract_steward: ai.branespace.core.computer_resources
accepted_computer_contracts: exact two-entry tuple below
computer_minimum_participants: 1
computer_maximum_participants: 1
sequential_callbacks: true
maximum_active_callbacks: 1
restart_resumption: forbidden
provider_selected_routing: forbidden
child_agents: forbidden
worker_handler_facet_id: agent.run.worker_handler.sequential.v1
```

`accepted_computer_contracts` contains exactly these closed entries, in this
order:

```text
entry 1:
  contract_ordinal: 1
  platform_family: posix
  contract_steward_plugin_id: ai.branespace.core.computer_resources
  contract_id: computer.execute.trusted_host.posix_argv.v1
  contract_digest:
    sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c
entry 2:
  contract_ordinal: 2
  platform_family: windows
  contract_steward_plugin_id: ai.branespace.core.computer_resources
  contract_id: computer.execute.trusted_host.windows_create_process.v1
  contract_digest:
    sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b
```

Both entries are required. No sorting, omission, duplicate, alternative
steward, semantic digest, or request/response digest is accepted in this
runtime-requirement field.

The loaded agent provider declares this requirement exactly once and publishes
one exact ADR-118 sidecar for the agent package. Missing, duplicate, stale,
in-process-handler-only, sidecar-mismatched, or unsupported declarations make
that provider ineligible without affecting its older profile contributions.
The host computes the separately named runtime-requirement digest from this
object; the object does not contain its own digest.

`disabled_zero_or_bound_exact_pair` is host-fixed. `disabled` selects no
Memory participant and resolves no Memory authority. `bound` selects one
ordinal-zero Recall and one ordinal-zero Observe provider owned by the same
exact plugin artifact and scope. Provider code, installed cardinality, registry
order, settings defaults, and sole availability cannot choose the mode or fill
one half of the pair.

### 4.2 Operation binding

`agent.run.sequential.binding.v1` contains exactly:

```text
schema_id, schema_version: 1, execution_profile, capability_name
host_generation_id
agent_provider_id, agent_provider_plugin_id
agent_manifest_digest, agent_runtime_artifact_revision
agent_contract_steward_plugin_id, agent_contract_id, agent_contract_digest
agent_runtime_sidecar_steward_plugin_id, agent_runtime_sidecar_contract_id,
  agent_runtime_sidecar_contract_digest
agent_worker_handler_facet_id: agent.run.worker_handler.sequential.v1
agent_settings_revision: bounded exact snapshot revision string | null
model_provider_id, model_provider_plugin_id, model_id
model_manifest_digest, model_runtime_artifact_revision
model_contract_steward_plugin_id, model_contract_id, model_contract_digest
model_runtime_sidecar_steward_plugin_id, model_runtime_sidecar_contract_id,
  model_runtime_sidecar_contract_digest
model_authority_scope_schema_id, model_authority_scope_digest
memory_mode: disabled | bound
memory_plugin_id, memory_scope_id, memory_scope_digest
memory_recall_provider_id, memory_recall_binding_digest
memory_recall_authority_scope_digest
memory_observe_provider_id, memory_observe_binding_digest
memory_observe_authority_scope_digest
memory_recipient_id, memory_downstream_flow_id
memory_policy_id, memory_limits_id
memory_recall_dependency_id, memory_observe_dependency_id
computer_binding: full closed computer.execute.binding.trusted_host.run_delegated.v1
computer_output_flow_id
runtime_requirement_digest
```

The fifteen Memory fields form one correlated nullable group. In
`memory_mode=disabled`, every field from `memory_plugin_id` through
`memory_observe_dependency_id` is present and null. In `memory_mode=bound`,
every field is non-null; the Recall and Observe providers are owned by the same
exact Memory plugin artifact and surface-selected `memory_scope_id`, their ids
may differ, and each is participant ordinal zero. Missing mode, a half-pair,
or any mode/field mismatch is invalid before Job creation.

Only in bound mode, the host authors the recipient, downstream flow,
persistence policy, bounded limits, Recall dependency, and Observe dependency
as the exact Section 2.1 literals. The Observe dependency additionally resolves
the selected Memory plugin's exact ADR-121 retention-inference dependency
through its current validated settings. Provider code, registry order, sole
availability, request content, and settings defaults cannot choose the mode or
any of these values.

The model provider plugin id must differ from the agent provider plugin id.
The selected model descriptor is an ADR-116 terminal leaf: it has no downstream
model requirement and is neither `composite_model` nor `delegated`. The exact
model and provider remain fixed for every model callback.

In bound mode, the exact ADR-121 package, sidecar, active-generation, vector-space, nested
model/embedding authority, recipient, downstream-flow, policy, limits, and
dependency evidence remains part of the referenced Memory bindings and is
revalidated at each existing disclosure/effect gate. The opaque
active-generation pin is never hashed, serialized, or placed in this binding.
The host computes `binding_digest` over this exact object.

Only bound-mode challenge preparation owns one exact noncopyable,
nonserializable process-local Memory preparation owner. Before it seals the
final agent binding, that owner performs each coordination's distinct ADR-121
exact one-read preflight and prepares exactly one Recall coordination and one
Observe coordination, including separate operation nonces, caller seals,
private-database capsules, and opaque active-generation pins. Neither preflight
nor pin may satisfy the other operation. The owner also seals one Observe
envelope over the exact original-input tuple defined in Section 8.2 with
`causal_exclusion_id=invocation_id`. No semantic input is disclosed during
preparation. Disabled mode creates no owner, reads no active generation,
resolves no provider option, prepares no coordination, and discloses nothing.

When present, the owner is challenge-affine, host-generation-affine, thread-affine, and
one-use. It is indexed only by private object identity beside the live
challenge coordinator; no owner reference, nonce, capsule, pin, observation
id, request, or content enters the challenge, binding, plan, commitment,
Core-managed database, Core event, inspection, or worker. The exact selected
Memory plugin may retain its opaque observation id as private idempotency
identity under ADR-121; Core cannot inspect it. Approval does not copy or claim
the owner. Consumption requires the same exact still-current owner before the
lifecycle transaction. The sole transaction/readback winner transfers that
same owner to the exact Run session; a second preflight or equal-digest
reconstruction is forbidden.

The private live-challenge registry arms process-local deadline revocation for
the exact registered owner from the challenge's sealed `expires_at`. Deadline
revocation and consumption serialize through the same exact
`(authority_scope, physical_resource_lock_id)` transition gate, then recheck
the exact profile, challenge id, registration generation, and current
timer-arm generation before changing custody. The deadline callback may run
on its daemon timer thread only to perform destructive, non-consuming,
non-disclosing revocation of the prepared
computer owner and, in bound mode, both prepared Memory coordinations. It may
not inspect, claim, consume, transfer, disclose, or reconstruct either Memory
coordination. Preflight, currentness inspection, consumption claim, and
post-readback transfer remain owner-thread-affine. Ordinary release,
revocation, and replacement cancel and detach the old timer; a callback that
lost the tuple gate to consumption or a successor is an exact no-op. Each
wake-up rechecks validated host UTC against the sealed deadline. No wake-up is
scheduled more than 30 seconds ahead; an early wake-up rearms with a fresh
timer-arm generation, bounding stale custody after a forward UTC step or host
suspend. An unavailable clock fails closed into destructive revocation. A
revocation failure makes the owner
nonclaimable and arms bounded-delay destructive retry; it never restores
authority or waits again for the original deadline.

In bound mode, missing, substituted, copied, wrong-thread, wrong-generation,
already-claimed, or stale ownership invalidates the challenge before Job creation. Before
lifecycle creation, preparation failure, expiry, replacement, approval denial,
drift invalidation, consumption loss, and every abandoned command path revoke
both prepared coordinations exactly once. After the sole consumption winner
transfers ownership, the Recall coordination is spent by its one call or
revoked by the first fatal or terminal path.

In bound mode, the Observe coordination instead survives every known success, failure, or
cancellation path, including known worker-launch failure, until Section 10
claims it once. After that one claim returns any known or Observe
`outcome_unknown` result, all remaining owner state is revoked and no retry is
possible. An agent `outcome_unknown` path never invokes Observe and revokes its
unspent coordination. Commit or readback uncertainty freezes and revokes what
the live owner can still prove without reacquiring a pin. Restart has no owner
and can neither consume the challenge nor invoke Recall or Observe.

`agent_settings_revision` is the exact current generic
`PluginSettingsSnapshot.revision`, or null when no document exists. The
process-local worker input contains the matching exact validated document, or
an empty document for null. A settings change before challenge consumption
rotates the binding; after consumption the sealed snapshot remains fixed for
that Run. Core transports the selected plugin's document but does not
interpret a key.

`computer_output_flow_id` is exactly:

```text
computer.output_to_agent_bound_model_and_local_operator.v1
```

This fixed host-authored identity declares the sole host-mediated destination
set for a validated computer response within the approved Run. It is
incorporated in the agent binding, Run authority scope, computer policy,
displayed plan, delegation scope, worker plan, and computer intent. It is
neither a bearer credential, an independent permission, nor a per-response
seal.

After successful T2 validation and strict readback, the host automatically
returns the exact bounded response once when the same callback owner and
worker remain live and unfrozen and the delegation remains non-revoked. A
cancellation CAS that wins before delivery still permits the known response
to terminalize its Move but suppresses the callback frame; no response is
delivered to a dead, substituted, or revoked worker. When delivery remains
eligible, the engine may use the response directly and may include
response-derived text in a later
`invoke_bound_model_inference` layout. That callback remains restricted to the
exact bound leaf model/provider/egress and its ordinary freshly revalidated
ADR-079 authority. No output-specific approval or grant occurs. The engine may
also include response-derived content in its transient final result to the
initiating local operator.

The host-mediated contract exposes no route to another model, provider, egress
target, Memory lane, durable content or artifact store, other plugin or agent,
or external message destination. It grants no secret-resolution or
secret-injection capability, but makes no claim that command output is
secret-free. Core performs no output content classification, redaction, or
taint tracking.

`agent.run.sequential.authority_scope.v1` contains exactly:

```text
schema_id, schema_version: 1
initiator: exact local-operator agent.run.initiator.v1
execution_profile
binding_digest
plan_commitment
computer_output_flow_id
authority_mode: direct_command
```

It is host-derived one-attempt authority, not a scoped plugin grant or bearer
token. Inclusion of `computer_output_flow_id` commits the operator-approved
Run-level destination set but is not independently sufficient authority. The
agent provider independently needs the exact leaf-model authority and, in
bound mode only, the exact Memory authorities. The computer delegation is the
only accepted computer authority form for this path.

### 4.3 Computer binding and policy

`computer.execute.binding.trusted_host.run_delegated.v1` contains exactly:

```text
schema_id, schema_version: 1, profile_id, capability_name
host_generation_id
provider_id, provider_plugin_id
activated_manifest_digest, runtime_artifact_revision
contract_steward_plugin_id, contract_id, contract_digest
runtime_sidecar_steward_plugin_id, runtime_sidecar_contract_id,
  runtime_sidecar_contract_digest
resource_reference, provider_resource_id
resource_descriptor_revision, resource_descriptor_digest
physical_resource_lock_id
platform_family, principal_class, principal_digest
trust_class, containment
policy_digest, limits_digest
```

The schema/profile/capability literals are the Section 2 identities;
`principal_class=current_user`, `trust_class=trusted_host`, and
`containment=none`. Every other field equals the same immutable mounted
resource seal used to derive the direct-supervised binding. The separately
computed binding digest is not a self-field.

It cannot reuse or reinterpret
`computer.execute.binding.trusted_host.v1`, whose profile is direct-
supervised. Host resource resolution must derive both profile bindings from
one immutable mounted resource seal. The exact provider callback and physical
resource identity remain common.

`computer.execute.limits.run_delegated.v1` contains exactly `schema_id`,
`schema_version=1`, the ADR-122 deadline, stdout, stderr, argument-count,
argument-byte, aggregate-argument-byte, command-line limit/unit, and
`concurrency=1` values copied without widening.

`computer.execute.policy.run_delegated.v1` contains exactly:

```text
schema_id, schema_version: 1, profile_id
actor_id: local.node.operator
allowed_origins: [local.cli, local.http]
risk_class: critical
trust_class: trusted_host
containment: none
principal_class: current_user
agent_worker_trust_class: trusted_local_plugin
agent_worker_containment: none
presenter_id, approval_method, warning_id
computer_output_flow_id
limits_digest
predicate_count
computer_allowance
delegation_lifetime_seconds
concurrency: 1
```

The policy and binding objects do not contain their own digest. Section 6
defines their exact immutable envelopes.

`presenter_id` and `approval_method` are one exact correlated pair from
Section 2.2. `local.cli` requires the CLI pair. `local.http` admits the Web
Shell pair, or the existing out-of-process CLI pair only when every predicate
is `run_delegated`; any `per_operation` predicate requires the Web pair.
Neither pair is provider-selectable.

## 5. Predicates, Preparation, And Human Consent

### 5.1 Predicate grammar

`computer.execute.predicate.run_delegated.v1` is one of two closed variants:

```text
exact_executable:
  schema_id, schema_version: 1
  predicate_ordinal
  approval_requirement: run_delegated | per_operation
  predicate_kind: exact_executable
  executable: exact absolute path

advertised_shell:
  schema_id, schema_version: 1
  predicate_ordinal
  approval_requirement: run_delegated | per_operation
  predicate_kind: advertised_shell
  shell_profile_id
  executable: exact absolute path
  executable_revision
  dialect_id
  arbitrary_shell_script: true
```

Each value is copied from trusted surface selection and, for the shell variant,
must exactly match one item in the sealed safe resource descriptor. The exact
absolute `executable` string is the admission key across both variants. No two
entries may share it; `predicate_ordinal`, `approval_requirement`, and shell
metadata do not distinguish an otherwise duplicate match. Consequently an
`exact_executable` path cannot equal an advertised-shell executable, and two
advertised-shell entries cannot share an executable. Entries appear once in
ascending contiguous `predicate_ordinal` order from 1 through the predicate
count. That same order is committed, displayed, and used for admission; no
hidden sorting or separate ordinal exists.

`approval_requirement` is selected by the trusted initiating surface and
sealed in the plan. Core does not infer it from command content, executable,
provider, or a risk classifier. Matching a predicate never weakens its
requirement.

There is no regex, glob, path prefix, basename, `PATH` lookup, normalization,
realpath claim, executable hash claim, provider callback, or arbitrary policy
expression. Request admission compares exact platform contract strings before
Move creation and again immediately before the computer T1 transaction. The
request cwd must exactly equal the one approved absolute cwd.

Predicates constrain only the request spelling admitted through this callback.
They do not contain the worker or payload, freeze executable bytes, constrain
filesystem access, or make cwd a sandbox.

### 5.2 Transport DTOs

#### Computer-delegation policy ceilings (2026-09-21)

The fixed policy target is capability `computer.execute`, authority profile
`computer.execute.policy.run_delegated.v1`. It is independent of the Agent plugin
and bounds computer-delegation authority, not Agent execution duration or strategy.
The generic Setting coordinate is `scope_type=capability_policy`,
`scope_id=computer.execute`, `key=run_delegated.v1`. Its closed value has exactly
`maximum_computer_allowance` and `maximum_delegation_lifetime_seconds`, both
positive exact integers. The 2026-09-22 amendment removes their artificial 16/3600
upper bounds. Current configured values, not an additional compiled constant,
provide the operational ceiling. Absent configuration has a null revision and
initial policy values 16/1800; an explicit larger policy remains a user decision.

Booleans, zero, negative values, fractions, non-finite values and lossy numeric
representations reject. The shared JSON/Web representation admits integers only
through 9,007,199,254,740,991 (`2^53 - 1`), which also fit SQLite signed integers;
this is an exact-encoding bound, not a substitute operational policy. Calculated
deadlines must fit the existing timestamp representation. Overflow or insufficient
presenter runway rejects before lifecycle creation or effect admission; values
are never truncated, rounded or clamped. A configured duration is not a promise
that existing presenter custody will remain available for it.

This relaxation applies only to host-owned policy values, explicit request
limits, challenge/plan/delegation records, operation allowance ordinals and
captured accepted-event v2/v3 numeric values. No published ADR-117 plugin package
bytes, schema identities, digests or fixed vectors are modified. Historical v1
accepted-event readback remains exactly 16/1800; old explicit accepted values,
grants, deadlines and meanings remain unchanged. Predicate count/ordinal bounds
and every other unrelated protocol limit stay exact.

Inspection and successful replacement snapshots include a required
`policy_schema` read-only projection from the policy owner's field definition.
It is a closed object schema with `type=object`, a plain-text `title` and
`description`, `properties`, `required`, and `additionalProperties=false`.
Each of the two properties contains exactly `type=integer`, plain-text `title`
and `description`, and `minimum=1`. There is no artificial `maximum`; exact numeric
representation is validated at every boundary independently of editable policy.
Both properties are required. The schema contains no default values, executable
content or permission-granting instructions. The
Shell uses the actual snapshot values rather than fabricating an editable draft
from metadata. The replacement body remains exactly `expected_revision` and
`policy`; caller-supplied schema or policy identity fields reject. Schema
projection adds no stored fact, mutation authority or admission mechanism.

Canonical `kernel.setting.set` events are truth; the current row must match the
latest event, including coordinate and value. Missing or inconsistent evidence
is unavailable, never absence. Replacement compares the canonical revision in
the same transaction as its new event and projection update. Read-only inspection
performs no migration, grant, preparation or dispatch. Local-operator authority
precedes mutation. This exact coordinate is reserved to its typed policy owner;
the generic Setting mutation API rejects it and cannot bypass canonical-revision
CAS, closed-value validation or admission serialization. An uncertain commit
requires inspection, never automatic retry.

Preparation and authority consumption reject any requested field above current
policy. A retained preparation or delegation whose sealed envelope exceeds a
current ceiling cannot admit a new computer operation; values are never silently
clamped or rewritten. Every computer T1 checks current policy using the same
transaction as approval consumption and permanent allowance reservation. Policy
replacement serializes with authority admission through those existing fences.
If tightening wins, admission rejects before new Move, reservation, intent or
provider effect; if admission wins, the already admitted effect retains its
settlement owner. Raising a ceiling does not enlarge a sealed request, grant,
allowance or deadline. Cancellation, revocation, settlement and uncertain-outcome
inspection remain available; no replay or rollback is implied.

Admission compares the unchanged requested envelope with current numeric policy,
not with the policy revision seen when it was prepared. A policy change or
change-back is not itself revocation: for example, after a ceiling changes from
4 to 2 and back to 4, an unchanged request for 3 can fit again only if all its
original lifecycle, expiry, consent and other authority requirements still hold.
This cannot revive a revoked, expired or terminalized request or replay an effect.
The Shell separately discards an unsubmitted draft review whose displayed policy
revision changed; that UI rule introduces no backend revision dependency.

Startup may atomically convert a validated legacy
`scope_type=app`, `scope_id=agentic_engine`, `key=run_defaults.v1` fact into this
policy and ADR-159's separate response-construction selection. Numeric legacy
values become exactly the two maximum values; its ordered response selection
retains null, empty, repetition and order. New canonical Setting events record
conversion; legacy events are not rewritten. Existing valid destination settings
win and are never overwritten by legacy values. Inconsistent source or destination
custody aborts conversion, without a partial destination update or read-time repair.
No conversion changes a historical accepted event, grant or public package.

#### Ordinary conversation captured limits and construction (ADR-147)

The ordinary conversation submission may include one `run_defaults` object
containing exactly `computer_allowance` and `delegation_lifetime_seconds`
(positive exact representable integers under current policy), and
`response_operators` (null or
an ordered list of at most 32 bounded provider identifiers). All fields are
required when the object is present; booleans and an explicit null object are
invalid. Explicit values must also fit current computer policy. New omission
captures the current policy's numeric envelope at acceptance, with no construction
selection, into accepted-event v2. It never silently applies the saved operator
selection. The Shell explicitly submits its displayed policy and selected
construction values. Malformed explicit values reject before input-content storage,
idempotency reservation or acceptance.
Null selects no construction; `[]` explicitly selects its mandatory gate and sink.
Order and repetition are preserved. The request value is captured for explicit
Send, not resolved from mutable settings during later execution. It confers no
grant or operator-reveal consent authority. Selected ordinary construction is
admitted only for trusted Web turns; local CLI selection rejects before content
storage, idempotency reservation or acceptance. ADR-125's separately selected
direct CLI operation remains unchanged.

An explicitly captured ordinary submission without construction appends
`kernel.conversation.turn.accepted` from `kernel.conversation.runtime` with
`schema_version=2`. The payload retains all current accepted-event identity,
selection, attachment and origin fields and adds exactly `run_limits`, an object
containing the two numeric fields above. It adds no `schema_id` or operator
selection. Historical accepted-event version 1 remains byte-shape compatible;
new ordinary sequential acceptance uses version 2 or 3, including omission.
Other lifecycle event versions do not change.

The owner-requested 2026-09-20 amendment admits a selected operator array through
`schema_version=3`. It retains every version-2 field, including the unchanged
two-field `run_limits`, and adds exactly top-level `response_operators`. That
array retains the explicit order and repetitions, including zero entries. A null
array is invalid in version 3; null construction retains version 2. No existing
accepted fact or projection is rewritten.

The idempotency digest includes `run_defaults` only when explicitly supplied;
legacy omission never inserts default-valued keys into the existing digest.
Idempotency reservation and lookup precede policy resolution for a new omitted
envelope: duplicate omission replays its original acceptance even after policy
changes, while a genuinely new request captures current policy. The same explicit
snapshot replays existing acceptance before new presenter preacceptance; changed
explicit values under the same key conflict. Setting revisions are neither Run
authority nor mutable references retained by a turn.

Execution reads the snapshot through the turn's exact accepted event id and
sequence, verifying event source/type, turn/conversation, profile and sealed
selection. A valid version-1 fact without `run_limits` yields only 16/1800 and no
construction. A version-2 fact requires the exact bounded two-field object and no
operator field. Version 3 additionally requires the bounded selected array.
Missing facts, wrong joins, unsupported versions and malformed snapshots fail
closed. No projection migration or historical backfill is required. Initial presenter
preacceptance, later presenter resolution, preparation and transactional turn
revalidation use the same captured lifetime and allowance. The presenter must
retain the existing strict challenge-expiry-plus-delegation runway. Changing
policy or selection never rewrites queued intent, prepared deadlines or an active
Run. Current computer policy nevertheless gates every new authority admission,
including retained preparations and historical v1 envelopes. Excessive authority
rejects; cancellation and settlement remain possible. Historical v1 readback alone
supplies fixed 16/1800, never the constructor of a new request.

This surrounds the unchanged current text-v4/contextual-v5 Agent packages and
preparation envelope. It changes no sole current-turn goal, Profile, model
package, provider callback, or computer-effect approval. Basic Inference and
private inner `model.infer` calls receive no ambient construction hook.

#### Ordinary conversation construction review (ADR-147, 2026-09-20)

Selected construction reuses ADR-124's evaluator and ADR-125's exact public-text
subject and operator package, required ordered local stages, empty stage
configuration, mandatory host gate and no-mediated-nested-effect rule. Its source,
port, display, gate, sink and disclosure identities are distinct from ADR-125's
CLI/HTTP operation and ADR-159's function-tool operation; neither existing host
role revision changes. The closed display contains exactly `schema_id`,
`schema_version=1`, `selection`, `stages`, `source_adapter_id`,
`construction_port_id`, `gate_id`, `sink_adapter_id`, `disclosure_schema_id`, and
`host_role_revision`. Its `schema_id` is
`agent.run.conversation.response_construction.v1`. Selection retains
`agent.run.sequential.response_construction_selection.v1`; stages retain the exact
ADR-125 stage shape, selected order and consecutive ordinals. Canonical display
bytes are bounded at 131,072.

The ordinary operation's source, port, gate, sink, disclosure, explicit profile
and authority use the roles below. Their shared `host_role_revision` is
`sha256:0fca7e1daf781ff5aa85da78033d3fba74172636b05dc5d6b2a1459fc72d3f87`,
derived as `sha256:` plus canonical-JSON SHA-256 of exactly:

```json
{
  "schema_version": 1,
  "roles": ["agent.run.conversation.conversation_disclosure.v1", "agent.run.conversation.conversation_response_gate.v1", "agent.run.conversation.conversation_response_sink.v1", "agent.run.conversation.response.before_conversation.v1", "agent.run.conversation.response_construction.explicit.v1", "agent.run.conversation.response_construction_authority.v1", "agent.run.conversation.response_source.v1"],
  "source": "first_live_successful_ordinary_sequential_turn_after_terminal_and_memory_readback",
  "operators": "explicit_required_local_public_text_0_to_32",
  "sink": "one_canonical_conversation_output_with_content_free_provenance",
  "failure": "withhold_without_fallback_retry_or_replay"
}
```

After ordinary Run preparation and before any source dispatch, Core resolves the
captured operator list to exact current routes and presents a content-free
construction review to the accepted turn's exact trusted Web presenter or its
authenticated rotation successor. The review binds the existing prepared Run-plan
commitment, turn, conversation destination and exact construction display. Its
expiry is no later than the underlying Run plan's expiry. The Shell displays the
operator identities, order, recipient disclosure and final destination; an
explicit one-use presenter signature authorizes only that construction custody.
Send still authorizes ordinary execution and approves no operator reveal. A
command bearer, saved default, enabled plugin, matching identifier or generic
effect grant cannot substitute for this review. Rejection, expiry, cancellation,
identity drift or unavailable presenter custody prevents source dispatch.

The review envelope has exactly `schema_id=conversation.turn.response_construction_review.v1`,
`schema_version=1`, `state` (`waiting`, `prepared`, or `finished`), `session_id`,
`turn_id`, and nullable `review`. A prepared review contains exactly:

```text
schema_id: conversation.turn.response_construction_plan.v1
schema_version: 1
turn_id, conversation_id, challenge_id
presenter_session_id, presenter_nonce
issued_at, expires_at
actor_id: local.node.operator
authority_scope, shell_origin
run_plan_commitment, construction_display
plan_commitment, fingerprint
```

The challenge is a fresh UUID and its nonce is fresh 32-byte base64url data.
The exact prepared Run selects the presenter, and its existing commitment supplies
`run_plan_commitment`. Timestamps are whole UTC seconds; expiry is the minimum of
five minutes after issue, the Run-plan expiry and the presenter expiry. The private
process key HMAC commits all preceding plan fields; `fingerprint` is its first
sixteen hexadecimal digits. Construction authority separately commits the entire
closed review, including its commitment, fingerprint and destination, with
canonical-JSON SHA-256 and a 262,144-byte bound. Neither digest is bearer authority.

The exact session/turn response-construction decision endpoint accepts only
`presenter_proof`, using the existing signed proof with `target_kind=run_plan`,
the fresh challenge as `target_id`, and this review's plan commitment. Successful
verification under the current-claim and active-presenter fence appends
`kernel.conversation.turn.response_construction_decided`. Its exact content-free
payload is `schema_id=conversation.turn.response_construction_decision.v1`,
`schema_version=1`, `turn_id`, `conversation_id`, `generation_id`, `challenge_id`,
`plan_commitment`, `run_plan_commitment`, and `decision` (`approve` or `deny`).
Approval requires both that canonical fact and the same live approved custody.
Review expiry bounds approval, not an already approved operation's later stages;
Run and authority validity still apply. An uncertain decision commit consumes the
live entry without replay, and reading the event never restores authority.

The host keeps reviewed custody process-local and joins it to that same prepared
Run and claimed turn. It cannot be transferred, reconstructed after restart, or
replayed by a duplicate submission. A browser refresh may reattach only to the
still-live exact host operation; it does not create approval or a new attempt.
Every operator reveal, gate and publication revalidates the sealed identities,
authority, runtime and current turn. Selected construction suppresses all provider
activity forwarding and raw response previews, including for an empty stack.

Only first live successful sequential output after terminal and Memory readback
becomes the immutable candidate. Required-operator failure, invalid output, denied
gate or lost custody withholds all candidate output and preserves Run truth.
There is no raw fallback, last-good release, automatic retry or reconstruction.
The sink alone publishes gated text through the existing atomic canonical
conversation-message/turn transaction with content-free construction provenance;
intermediate candidates and their commitments remain transient. Generated
artifacts retain their separate publication rules. Cancellation prevents later
publication, and uncertain publication remains `outcome_unknown` without replay.

`agent.run.prepare_request.sequential_trusted_host.v1` contains exactly:

```text
schema_id, schema_version: 1
agent_provider_id
model_provider_id
model_id
presenter_session_id: UUID | null
memory_mode: disabled | bound
memory_recall_provider_id: string | null
memory_observe_provider_id: string | null
memory_scope_id: string | null
resource_reference
computer_cwd
computer_predicates
computer_allowance
delegation_lifetime_seconds
request: exact agent.run.request.v1
```

That final request line is unchanged for the generic text-only profile. The
same prepare-envelope family is profile-correlated for the other exact
profiles: the generic contextual profile retains its unchanged generic
contextual request schema, while the current text-v4 and contextual-v5 profiles
require, respectively,
`agent.run.request.sequential_conversation.v2` and
`agent.run.request.sequential_conversation_contextual.v3`. The selected Agent
provider compatibility, execution profile, request shape, and later displayed
`request_schema_id` must identify one exact live row from Section 2.1; Core
performs no schema fallback, coercion, metadata stripping, or generic-profile
widening. Historical conversation-v1, tool-capable v2/v3, or contextual-v4
recognition never enters this preparation mapping and cannot produce a
challenge or invocation.

The three Memory selectors are present and all null in disabled mode, or all
non-null in bound mode. `local.cli` requires a null presenter session and
selects the CLI presenter. `local.http` selects the Web presenter with one exact
non-null request-bound session root, or may use null to select the out-of-process
CLI presenter only when every predicate is `run_delegated`. A non-null id must
resolve only to the already-authenticated session or its authenticated rotation
successor for the exact Shell Origin, actor, authority scope, and host
generation. The resolved binding's `expires_at` must be strictly later than
`challenge_expires_at + delegation_lifetime_seconds`, computed from the same
host UTC snapshot. Ordinary HTTP command-bearer
authority is checked independently and never selects or becomes part of the
presenter session. The field is mandatory even when null; the host never
chooses a most-recent or sole live session implicitly. It is a selector, not
approval or presenter-key material. Every other cross-product rejects before
resolution.

`agent.run.challenge_packet.sequential_trusted_host.v1` contains exactly:

```text
schema_id, schema_version: 1
challenge_id
challenge_token
safe_computer_resource_descriptor: exact ADR-122 descriptor
prepare_request: exact closed prepare request above
```

`agent.run.prepare_result.sequential_trusted_host.v1` contains exactly:

```text
schema_id, schema_version: 1
challenge_packet
plan
plan_commitment
fingerprint
```

The challenge token is sensitive, representation-redacted, and log-redacted.
The prepare result is its sole return. The exact challenge packet is used both
for trusted-presenter approval and Run invocation; there is no second
approval/start packet shape.

`agent.run.approval_decision.sequential_trusted_host.v1` contains exactly:

```text
schema_id, schema_version: 1
challenge_packet: exact closed challenge packet above
decision: approve | deny
presenter_proof: exact agent.run.web_shell_presenter_proof.v1 | null
```

The CLI path requires null proof and obtains the exact phrase through its
verified controlling terminal. The Web Shell path requires the non-null closed
proof and never accepts a phrase or Boolean. The path challenge id and packet
challenge id must match.

`agent.run.web_shell_presenter_proof.v1` contains exactly:

```text
schema_id, schema_version: 1
presenter_session_id
target_kind: run_plan | computer_operation
target_id
decision: approve | deny
target_commitment
fingerprint
actor_id, authority_scope
shell_origin
presenter_nonce
issued_at, expires_at
mac: hmac-sha256:<64 lowercase hexadecimal digits>
```

For `run_plan`, `target_id`, commitment, and fingerprint are the exact
challenge id, plan commitment, and plan fingerprint. For
`computer_operation`, they are the exact approval id, operation-approval plan
commitment, and its fingerprint. `mac` is HMAC-SHA-256 over the exact closed
object without `mac`, under the presenter's 32-byte session key and canonical
JSON protocol. Verification takes one host UTC whole-second `now` snapshot and
admits no clock skew. The exact inequality is:

```text
max(presenter_session.issued_at, target.issued_at)
  <= proof.issued_at
  <= now
  < proof.expires_at
  <= min(presenter_session.expires_at, target.expires_at)
```

The target timestamps are the challenge timestamps for `run_plan` and the
operation-approval-plan timestamps for `computer_operation`. Equality at
expiry is expired. Every value is verified and the target nonce is consumed
exactly once with the corresponding approval CAS; a timestamp violation
leaves state unchanged.

`agent.run.approval_decision_result.v1` contains exactly `schema_id`,
`schema_version=1`, `challenge_id`, and
`state=approved|denied|expired|already_decided|unavailable|outcome_unknown`.
`approved|denied|expired|already_decided` require a strictly read canonical
challenge in the corresponding current/terminal state. `unavailable` means the
bounded read or presenter proof could not be validated without mutation;
`outcome_unknown` means the nonce-consuming challenge CAS or its readback may
have committed. No result contains a token, plan, proof, lifecycle, or
authority.

`agent.run.cancel_request.sequential_trusted_host.v1` contains exactly
`schema_id`, `schema_version=1`, `job_id`, `run_id`, and positive
`expected_delegation_revision`. The path Job id and body Job id must match.

### 5.3 Displayed plan

`agent.run.plan.sequential_trusted_host.v1` contains exactly:

```text
schema_id, schema_version: 1, execution_profile
challenge_id, invocation_id
host_generation_id
command_name, command_origin, actor_id, authority_scope
presenter_id, approval_method, warning_id, presenter_nonce
presenter_session_id: UUID | null
agent_worker_trust_class: trusted_local_plugin
agent_worker_containment: none
agent_provider_id, agent_provider_plugin_id, agent_runtime_artifact_revision
model_provider_id, model_provider_plugin_id, model_id
model_provider_class, model_data_egress_class
memory_mode: disabled | bound
memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id,
  memory_scope_id: each string | null
resource_reference, resource_descriptor_digest, principal_class: current_user
computer_cwd, computer_predicates
computer_allowance, delegation_lifetime_seconds, concurrency
agent_binding_digest, computer_binding_digest, policy_digest, limits_digest
computer_output_flow_id
issued_at, challenge_expires_at
request_schema_id
request: exact profile-correlated request schema from Section 2.1
```

The four displayed Memory identities are present and all null exactly in
disabled mode, and all non-null exactly in bound mode.
`request_schema_id` is `agent.run.request.v1` for the generic text-only
profile, the unchanged generic contextual request-schema identity for its
generic contextual profile, or the exact conversation request-schema identity
in the selected ADR-147 row. The committed request must validate against that
exact schema and no other.
`presenter_session_id` is null for the CLI presenter and is the exact current
session id selected in the prepare request for the Web presenter.
For each Run challenge and each later operation approval, the host generates a
fresh 32-byte CSPRNG `presenter_nonce` and encodes it once as canonical
unpadded RFC 4648 base64url: exactly 43 ASCII characters matching
`[A-Za-z0-9_-]`, with decode/re-encode equality. A nonce is unique to its
target in the host generation, is copied unchanged into every target record,
packet, and proof, and is consumed at most once by the approval CAS. It is
binding material, not authority or a secret.

Private computer provider/plugin, principal, physical-lock, and runtime
sidecar identities remain inside the binding digest rather than the displayed
safe plan. Authenticated later operation inspection may expose them.

The warning identity means exactly this ASCII text:

```text
WARNING: This agent Run may choose and execute future host-mediated commands. A predicate marked run_delegated permits matching commands without asking again; a predicate marked per_operation requires exact command approval before execution. Commands run as the displayed current-user principal on this trusted host with no isolation. One allowed shell command can read, change, or delete files, use the network, launch persistent descendants, or have effects far larger than the finite allowance. The selected agent plugin is trusted same-user code and is not sandboxed; it can access files, networks, credentials, and processes directly outside these callbacks, predicates, and allowance. The working directory, expiry, cancellation, allowance, and approval are not containment or rollback. Command output may contain sensitive data. Every bounded validated computer response is returned automatically to the selected agent without another approval while the exact callback remains live and the Run has not been revoked; cancellation can suppress delivery after recording the known outcome. The agent may send any delivered output to the displayed model and egress target or include it in the transient result returned to the local operator. Core does not inspect, classify, or redact that content. In bound Memory mode, the displayed Memory plugin receives the original input and may retain it under its sealed policy after a known terminal outcome; disabled mode binds and invokes no Memory. Review every field before approving.
```

Both trusted presenters reuse ADR-122's exact ASCII-only scalar renderer. Each
displays the warning; every goal block; agent, model, egress, and Memory mode;
the Memory identities only when bound; safe computer descriptor facts; agent-
worker trust/containment; automatic computer-result destinations; cwd; every
indexed predicate and its approval requirement; allowance; and delegation
lifetime as separate fields, never one shell command string. Disabled mode is
rendered explicitly as `Memory: disabled`.

The CLI presenter reads exactly:

```text
run <fingerprint>
```

There is no `--yes`, stdin pipe, redirected terminal, environment approval,
prefix match, case folding, or whitespace normalization. Interactive packet
entry disables terminal echo, restores it on every exit path, and never places
the token in argv or shell history. Only the exact approval phrase is echoed
normally.

The Web Shell presenter is host-owned top-level Shell chrome, never plugin UI.
For one trusted Shell launch, the host composition root creates a second
32-byte, canonical 43-character, five-minute, memory-only presenter handoff
code. It is distinct from ADR-042's command-token handoff and is carried in
the same host-authored launch URL fragment under a separate field. A fragment
is not sent in an HTTP request. Trusted Shell code reads both codes, clears the
fragment immediately with history replacement, redeems ADR-042 command
authority, then submits the presenter code only to
`POST /api/v1/shell/presenter-sessions`.

Both the presenter handoff code and later `presenter_session_key` encode their
32 CSPRNG bytes once as canonical unpadded RFC 4648 base64url: exactly 43 ASCII
characters matching `[A-Za-z0-9_-]`. Server decoding is strict and requires
exactly 32 bytes plus decode/re-encode equality. The Shell treats the handoff
code as opaque; only the session key is decoded into WebCrypto key material.

The presenter code never appears in an HTTP request URL, cookie, plugin bridge,
durable row, log, build configuration, or generic API response. Exact Shell
Origin plus that one-use code and the already-redeemed command bearer are all
required; the bearer remains insufficient.

The host atomically consumes the bootstrap token and returns one no-store
`agent.run.web_shell_presenter_session.v1` containing exactly `schema_id`,
`schema_version=1`, `presenter_session_id`,
`presenter_session_key` as one fresh canonical 43-character key,
`shell_origin`, `actor_id`, `authority_scope`, `issued_at`, and `expires_at`.
The server retains the decoded 32-byte key only in memory and binds it to the
exact host generation. The trusted Shell immediately imports
`presenter_session_key` as non-extractable WebCrypto material and discards its
text representation. Session lifetime is exactly eight hours or the remaining
host generation, whichever is shorter; generation loss invalidates it. Prepare
keeps the exact request-selected presenter id as its root selector, resolves
only that live session or its authenticated rotation successor, and rejects
unless the resolved binding's `expires_at` is strictly later than
`challenge_expires_at + delegation_lifetime_seconds` under the same host UTC
snapshot. Browser reload loses that presenter key and cannot recover that exact
session; the separate reattachment exchange below may rotate it into one new
session without recovering the old key or extending the original expiry.

After that bootstrap, trusted Shell code may make one bearer-authenticated,
exact-Origin registration at `POST /api/v1/shell/session-reattachments`. Its
closed `shell.session_reattachment_registration.v1` body contains exactly
`schema_id`, `schema_version=1`, and the live `presenter_session_id`. The host
returns one no-store `shell.session_reattachment.v1` containing exactly
`schema_id`, `schema_version=1`, `reattachment_id`, a fresh canonical
43-character `reattachment_key`, `shell_origin`, `issued_at`, and `expires_at`.
The Shell imports the key immediately as a non-extractable HMAC `CryptoKey`
and stores only that key plus the selector and timestamps in Origin-scoped
IndexedDB. The raw key text, command bearer, and presenter key are never
persisted.

On reload, trusted Shell code constructs
`shell.session_reattachment_proof.v1` with exactly `schema_id`,
`schema_version=1`, `reattachment_id`, `shell_origin`, one fresh canonical
43-character nonce, canonical `issued_at`, `expires_at` exactly 30 seconds
later, and `mac`. The MAC is `hmac-sha256:` plus lowercase hex HMAC-SHA-256
over the canonical object without `mac`. Core requires the configured exact
Origin and same live generation, verifies time and MAC before mutation, and
atomically consumes the record. Success creates a fresh presenter session and
returns `shell.session_reattachment_result.v1` with the ordinary bearer scheme
and token, the exact nested presenter-session object, and fresh nested
reattachment material. The replacement record and key rotate on every success;
replay or uncertainty never retries. This exchange is not a session list,
general refresh token, permission, approval, Run mutation, or durable Core
session.

The fresh presenter session retires the superseded presenter session and keeps
the superseded session's exact original `issued_at` and `expires_at`. Rotation
therefore changes key and session identity without extending the absolute
eight-hour presenter lifetime.

This parallel handoff reuses ADR-042's trusted-launch mechanics but does not
change its command-bearer handoff or response. Neither HTTP prepare nor
possession of a command bearer can request, recover, or substitute presenter
material.

Plugin surfaces must be sandboxed or capability-bridged into a different
security principal/realm; a Web Component or ordinary same-realm JavaScript
boundary is insufficient. Plugin UI receives no command bearer, presenter
session/key/proof, challenge token or packet, approval decision command, or
approval RPC. It may only request that the host Shell open its own trusted
approval surface.

After rendering the exact escaped plan, a genuine trusted user activation on
Approve or Deny causes the Shell to construct and HMAC the exact Section 5.2
presenter-proof object under that non-extractable key. The approval route
verifies the in-memory session key, exact Origin, actor/scope, target,
commitment, fingerprint, decision, nonce, timestamps, and MAC, then consumes
the target nonce in the same approval CAS. The proof is never persisted or
logged.

The command bearer alone, raw `approved`, `confirmed`, or equivalent fields, a
browser Boolean, synthetic plugin message, or replay cannot approve. Proof
possession never starts the Run or grants computer authority.

### 5.4 Challenge state

`agent.run.supervised_challenge.sequential_trusted_host.v1` contains exactly:

```text
schema_id, schema_version: 1, challenge_id, invocation_id, execution_profile
state: prepared | approved | consumed | expired | invalidated
actor_id, command_name, command_origin, authority_scope
presenter_id, approval_method, warning_id, presenter_nonce
presenter_session_id: UUID | null
host_generation_id
agent_provider_id, agent_provider_plugin_id, agent_runtime_artifact_revision
model_provider_id, model_provider_plugin_id, model_id
model_provider_class, model_data_egress_class
memory_mode: disabled | bound
memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id,
  memory_scope_id: each string | null
resource_reference, resource_descriptor_digest, principal_class
agent_binding_digest, computer_binding_digest
physical_resource_lock_id
policy_digest, limits_digest, predicate_count
computer_output_flow_id, concurrency
plan_commitment, fingerprint, request_schema_id
computer_allowance, delegation_lifetime_seconds
issued_at, expires_at, state_changed_at
approved_at, consumed_at
job_id, run_id, delegation_id, invalidation_code
```

The challenge repeats the plan's exact correlated Memory mode and nullable
identity group, presenter nonce, and presenter-session nullability. A mismatch
is invalid.

The final six fields are nullable with state-dependent grammar. `prepared` has
all null. `approved` has only `approved_at`. `consumed` has `approved_at`,
`consumed_at`, `job_id`, `run_id`, and `delegation_id`.
`expired` has `invalidation_code=expired`, no delegation, and no Job or Run;
it may retain `approved_at`. `invalidated` has exactly one non-`expired` code
from the list below, no delegation, and no Job or Run; it may retain
`approved_at`.

Allowed transitions are:

```text
prepared -> approved -> consumed
prepared -> expired | invalidated
approved -> expired | invalidated
```

Terminal states never revive. Invalidation codes are exactly:

```text
expired
generation_changed
agent_binding_changed
computer_binding_changed
policy_changed
limits_changed
predicate_changed
presenter_denied
replaced
memory_owner_unavailable
```

Preparation performs the same bounded active-count, tuple replacement,
expiry, and authoritative shared physical-resource quarantine checks as the
direct-supervised challenge, but uses this distinct schema and plan. It creates
one host-generated `invocation_id` but no Job, Run, Move, delegation, provider
effect, worker, import, or event.

In bound mode, the Memory owner from Section 4.2 is created and fully prepared
before the challenge row commits. Disabled mode creates no owner. The complete
canonical packet, plan envelope, prepare result, applicable HTTP response
wrapper, and complete future approval-decision DTO with the maximum valid proof
for the selected presenter are size-validated against their distinct Section 3
ceilings before that commit. Thus no returned challenge can be too large for
its approval route. Oversize revokes any owner and creates no challenge. The
application coordinator marshals every owner preflight, inspection, claim,
consumption, and transfer operation to its exact owning thread; an HTTP
request thread never becomes that owner. The destructive deadline-revocation
callback defined in Section 4.2 is the sole cross-thread exception and cannot
be used to inspect, consume, transfer, or disclose owner state. If challenge
persistence or strict readback fails, any owner is revoked and no challenge is
returned.

Approval verifies the exact token-keyed plan, durable snapshot, and the exact
origin-correlated trusted presenter ceremony. The presenter reconstructs the
exact plan only from the durable content-free challenge row plus the challenge
packet: the packet supplies transient request/cwd/predicates and the exact safe
descriptor, while the row supplies every resolved safe plan field. The
descriptor must recompute to the row's digest and match the packet resource;
every duplicated selector must be value-equal. A presenter never mounts or
live-resolves another process's runtime, owner, or generation.

CLI additionally verifies the controlling terminal and exact phrase. Web
additionally verifies the command authority, exact Shell origin, live
presenter session, one-use proof binding and expiry. A malformed, MAC-bad,
unidentified, mismatched, unavailable-presenter, or proof-bad packet leaves
state unchanged. Exact Deny, a wrong CLI phrase, or a valid proof bound to
`decision=deny` invalidates with `presenter_denied`. Only exact approval
compare-and-swaps `prepared -> approved`; it does not consume the challenge,
create a lifecycle, or launch a worker.

ADR-147's ordinary-conversation exception and ADR-159's 2026-09-14
no-additional-effect initiation amendment permit the existing internal implicit
transition only for their closed already accepted Shell-turn cases. ADR-159
limits that exception to its original undelegated, unconstructed variant with
per-operation computer and function-tool approval. It grants no additional
effect consent, creates no remembered consent and retains every one-use
consumption/private-owner fence. Direct CLI/HTTP initial endpoints keep the
explicit ceremony above; no deadline or uncertain attempt is renewed.

Consumption is the one challenge-affine launch claim. Exactly one transaction
may change `approved -> consumed`, create and start the Job and Run with
host-generated ids, create the delegation, and store those ids on the
challenge. No worker may be created before strict readback of that transaction,
and a consumed challenge can never launch another worker. Bound mode requires
the same live Memory owner to be claimed immediately before this transaction
and transferred to the Run session only after strict readback;
`memory_owner_unavailable` invalidates before the transaction. Disabled mode
requires no owner and may never use that invalidation code.

## 6. Canonical Digests And Plan Commitment

Every content-free digest is domain-separated
`branespace.canonical_json.v1`, SHA-256, and `sha256:` lowercase hexadecimal.
The exact envelopes are:

```text
agent runtime requirement:
  canonical_json_protocol, digest_protocol:
    agent.run.sequential.runtime_requirement_digest.v1
  runtime_requirement: exact closed runtime requirement

agent binding:
  canonical_json_protocol, digest_protocol:
    agent.run.sequential.binding_digest.v1
  binding: exact closed agent binding

agent authority:
  canonical_json_protocol, digest_protocol:
    agent.run.sequential.authority_scope_digest.v1
  authority_scope: exact closed agent authority scope

computer binding:
  canonical_json_protocol, digest_protocol:
    computer.execute.binding_digest.run_delegated.v1
  binding: exact closed computer binding

computer limits:
  canonical_json_protocol, digest_protocol:
    computer.execute.limits_digest.run_delegated.v1
  limits: exact closed limits

computer policy:
  canonical_json_protocol, digest_protocol:
    computer.execute.policy_digest.run_delegated.v1
  policy: exact closed policy

delegation scope:
  canonical_json_protocol, digest_protocol:
    computer.execute.run_delegation_scope_digest.v1
  delegation_scope: exact closed immutable delegation scope

HTTP start:
  canonical_json_protocol, digest_protocol:
    agent.run.http_start_request_digest.sequential.v1
  start_request: exact closed content-free start input below

HTTP cancel:
  canonical_json_protocol, digest_protocol:
    agent.run.http_cancel_request_digest.sequential.v1
  cancel_request: exact closed content-free cancel input below
```

No listed closed object contains its own digest. The HTTP start input contains
exactly `command_origin=local.http`, `authority_scope`, `challenge_id`,
`invocation_id`, `execution_profile`, `binding_digest`, and
`plan_commitment`. The HTTP cancel input contains exactly
`command_origin=local.http`, `authority_scope`, `job_id`, `run_id`,
`delegation_id`, and `expected_delegation_revision`. An Idempotency-Key is part
of registry lookup scope and never of either digest.

The plan envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol: agent.run.plan_commitment.hmac_sha256.v1
plan: exact closed agent.run.plan.sequential_trusted_host.v1
```

The commitment algorithm is:

1. Generate exactly 32 CSPRNG bytes.
2. Encode them once as canonical unpadded RFC 4648 base64url, exactly 43 ASCII
   characters matching `[A-Za-z0-9_-]`.
3. Canonically encode the closed plan envelope.
4. HMAC-SHA-256 the canonical bytes with the decoded token bytes as key.
5. Encode `hmac-sha256:` followed by 64 lowercase hexadecimal digits.
6. Use the first 16 hexadecimal digits as the display fingerprint.

Every later admitted computer operation uses the same still-live token bytes
to commit its exact request. The operation-request envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol:
  computer.execute.operation_request_commitment.hmac_sha256.v1
operation_request:
  schema_id: computer.execute.operation_request_commitment_input.v1
  operation_id
  delegation_id
  allowance_ordinal
  request: exact closed computer.execute.request.trusted_host.v1
```

The operation-approval-plan envelope contains exactly:

```text
canonical_json_protocol: branespace.canonical_json.v1
digest_protocol:
  agent.run.computer_operation_approval_commitment.hmac_sha256.v1
operation_approval_plan:
  exact closed agent.run.computer_operation_approval_plan.v1
```

Both operation envelopes use the same HMAC and representation rules as the
Run-plan commitment. The parent computes the operation-request commitment
before T0. For a `per_operation` predicate it then computes the approval-plan
commitment over the exact transient plan before inserting the prepared
approval; for `run_delegated` there is no approval plan or third commitment.
The request commitment is persisted in the intent, terminal, operation
projection, and inspection. The approval-plan commitment is persisted only in
the content-free operation-approval record. The token remains only in the
exact live parent session until terminal cleanup; it never enters the worker
or a provider. A fresh process cannot admit another operation.

Strict token decoding requires the URL-safe alphabet, exactly 32 decoded bytes,
and decode/re-encode equality. MAC comparison uses constant-time bytes.

The token, token hash, raw request, goal, executable, arguments, cwd,
predicates, Memory text, output, and ordinary low-entropy content hash never
enter Core-managed SQLite/state, Core events, traces, idempotency, inspection,
diagnostics, URLs, process arguments, or logs through this profile. ADR-121's
plugin-owned private Memory database remains governed separately. Only the
Run-plan and operation-request commitments, plus the
operation-approval-plan commitment when applicable, are durable token-keyed
HMACs. None is authority without the exact challenge, approval, binding, live
sealed plan, and atomic admission.

### Fixed controlling-TTY vector

This vector uses token bytes `00` through `1f`. Their canonical token is:

```text
AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8
```

The exact canonical plan bytes are:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.plan_commitment.hmac_sha256.v1","plan":{"actor_id":"local.node.operator","agent_binding_digest":"sha256:3333333333333333333333333333333333333333333333333333333333333333","agent_provider_id":"agent.example","agent_provider_plugin_id":"plugin.agent.example","agent_runtime_artifact_revision":"sha256:1111111111111111111111111111111111111111111111111111111111111111","agent_worker_containment":"none","agent_worker_trust_class":"trusted_local_plugin","approval_method":"agent.run.approval.controlling_tty_exact_phrase.v1","authority_scope":"app_home:/tmp/brane","challenge_expires_at":"2026-07-26T12:05:00Z","challenge_id":"00000000-0000-4000-8000-000000000001","command_name":"kernel.agent_runs.invoke","command_origin":"local.cli","computer_allowance":2,"computer_binding_digest":"sha256:4444444444444444444444444444444444444444444444444444444444444444","computer_cwd":"/tmp","computer_output_flow_id":"computer.output_to_agent_bound_model_and_local_operator.v1","computer_predicates":[{"approval_requirement":"run_delegated","executable":"/bin/printf","predicate_kind":"exact_executable","predicate_ordinal":1,"schema_id":"computer.execute.predicate.run_delegated.v1","schema_version":1}],"concurrency":1,"delegation_lifetime_seconds":600,"execution_profile":"agent.run.sequential.trusted_host.v1","host_generation_id":"00000000-0000-4000-8000-000000000004","invocation_id":"00000000-0000-4000-8000-000000000002","issued_at":"2026-07-26T12:00:00Z","limits_digest":"sha256:6666666666666666666666666666666666666666666666666666666666666666","memory_mode":"bound","memory_observe_provider_id":"memory.observe.example","memory_plugin_id":"plugin.memory.example","memory_recall_provider_id":"memory.recall.example","memory_scope_id":"memory.scope.example","model_data_egress_class":"external_provider","model_id":"example-model","model_provider_class":"cloud_api","model_provider_id":"model.example","model_provider_plugin_id":"plugin.model.example","policy_digest":"sha256:5555555555555555555555555555555555555555555555555555555555555555","presenter_id":"agent.run.presenter.local_cli_controlling_tty.v1","presenter_nonce":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","presenter_session_id":null,"principal_class":"current_user","request":{"goal":[{"text":"vector","type":"text"}],"schema_version":1},"request_schema_id":"agent.run.request.v1","resource_descriptor_digest":"sha256:2222222222222222222222222222222222222222222222222222222222222222","resource_reference":"00000000-0000-4000-8000-000000000005","schema_id":"agent.run.plan.sequential_trusted_host.v1","schema_version":1,"warning_id":"agent.run.warning.trusted_host_delegation.v1"}}
```

The exact result and presenter phrase are:

```text
plan commitment  hmac-sha256:785152fd64bebc85c713c969a339f95c64dda4d946df8c5a68b714b7c6edb367
fingerprint      785152fd64bebc85
approval phrase  run 785152fd64bebc85
```

This is a direct `local.cli` presenter vector. The repeated fixture digests
and identities are vector inputs, not claims about a mounted provider or real
binding. The vector does not authorize HTTP self-approval.

### Fixed per-operation request vector

Using the same token bytes, the exact canonical operation-request bytes are:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"computer.execute.operation_request_commitment.hmac_sha256.v1","operation_request":{"allowance_ordinal":1,"delegation_id":"00000000-0000-4000-8000-000000000011","operation_id":"00000000-0000-4000-8000-000000000010","request":{"arguments":["%s","hello"],"cwd":"/tmp","executable":"/bin/printf","schema_version":1},"schema_id":"computer.execute.operation_request_commitment_input.v1"}}
```

The exact commitment is:

```text
hmac-sha256:df190e330bdad63d8db1585bc4eb8927de01793d848e9c06e92f399d608dea2c
```

### Fixed per-operation approval-plan vector

Using the same token bytes and request commitment algorithm, this is an
independent Web-presented fixture. The exact canonical
operation-approval-plan bytes are:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"agent.run.computer_operation_approval_commitment.hmac_sha256.v1","operation_approval_plan":{"approval_id":"00000000-0000-4000-8000-000000000012","approval_requirement":"per_operation","callback_ordinal":1,"computer_output_flow_id":"computer.output_to_agent_bound_model_and_local_operator.v1","delegation_id":"00000000-0000-4000-8000-000000000011","expected_delegation_revision":1,"expires_at":"2026-07-26T12:02:00Z","invocation_id":"00000000-0000-4000-8000-000000000015","issued_at":"2026-07-26T12:01:00Z","job_id":"00000000-0000-4000-8000-000000000020","operation_id":"00000000-0000-4000-8000-000000000010","operation_request_commitment":"hmac-sha256:df190e330bdad63d8db1585bc4eb8927de01793d848e9c06e92f399d608dea2c","predicate_ordinal":1,"presenter_nonce":"ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8","presenter_session_id":"00000000-0000-4000-8000-000000000014","principal_class":"current_user","prospective_allowance_ordinal":1,"request":{"arguments":["%s","hello"],"cwd":"/tmp","executable":"/bin/printf","schema_version":1},"resource_reference":"00000000-0000-4000-8000-000000000005","run_id":"00000000-0000-4000-8000-000000000021","schema_id":"agent.run.computer_operation_approval_plan.v1","schema_version":1,"worker_generation_id":"00000000-0000-4000-8000-000000000013"}}
```

The exact commitment and fingerprint are:

```text
approval-plan commitment  hmac-sha256:44d7a34603ab9fb4e824a9bde4b5051e0238a2e56526f0272199b07df623d509
fingerprint               44d7a34603ab9fb4
```

## 7. Run Delegation

`computer.execute.run_delegation_scope.v1` contains exactly:

```text
schema_id, schema_version: 1, delegation_id
actor_id, command_origin, authority_scope
challenge_id, invocation_id, job_id, run_id
execution_profile, agent_binding_digest, computer_binding_digest
physical_resource_lock_id, principal_digest
policy_digest, limits_digest, predicate_count
plan_commitment
computer_output_flow_id
allowance_total
concurrency: 1
issued_at, approved_at, consumed_at, expires_at
```

It is immutable and contains no cwd, executable, argument, predicate body,
token, or ordinary content digest. Its separately computed
`delegation_scope_digest` remains stable for the delegation's lifetime.

`computer.execute.run_delegation.v1` contains exactly:

```text
schema_id, schema_version: 1
scope: exact computer.execute.run_delegation_scope.v1
delegation_scope_digest
state: active | exhausted | expired | revoked | closed | quarantined
revision
allowance_reserved
next_allowance_ordinal
active_operation_id: UUID | null
state_changed_at
terminal_at: timestamp | null
terminal_reason:
  run_completed | run_failed | run_cancelled |
  computer_outcome_unknown | null
```

`revision` and `next_allowance_ordinal` are positive CAS-controlled integers;
`allowance_reserved` is nonnegative. Every successful mutation of this record
increments `revision` by exactly one and replaces `state_changed_at`; a
predicate-only Memory/model admission read does neither. At creation, state is
`active`, revision is 1, reserved is 0, next ordinal is 1, no operation is
active, both terminal fields are null, and `expires_at` in the scope equals
`consumed_at + delegation_lifetime_seconds`.

For `active`, reserved is less than total. For `exhausted`, reserved equals
total. `expired` is reachable only from `active`, so its reserved count remains
less than total. `active_operation_id` may be non-null only in
`active`, `exhausted`, `expired`, `revoked`, or `quarantined`; `closed`
requires null. Both terminal fields are null outside `closed` and
`quarantined`; both are non-null in those two states. `closed` permits only
the three `run_*` reasons; `quarantined` requires
`computer_outcome_unknown` and retains the uncertain operation id.

Every operation reservation and revocation locks or compare-and-swaps the same
row revision. One successful computer T1:

- requires `active`, unexpired, no active operation, and reserved less than
  total;
- assigns `next_allowance_ordinal`;
- increments reserved and next ordinal;
- records the operation id;
- increments revision; and
- changes state to `exhausted` when the reservation consumes the final
  allowance.

An ordinal is never refunded, including after launch failure, cancellation,
deadline, provider failure, invalid response, IPC loss, or uncertainty.
`exhausted` blocks new reservations but permits the active operation to reach a
known terminal. Its active operation is then cleared without making the state
active again; clearing it increments the revision exactly once.

At access, host UTC `now >= expires_at` changes an `active` delegation to
`expired` and increments the revision exactly once. Expiry is admission-only
and does not claim automatic cancellation of an already reserved operation. A
clock value earlier than
`consumed_at` or the prior `state_changed_at`, or inability to establish
ordered time, fails closed before admission and is treated as unavailable; it
cannot extend authority.

Revocation that wins the row CAS changes `active`, `exhausted`, or `expired`
to `revoked`, blocks later reservations, freezes the agent callback scope, and
initiates best-effort cancellation of an active provider operation plus worker
termination. This transition increments the revision exactly once. A
reservation that wins first remains consumed. Revocation never rolls back
known effects. A known terminal for an already-active operation clears
`active_operation_id`, increments the revision once, and preserves
`exhausted`, `expired`, or `revoked`; only aggregate terminalization then
closes it.

Known successful Run terminalization changes `active`, `exhausted`, or
`expired` with no active operation to `closed/run_completed`. `revoked` can
never complete successfully. Known Run failure or cancellation closes any
eligible non-quarantined state with the matching reason once its active
operation, if any, has a known terminal: failure admits only
`active|exhausted|expired`, while cancellation admits only `revoked`.
Computer outcome uncertainty changes any
nonterminal state to `quarantined` and preserves the operation and
physical-lock references. Each close or quarantine transition increments the
revision once and sets `terminal_at=state_changed_at`. No transition leaves
`closed` or `quarantined`.

Every CAS names the expected prior revision and exact prior state. CAS loss
causes a fresh metadata-only classification; it never blindly retries a
provider effect. Aggregate success, failure closure, cancellation closure,
expiry, revocation, active-operation clear, and quarantine all use this one
revision discipline.

The delegation is durable host state, not a bearer. Its stable scope digest,
current revision, state, counters, and id are visible only through
authenticated metadata inspection and provider-external facts. Exact cwd and
predicates remain in the live token-keyed plan and worker planning projection;
restart never reconstructs them. The engine receives their approved transient
values, total allowance and expiry, and each callback's updated remaining
allowance.

## 8. Worker And Provider Session

### 8.1 Profile-specific registration gate

Runtime registration contributes:

```text
declare_agent_run_worker_handler(
    provider_id,
    execution_profile,
    staged_module_name,
    handler_name,
)
```

This single declaration atomically materializes both the exact host-fixed
`agent.run.sequential.runtime_requirement.v1` contribution from Section 4.1
and the `agent.run.worker_handler.sequential.v1` facet. The plugin supplies no
runtime-requirement field. It must first have registered exactly one matching
`agent.run` provider descriptor, and it may make this combined declaration
exactly once for that provider/profile. There is no separate requirement
declaration and no ordinary in-process provider-handler registration for this
profile.

The combined declaration materializes one process-local closed descriptor with
exactly:

```text
schema_id: agent.run.worker_handler.sequential.v1
schema_version: 1
provider_id
provider_plugin_id: declaring plugin
execution_profile: agent.run.sequential.trusted_host.v1
staged_module_name
handler_name
```

The execution-profile literal above is exact for the generic text-only facet.
A provider may separately declare a facet for either ADR-147 conversation
profile, in which case the field is exactly the corresponding conversation
execution-profile identity from Section 2.1. One facet and ADR-118 sidecar
claim one exact contract only; compatibility with a generic profile never
implies compatibility with a conversation profile or the other direction.

The host-fixed facet id appears in the runtime requirement, final binding, and
handshake. The remaining descriptor fields are revalidated against the exact
activated artifact but remain in the private launch recipe; they are not
durable or displayed.

The declaring registration code remains trusted ADR-016 plugin code. The
named dynamic handler module and function are not imported or invoked in the
parent. They must resolve inside the exact ADR-118 staged artifact, and no
ordinary in-process handler may satisfy readiness for this profile.

The named handler is one plain synchronous function with exactly two
parameters total, named `(request, context)`. Both are positional-only or
positional-or-keyword and have no defaults. Keyword-only parameters, `*args`,
`**kwargs`, coroutine functions, async generators, generators, descriptor
rebinding, and synthetic signatures are forbidden. It returns exactly
`agent.run.provider_result.v1`. The dynamic module may import stdlib and files
inside its own staged plugin artifact, but not `branespace`, another plugin,
or a Memory, model, or computer provider module. It uses the request/context
protocol structurally.

Parent registration validates only the closed launch-recipe identity and never
claims to inspect the runtime callable. Resolution plus every callable/signature
rule above is proved inside the dedicated child's bounded identity handshake,
before semantic input or callback authority crosses IPC. Missing module or
function, import failure, or callable/signature mismatch is the known
`worker_launch_failed` path when exact child termination is proven; it creates
no agent Move and no Recall, model, or computer callback effect. After strict
known failure closure, bound mode still performs Section 10's required
post-terminal Observe lane; disabled mode reports `disabled` and invokes no
Memory. Neither contradicts this pre-handler rule.

This is not general lazy loading. Ordinary parent runtime loading imports the
registration entrypoint, validates the declaration, and stages one immutable
launch recipe. Only a dedicated child bootstrap for an invocation already
bound to this exact profile may import that recipe's module. Source discovery,
activation, inspection, HTTP routing, generic capability invocation, and all
other profiles cannot cause the import.

After the consumed-challenge transaction and strict readback in Section 9,
the sole winner clean-execs one worker with the private launch recipe. A
bounded handshake fixes provider/plugin, activated manifest, artifact
revision, agent package sidecar, profile, worker-handler facet, handler
identity, worker generation, and parent process identity. The worker receives
no semantic request, settings, plan, or callback authority until the handshake
succeeds.

The launch recipe, staged module, callable name, private IPC framing, worker
generation, OS PID/handle, and proxy identity are process-local. They are not
bindings, authority, events, database fields, inspection output, or plugin
contracts.

The parent is sole custodian of the exact direct child/process handle and,
where supported, one worker process group/job object. It passes only explicitly
required IPC descriptors, uses a scrubbed host-authored environment, and never
passes the Core database, vault, HTTP token, controlling terminal, source
catalog, provider registries, or unrelated file descriptors.

This is not an OS sandbox. A same-user worker may still use host filesystem,
network, process, and credential facilities through ordinary Python or native
code, including bypassing the mediated computer role.
`plugin_code_containment=none` and
`agent_worker_trust_class=trusted_local_plugin` are mandatory plan and
inspection metadata. The output-destination invariant is a contract for this
trusted plugin, not OS-enforced taint containment.

### 8.2 Provider-visible structural ABI

The handler imports no Core type. Its `request` argument is one recursively
immutable mapping representation of the exact request schema correlated with
the selected execution profile in Section 2.1: object members use read-only
mapping access, JSON arrays are tuples, and scalar values retain their
validated Python primitive. The handler reads `request["goal"]`; there is no
`.payload`, `.text_goals`, dataclass, Pydantic model, or Core-specific wrapper.
Generic handlers continue to receive only their unchanged generic request
shape. Conversation handlers receive only the exact conversation request shape
and cannot claim it through generic-profile compatibility.

Every DTO returned by the context uses the same recursively immutable
mapping/tuple representation. Every mapping/tuple supplied by plugin code is
copied, bounded, and closed-validated before an IPC request. The private IPC
encoding and bootstrap proxy classes are not part of the ABI.

The immutable worker-bootstrap proxy for
`agent.run.sequential.provider_context.v1` exposes these read-only attributes
and exact methods:

```text
schema_id
schema_version
execution_profile
binding_digest
memory_mode
plugin_settings
computer_plan
activity_available
seal_base_blocks(blocks, /)
seal_transient_blocks(blocks, /)
recall_bound_memory()
invoke_bound_model_inference(*, layout, generation)
execute_bound_computer(*, request)
emit_activity(kind, payload, /)
```

The first five attributes equal the profile literals/binding. The next two
data attributes are recursively immutable representations of
`agent.run.sequential.worker_settings.v1` and
`agent.run.sequential.computer_plan.v1`. Methods reject missing, extra,
positional-versus-keyword-mismatched, or subclass-substituted arguments before
host effect.

ADR-137 additively admits the optional activity sideband through the read-only
Boolean `activity_available` and the positional-only
`emit_activity(kind, payload, /)` method. Availability means
only that the closed activity IPC channel remains active; it does not reveal
whether a presenter or subscriber is attached. The sequential-agent sideband
admits exactly these kind/payload shapes:

```text
status             {message}
reasoning_summary  {summary}
tool_started       {tool_name, summary}
tool_progress      {tool_name, summary}
tool_completed     {tool_name, summary}
tool_failed        {tool_name, summary}
```

Every named field is a non-empty string. `output_text_delta` is not admitted
from this sequential-agent context; ADR-137 reserves real deltas for the
selected provider's streaming boundary. The complete canonical JSON activity
envelope—`kind` plus `payload`—is limited to 16 KiB. An admitted activity item
consumes only the next transient semantic-operation ordinal. It creates no
Move, durable event, currentness claim, model input, completion evidence, or
uncertain-effect state and is never canonical truth. An absent observer,
unavailable activity callback, interrupted stream, or throwing presentation
sink is acknowledged and dropped without changing Run execution or terminal
semantics. Malformed or out-of-schema plugin input remains a worker-protocol
violation rather than being reclassified as a delivery failure. This additive
ADR-137 sideband changes no `agent.run` capability request/result package bytes
or digest.

`agent.run.sequential.worker_settings.v1` contains exactly `schema_id`,
`schema_version=1`, the selected agent `plugin_id`, `plugin_version`,
`manifest_digest`, nullable settings `revision`, and `settings`. `settings` is
the exact frozen non-secret object validated by the selected plugin's current
manifest schema and bounded by Section 3; null revision requires `{}`. The
first-party `agentic_engine` schema owns an optional positive-integer
`max_moves` field. Its absence maps inside that plugin to
`max_moves: int | None = None`, meaning no plugin-local Move limit. Explicit
JSON null is invalid; Core's current closed settings-schema dialect needs no
union or default extension. Other providers need not declare that key.

Agent-plugin strategy also owns task/subtask result evaluation, semantic
verification, critique, retry/replanning, and completion judgment. It performs
those decisions through private computation and the existing bound callbacks.
There is no `verify` role, Move, Core semantic-success field, or kernel-owned
task evaluator. Core verifies only structure, binding, authority, policy,
lifecycle, and provenance.

`agent.run.sequential.computer_plan.v1` is transient and contains exactly:

```text
schema_id, schema_version: 1
role_alias: computer
safe_resource_descriptor: exact ADR-122 descriptor
approved_cwd
approved_predicates
allowance_total
delegation_expires_at
principal_class: current_user
computer_output_flow_id
mediated_callbacks_only: true
agent_worker_containment: none
```

It is verified against the still-live token-keyed plan before IPC and never
persisted. `seal_base_blocks` is accepted exactly once, only for a tuple of
ordered blocks value-equal to `request["goal"]`.
`seal_transient_blocks` repeatably accepts one non-empty tuple of exact
`{"type": "text", "text": <bounded non-empty string>}` blocks. Each call
returns one tuple of fresh worker-local opaque handles with exactly the same
length and order as its input; input position `i` maps only to output handle
`i`. Neither method performs a provider effect or creates a Move. The host
checks worker/session affinity, operation order, bounded values, live scope and
local cancellation under the enqueue lock. Sealing and its empty acknowledgement
perform no storage acquisition: they return no new private data and grant no
effect or subsequent result-release authority. These local protocol operations
are excluded from Section 9's durable role-callback checks.

A handle is an identity-only, nonserializable, noncopyable bootstrap token
with fixed redacted representation and no public fields or methods. Base,
Memory, and transient handle classes are distinct. Handles stay live for this
Run until final return/fatal revocation and may be reused in later model
layouts, but not duplicated inside one layout.

The exact original input for this whole profile is computed once as:

```text
tuple(block["text"] for block in request["goal"])
```

in request order. Request metadata, recalled text, transcript, model output,
plugin-authored transient blocks, and computer request/output are excluded.
In bound mode, the presealed Observe envelope and at-most-once Recall call use
this same snapshot. Disabled mode discloses it to no Memory role. No later
value can replace or extend it.

For ADR-147's two conversation-specific profiles, `request["goal"]` contains
only the exact submitted current-turn user blocks. Their required non-empty
metadata is the exact three-key closed object from Section 2.1. The generic
sequential profiles retain empty metadata and cannot carry that object.
`branespace.conversation_turn.v1` remains host currentness material and is
never sealed into a model layout. The role-labelled conversation context and
operation-workspace protocol may be sealed only as separately labelled
transient context before the current goal handles. None enters ADR-123's exact
original Memory input or becomes an additional user objective.

The Agent strategy may use that protocol, prior conversation, Memory, accepted
artifacts, available tools, and tool evidence only to satisfy the current
submitted goal. Those materials cannot independently authorize continuation,
retry, repetition, mutation, copying, publication, or another effect. An
acknowledgement or unrelated goal may complete without a computer Move or
artifact output; an explicit current-turn revision may use the exact admitted
prior context and artifacts. Core and the Engine apply this invariant without
a task-specific acknowledgement classifier or intent catalog.

`recall_bound_memory` accepts no semantic argument or override. In bound mode
it is valid at most once, and the parent supplies only the original input to
the exact bound Memory provider. In disabled mode, calling it sends
`role=memory_recall, reason=protocol_invalid` and is Run-fatal before any Move,
preflight, pin read, disclosure, or provider effect. Disabled mode never
creates a Memory handle; any attempted Memory handle or layout entry is
likewise fatal. It does not synthesize an empty or disabled Recall result.

In bound mode, exact `agent.run.sequential.memory_recall_result.v1` contains
exactly `schema_id`, `schema_version=1`,
`state=empty|contributed`, and `items`. `items` is a tuple of recursively
immutable mappings. Each item contains exactly one nonnegative contiguous
`item_ordinal` starting at zero, bounded transient `text`, and one Memory
handle. Empty state requires no items; contributed requires at least one. The
child receives no
provider identity, score, item id, parent Python handle, database object,
vector, or authority. The parent alone maps each handle to its exact
operation-affine ADR-121 item.

Opaque handles are never canonical JSON. Before IPC, sizing instead uses exact
`agent.run.sequential.memory_recall_size_shadow.v1` with `schema_id`,
`schema_version=1`, the same `state`, and the same ordered items after replacing
each handle by `handle_ordinal=item_ordinal`. Its canonical bytes must meet the
Memory size-shadow ceiling, and the complete private frame must independently
meet 4 MiB. Only after frame validation does the worker proxy create the fresh
identity handles; no parent handle or authority token is serialized.

`invoke_bound_model_inference` requires keyword-only `layout` and
`generation`. `layout` is one non-empty tuple of unique-by-identity live base,
Memory, or transient handles owned by this Run; its order is the exact model
input order. `generation` is one ordinary mapping equal to either `{}` or
`{"max_output_tokens": N}`, where `N` is a positive non-Boolean signed-64-bit
integer satisfying the existing model limit. Null, omission, additional keys,
provider/model/route fields, and other overrides reject.

The parent maps handles to exact blocks, records content-free selection
lineage, injects the bound model id, and invokes only the bound leaf provider.
The 2026-09-16 ordered-text composition amendment of ADR-159 adds a distinct
optional callback only for its two function-tool profiles. That callback admits
the original ordered handles and completed Recall provenance before joining text
with exactly two newlines; it records selection v2 with
`text_composition=ordered_text.v1` and appends admitted artifacts unchanged.
It does not change this flat callback, its selection v1, or any public package.
A known validated success returns a recursively immutable
`agent.run.sequential.model_callback_result.v1` mapping containing exactly
`schema_id`, `schema_version=1`, the provider-free validated `output`
text-block tuple, and
`stop_reason=complete|max_output_tokens|provider_stopped|null`. An absent
optional `model.infer.v1` stop reason maps to explicit null; the host never
synthesizes `complete` or another reason.

`execute_bound_computer` requires one keyword-only `request` mapping satisfying
exact `computer.execute.request.trusted_host.v1`. A known validated response
constructs one recursively immutable
`agent.run.sequential.computer_callback_result.v1` mapping containing exactly:

```text
schema_id, schema_version: 1
allowance_ordinal
allowance_remaining
delegation_state: active | exhausted | expired
response: exact computer.execute.response.trusted_host.v1
```

The DTO is constructed only inside the process-local delivery critical section
after T2 strict readback. `allowance_remaining` is the exact nonnegative
`scope.allowance_total - delegation.allowance_reserved` from that same
snapshot. `exhausted` requires zero; `active` and `expired` require a positive
value. `delegation_state` is the exact state proved inside that critical
section. `revoked` is intentionally unrepresentable because that branch
constructs no DTO.

The callback accepts no resource, provider, authority, risk, retry,
cancellation, limit, environment, stdin, PTY, background, or disclosure
override. Every contract-valid response, including a nonzero exit or a known
launch/cancel/deadline/output-limit outcome, terminalizes the admitted
operation and Move. It returns automatically only when the delivery gate
proves the same worker/channel live and unfrozen and the delegation still
`active|exhausted|expired`. The gate is serialized with cancellation's
freeze/revocation CAS and is held through the bounded frame enqueue. Delivery
winning first emits exactly one success frame; revocation/freeze/death winning
first discards the transient response and emits neither a success DTO nor a
callback-error frame.

There is no output-authority callback or approval step. On the delivered
branch, the engine may inspect the response, use it to choose another command,
and pass response-derived text through `seal_transient_blocks` for a later
exact bound-model layout. Transient handles carry no persisted origin or taint
label; model routing remains fixed by the Run binding.

Except for the explicit delivery-gate suppression above, a still-live,
non-suppressed callback that cannot return one of those success DTOs sends
exactly
`agent.run.sequential.callback_error.v1`: `schema_id`, `schema_version=1`,
`role=memory_recall|model_inference|computer_execution`, and
`reason=cancelled|authority_denied|binding_changed|unavailable|provider_failed|
response_invalid|outcome_unknown|protocol_invalid`. It carries no provider or
content text. The proxy raises built-in
`RuntimeError("agent callback failed.")` without chaining; catching it does
not restore the frozen channel, and any later final result is ignored.

All handles and callbacks are operation-affine, thread-affine,
non-reentrant, one-in-flight, and revoked on final return or any fatal state.
Invalid, retained, concurrent, reentrant, trailing, cross-thread, cross-Run,
cross-generation, duplicate-ordinal, or malformed use is fatal and creates no
further provider effect. A single fatal protocol violation closes the channel,
so malformed no-Move traffic cannot form an unbounded host loop.

### 8.3 Worker terminal protocol

The worker may return exactly one validated `agent.run.provider_result.v1` or
one sanitized failure. A final result is not success by itself. The host:

1. freezes every callback and rejects further frames;
2. proves no callback or Move is active;
3. sends the fixed protocol-close acknowledgement;
4. requires the exact worker to close its channel and exit normally within
   the graceful-close window; and
5. obtains exact OS termination evidence for that worker generation.

A final-then-hang, trailing frame, wrong exit status, impossible child
identity, competing reaper, worker substitution, or custody loss prevents
success. A known wrong exit or protocol violation with exact reaping is a known
worker failure. Inability to prove custody or termination is
`outcome_unknown`, never a known failure closure. After an already-required
termination, the host requests graceful exit, then terminates, then force-kills
the exact child/group after the fixed graces. Forced termination proves only
worker-process termination, not trusted-host descendant cleanup or rollback.

HTTP disconnect and response serialization failure do not cancel a Run.
Explicit cancellation, outer authority revocation, host shutdown, protocol
failure, or known session failure does.

## 9. Just-In-Time Move Protocol

After packet proof and, for HTTP, fresh-key reservation, initialization
consumes the approved challenge and creates the delegation, Job, and Run in one
transaction before worker launch:

```text
challenge: approved -> consumed
delegation: absent -> active
Job: absent -> queued -> running
Run: absent -> queued -> running
Moves: none
```

The Job and Run ids are generated by the existing lifecycle service inside
this transaction and written to the challenge and immutable delegation scope;
the pre-lifecycle plan binds only `invocation_id`. The transaction is followed
by strict fresh readback. Proven rollback returns unavailable and launches no
worker. Commit/readback uncertainty returns `outcome_unknown`, leaves HTTP
start idempotency in progress, and launches no worker. Only the exact readback
winner may launch, handshake, then send the request, settings, and computer
plan.

The 2026-11-04 worker-initialization clarification places the function-tool
initial definition-disclosure gate in one owned coherent read after Computer
resource preparation. Profile, runtime, participant and Run facts share that
snapshot; initialization does not invoke the Computer resolver again. Inert
Run/model constructors validate captured identity without independent reads.
The already-consumed launch handoff checks captured binding, local custody and
expiry without reopening Profile or turn storage. The initialization read compares
the current canonical turn with the captured consumed turn. Transferring its
presealed Memory pair checks local custody; current pair authority joins that
initialization read. Initial-consent readback remains required before bootstrap,
and bootstrap carries no semantic request, settings, plan or callback authority.
Cleanup precedes disclosure. Later role callbacks and effects still require their
own current authority; the initial observation grants none.

Before every role callback, the host proves:

```text
same exact worker, Run, profile, and binding
Job and Run running
canonical contiguous terminal Move prefix
no pending/running Move
one expected callback ordinal
current role binding, sidecars, artifacts, ordinary grants, and fixed
  output-destination invariant
live non-reentrant callback scope
exact current delegation revision and nonterminal state
```

A callback rejected before Move/effect admission creates no Move. A malformed
or unauthorized callback is Run-fatal. In disabled mode, attempting Memory
recall at all is fatal; in bound mode, attempting it twice is fatal.
Attempting
computer execution outside its approved predicate/cwd, or computer execution
after delegation exhaustion/expiry is a fatal protocol violation; the engine
has the exact safe limits needed to avoid those calls.

Every callback T1 serializes on the same delegation row/revision as
cancellation. Memory and model T1 require state
`active|exhausted|expired`, predicate on the exact revision inside the
Move/intent transaction, and do not mutate the delegation. Computer T1 has the
narrower reservation rules in Section 9.3. If cancellation/revocation commits
first, no Move or role intent is created. If callback T1 commits first, that
one Move/effect may reach a known terminal after cancellation, but no later
callback is admitted.

### 9.0 Lifecycle metadata

`agent.run.sequential.job_metadata.v1` contains exactly:

```text
schema_id, schema_version: 1
invocation_id
initiator: exact local-operator agent.run.initiator.v1
agent_provider_id, agent_provider_plugin_id
execution_profile
binding: full agent.run.sequential.binding.v1
binding_digest
authority_scope_schema_id, authority_scope_digest
delegation_id, delegation_scope_digest
plan_commitment
payload_persisted: false
response_data_persisted: false
```

The full content-free binding is the durable lifecycle root for every selected
role and sub-binding. Its recomputed digest must equal `binding_digest`.
Memory Move, observation, and ADR-121 facts; model child facts; computer
delegation/operation facts; and inspection must reproduce their exact fields
from this root. It contains no settings document, request/content, opaque pin,
private capsule, owner, token, or authority handle.

`agent.run.sequential.move_metadata.v1` is a closed discriminated union. Every
variant contains exactly:

```text
schema_id, schema_version: 1
invocation_id
agent_provider_id, agent_provider_plugin_id
execution_profile, binding_digest
authority_scope_schema_id, authority_scope_digest
delegation_id, delegation_scope_digest
delegation_revision_at_admission
move_role: memory_recall | model_inference | computer_execution
role_binding_digest
payload_persisted: false
response_data_persisted: false
```

The `memory_recall` variant adds exactly `memory_provider_id`,
`memory_plugin_id`, and `memory_authority_scope_digest`. The
`model_inference` variant adds exactly `model_provider_id`,
`model_provider_plugin_id`, `model_id`, and
`model_authority_scope_digest`. The `computer_execution` variant adds exactly
`computer_provider_id`, `computer_provider_plugin_id`, `resource_reference`,
and `allowance_ordinal`. Fields from another variant are invalid.

The Memory variant is valid only when the sealed binding mode is `bound`.
Disabled mode permits no Memory Move metadata, intent, terminal fact, or
relation.

`role_binding_digest` is not a new digest:

```text
memory_recall     exact agent binding memory_recall_binding_digest
model_inference   exact outer agent binding_digest
computer_execution exact agent binding computer_binding_digest
```

The model variant deliberately uses the complete outer binding because that
closed digest already seals the exact leaf provider, model, artifact, sidecar,
and authority scope. `delegation_revision_at_admission` is the exact
predicate revision for Memory/model and the exact post-reservation revision
for computer T1.

The Job actor is `local.node.operator`; Run, Move, and role-provenance actors
are the selected agent provider plugin. One callback transaction creates the
next Move as `pending`, transitions it to `running`, and appends the matching
pre-effect intent. A valid persisted Move can therefore never remain pending.
The parent ids, exact type, sequence, metadata variant, actor, and ordered
creation/running lifecycle events must strictly match.

The 2026-11-03 Move-receipt amendment applies to the shared lifecycle's T1/T2
readback requirements below. Exact Move, event, relation, reservation and delegation
facts are validated inside their original writer. Receipt validation is read-only
even inside that writer; writes or transaction replacement invalidate it. The owner
returns those exact facts only after acknowledged commit and confirmed native cleanup.
No separate normal-path receipt acquisition is required. Post-commit custody flags
and acknowledgements are set only afterward, never during provisional validation.
Failed T1 validation rolls back before any effect. Failed T2 validation cannot erase
an already attempted external effect and forbids replay. Lost commit acknowledgement
remains unknown; acknowledged commit with failed cleanup remains committed and
withholds continuation. Subsequent delivery authority, aggregate Run receipts and
the independent direct-supervised Computer contract remain unchanged. Lifecycle
construction and acknowledged-prefix staging are inert; T1 validates the complete
durable prefix before appending the next Move.

### 9.1 Memory recall Move

This entire subsection is available only in bound mode. A Memory Move, ADR-121
fact, Memory relation, or Memory-kind model-input-selection reference in
disabled mode is structural invalidity.

One transaction creates/starts the next `agent.run.memory_recall.v1` Move and
records the Memory operation's metadata-only pre-effect intent linked to that
Move. Strict readback precedes original-input disclosure.

Under the 2026-11-04 Recall ownership clarification, this writer supplies the
current admitted delegation revision for the Move metadata and validates the
exact appended intent in the same transaction. Its post-commit acknowledgement
hands that immutable event to the one-use Recall owner only after commit and
cleanup succeed. Dispatch consumes that exact acknowledged intent without
another event lookup. Provisional, foreign, duplicate or unacknowledged receipts
cannot authorize invocation; actual provider and corpus admission remain fresh.

Under the 2026-11-04 Recall-handoff clarification, the exact caller-owned intent
also identifies the existing host settlement destination. Validated returned
items pass to that owner without another Memory reveal read. The known outcome
is recorded before any worker delivery; a later revocation does not rewrite that
attempt as failed. The actual delivery window still validates current pair,
Profile, Run, delegation and destination authority before enqueue. An unsuccessful
delivery sends no items. Standalone ADR-121 fanout retains its own final reveal
check, because it has no Run-owned settlement/delivery destination.

The exact ADR-121 recall path runs outside the transaction. Known valid-empty
or successful outcomes atomically record the Memory outcome,
`core.move.attempted_memory_recall`, and Move completion before handles return.
The relation contains exactly:

```text
schema_version: 1
position 1: role=move, target_type=move, target_id=<current Move id>
position 2: role=memory_recall_intent_event, target_type=event,
            target_id=<exact ADR-121 Memory intent event id>
position 3: role=memory_recall_outcome_event, target_type=event,
            target_id=<exact ADR-121 Memory outcome event id>
```

No participant may be reused by another agent Move relation.

Memory provider failure, invalid output, missing mandatory facts, binding or
authority drift, or relation failure closes the Move and Run as known failure
when commit certainty exists. Any effect/commit/readback uncertainty leaves no
guessed relation or terminal Move and forbids continuation.

### 9.2 Model inference Move

One transaction creates/starts the next `agent.run.model_inference.v1` Move,
records one profile-specific content-free selection event, and records the
profile-specific model intent. Confirmed start evidence precedes the ordinary
exact bound-model path.

The 2026-11-02 atomic-start clarification permits the same transaction to append
the exact `kernel.model.invocation.started` child after selection and intent.
Its invocation, provider/model, request/response schema and authority scope must
match the intent. The owner-approved 2026-11-03 amendment places current authority,
parents, delegation revision, complete prefix and policy checks in that serialized
writer. A closed command's exact result proves the ordered start after acknowledged
commit and confirmed cleanup, without a separate preflight or normal receipt read.
The 2026-11-04 preparation clarification includes the local steering observation
in that writer. Empty steering and host transcript materialization acquire no
additional snapshot. New steering arriving afterward can enter a later round;
nonempty steering application and actual provider disclosures keep their owners.
Other owners retain independent readback until converted. A known precommit failure
rolls back all start records; unknown commit, invalid result or failed cleanup permits
neither provider dispatch nor automatic retry. Known commit remains committed despite
cleanup failure. Terminal provenance remains a later operation. Under the
2026-11-04 settlement amendment, that writer also records the exact Context
generation's use when present and validates the complete terminal/trace/relation
receipt before commit. The supplied terminal is checked against the same writer;
no later terminal lookup or journal transaction is required. Receipt validation
cannot mutate storage or replace the transaction. Local ledger acknowledgement
and result release follow acknowledged commit and confirmed cleanup only. Any
settlement uncertainty preserves the attempted effect and forbids replay.

`agent.run.sequential.model_input_selection.v1` contains exactly:

```text
schema_id, schema_version: 1
invocation_id, job_id, run_id, move_id
agent_provider_id, agent_provider_plugin_id
execution_profile, binding_digest, authority_scope_digest
memory_mode: disabled | bound
memory_recall_move_id: UUID | null
layout_entries
payload_persisted: false
response_data_persisted: false
```

`layout_entries` is a non-empty ordered tuple. Each entry contains exactly a
positive contiguous `position` starting at one,
`kind=base|memory|transient`, and a nonnegative zero-based `handle_ordinal`
allocated to that handle class. Repeated handles are invalid.
`memory_recall_move_id` is non-null exactly when a `memory` entry exists and
must identify this Run's canonical completed recall Move. No text, score,
provider-native item id, or handle is persisted.

Disabled mode forbids `kind=memory` and requires null
`memory_recall_move_id`. Bound mode retains the rule above.

ADR-159's optional composed tool-model callback instead records
`agent.run.sequential.model_input_selection.v2`, `schema_version=2`, with the
same exact identity and original layout fields plus the closed literal
`text_composition=ordered_text.v1`. Only its two function-tool profiles admit
that version. The existing intent's `model_input_selection_event_id` still
links the exact selection event; v1 never implies composed materialization.
No prompt text, synthetic replacement handle or new effect authority is added.

`agent.run.sequential.model_inference_intent.v1` contains exactly:

```text
schema_id, schema_version: 1
invocation_id, child_model_invocation_id
job_id, run_id, move_id
model_input_selection_event_id
initiator
agent_provider_id, agent_provider_plugin_id
model_provider_id, model_provider_plugin_id, model_id
execution_profile, binding_digest
authority_scope_schema_id, authority_scope_digest
model_authority_scope_schema_id, model_authority_scope_digest
request_schema_id: model.infer.request.v1
response_schema_id: model.infer.response.v1
payload_persisted: false
response_data_persisted: false
```

The child must produce exactly one canonical started event, terminal event,
and capability trace. One transaction creates
`core.move.attempted_model_inference` with its existing five exact
participants and completes the Move. Missing, duplicate, reused, malformed,
foreign, or contradictory child facts are fatal. Provider failure or invalid
response produces one failed tail Move and terminal Run failure when facts are
known. No model provider is retried.

### 9.3 Computer execution Move

Predicate admission compares the request's exact executable string with the
unique admission keys from Section 5.1 and requires exactly one match. Zero or
multiple matches reject before T0 or T1; valid sealed predicates make the
multiple-match branch structurally unreachable. A `run_delegated` predicate
proceeds directly to T1. A `per_operation` predicate must complete this
operation-approval ceremony before T1:

```text
revalidate callback, request, predicate, cwd, binding, delegation revision,
  fixed output-destination invariant, and shared quarantine
allocate prospective operation id and next allowance ordinal without reserving
compute the existing operation-request commitment
in one T0 transaction predicate the exact delegation state/revision and create
  one prepared operation approval
strictly read that approval and unchanged delegation
park the sole bounded callback with its exact live owner
trusted presenter displays the exact operation plan
approved live owner proceeds to T1; denial/expiry/cancel performs no T1
```

`agent.run.computer_operation_approval_plan.v1` is transient and contains
exactly:

```text
schema_id, schema_version: 1
approval_id, invocation_id, job_id, run_id, delegation_id
worker_generation_id, callback_ordinal
predicate_ordinal, approval_requirement: per_operation
expected_delegation_revision
operation_id, prospective_allowance_ordinal
operation_request_commitment
resource_reference, principal_class: current_user
computer_output_flow_id
presenter_session_id: UUID | null
presenter_nonce
issued_at, expires_at
request: exact computer.execute.request.trusted_host.v1
```

Its exact Section 6 `operation_approval_plan` envelope uses the Run's
still-live 32-byte challenge-token key. The first 16 commitment hexadecimal
digits are its fingerprint. The no-store
`agent.run.computer_operation_approval_packet.v1` contains exactly:

```text
schema_id, schema_version: 1
plan: exact agent.run.computer_operation_approval_plan.v1
approval_plan_commitment
fingerprint
```

It contains no challenge token.
The presenter session id is null for CLI and exactly the Run-bound Web session
id for Web Shell presentation.
Before T0 inserts `prepared`, the host size-validates the complete canonical
plan envelope and packet, the maximum HTTP GET response wrapper, and the
complete operation decision DTO with maximum valid proof against their named
Section 3 ceilings. An oversize form rejects as computer admission invalid
with no approval record, Move, allowance, intent, lock, or provider effect.

`agent.run.computer_operation_approval.v1` is content-free and contains
exactly:

```text
schema_id, schema_version: 1
approval_id, invocation_id, job_id, run_id, delegation_id
worker_generation_id, callback_ordinal
predicate_ordinal, expected_delegation_revision
operation_id, prospective_allowance_ordinal
operation_request_commitment, approval_plan_commitment, fingerprint
presenter_session_id: UUID | null
presenter_nonce
presenter_id, approval_method
state: prepared | approved | consumed | expired | invalidated
issued_at, expires_at, state_changed_at
approved_at: timestamp | null
consumed_at: timestamp | null
invalidation_code:
  presenter_denied | run_cancelled | generation_changed |
  binding_changed | delegation_changed | worker_unavailable | null
```

Its state grammar is:

```text
prepared -> approved -> consumed
prepared | approved -> expired | invalidated
```

Prepared has null terminal timestamps/code; approved has only `approved_at`;
consumed has both timestamps and null code; expired has null code and may
retain `approved_at`; invalidated has one exact code and may retain
`approved_at`. For CLI, `expires_at` is exactly the earlier of
`issued_at + 300 seconds` and delegation expiry. For Web, it is exactly the
earliest of those two values and the non-null presenter-session expiry. T0
inserts no approval unless that result is at least one second after
`issued_at`. Only one nonterminal operation approval exists per Run.
Consumed, expired, and invalidated approval records remain content-free durable
metadata retained and deleted with their owning Run under the same local
lifecycle-retention policy. They never become authority or an effect record.

T0 predicates the exact nonterminal delegation state, unexpired authority,
expected revision, no active operation, remaining allowance, one live worker,
and absence of another nonterminal approval in the same transaction that
inserts `prepared`. It does not mutate the delegation or reserve allowance.
Cancellation uses the same delegation revision and invalidates any inserted
approval in its winning transaction, so it cannot commit invisibly between
revalidation and insertion.

The CLI presenter renders the packet and reads exact
`execute <fingerprint>`. The Web Shell obtains the packet only through the
exact live Run/presenter session and uses the same separate presenter-proof
boundary as initial approval. A decision request contains exactly
`schema_id`, `schema_version=1`, `approval_id`,
`approval_plan_commitment`, `decision=approve|deny`, and the origin-correlated
nullable exact `presenter_proof` from Section 5.2. Before mutation, the path
challenge id must equal the consumed challenge that owns the approval's exact
Job, Run, and delegation; the path approval id must equal the body approval
id, durable record id, and transient plan id and, for Web, the proof target
id; and the body commitment must equal the record, plan, and packet
commitment and, for Web, the proof commitment. Every applicable presenter
session, nonce, fingerprint, actor, scope, and Origin must also match its
closed source. Any mismatch leaves state unchanged. After all validation
without mutation, one CAS atomically consumes the target nonce by changing
`prepared -> approved` for Approve or `prepared -> invalidated` with
`presenter_denied` for Deny. Strict readback follows. Only proven approval
signals the live owner; neither decision executes.

The no-store query result contains exactly `schema_id`, `schema_version=1`,
`state=pending|none|unavailable|outcome_unknown`, nullable `approval_id`, and
nullable `packet`. `pending` requires both non-null and the exact live
prepared/approved owner; every other state requires both null. The decision
result contains exactly `schema_id`, `schema_version=1`, `approval_id`, and
`state=approved|denied|expired|already_decided|unavailable|outcome_unknown`.
Known states require strict readback of the corresponding approval record;
nonce-consuming CAS or readback uncertainty returns `outcome_unknown`, may
have committed, and never executes or retries.

T1 atomically consumes the exact approved record while reserving the same
prospective allowance ordinal and creating the Move, intent, operation, and
lock below. It revalidates the unchanged Run, worker generation, request
commitment, predicate, delegation revision/state/expiry, next ordinal,
resource, principal, binding, and output destination. Any mismatch prevents
T1 and replay. If cancellation wins first, it invalidates the approval as
`run_cancelled` and revokes the delegation with no Move, allowance, intent,
lock, or provider work. If T1 wins first, its ordinal is consumed and ordinary
best-effort cancellation applies.

Exact Deny sends `role=computer_execution, reason=authority_denied`; expiry
sends `role=computer_execution, reason=unavailable`. Both freeze the callback,
terminate the worker, and close the Run as
`computer_operation_approval_denied` or
`computer_operation_approval_expired` respectively, with no Move, allowance,
intent, lock, or computer effect. Making those outcomes recoverable would
allow prompts outside Move and allowance accounting and requires a future
versioned callback grammar. Missing owner/worker or custody uncertainty is
`outcome_unknown`; malformed or replayed proof leaves the approval unchanged.

Computer T1 is one transaction and the revocation/admission linearization
point:

```text
revalidate exact Run, worker, delegation revision, binding, grants,
  predicate, cwd, fixed output-destination invariant, limits, and shared
  quarantine
compute the token-keyed commitment over the exact operation request
reserve the next permanent allowance ordinal
create/start the next agent.run.computer_execution.v1 Move
append kernel.computer.execution.run_delegated.intent_recorded
create the run-delegated operation record
acquire the common alias-collapsed physical-resource lock
```

If this revalidation proves an existing canonical shared quarantine projection
for the physical lock, T1 creates no Move, allowance reservation, intent,
operation, lock acquisition, or provider effect. The parent sends the exact
callback error `role=computer_execution, reason=unavailable` and freezes the
channel; the outer fatal reason is `computer_resource_unavailable`. After
proven worker termination the Run's own non-quarantined delegation closes as
`run_failed`. The host neither mutates nor claims the unrelated operation.
Termination or closure uncertainty is `outcome_unknown`. Inability to complete
the quarantine read is unavailable or `outcome_unknown`, never this known
outer code.

`computer.execute.intent.run_delegated.v1` contains exactly:

```text
schema_id, schema_version: 1
operation_id, invocation_id, job_id, run_id, move_id, move_sequence
delegation_id, delegation_scope_digest, allowance_ordinal
actor_id, command_origin, authority_scope
agent_binding_digest
binding: full computer.execute.binding.trusted_host.run_delegated.v1
policy: full computer.execute.policy.run_delegated.v1
limits: full computer.execute.limits.run_delegated.v1
physical_resource_lock_id
request_schema_id: computer.execute.request.trusted_host.v1
plan_commitment
operation_request_commitment
computer_output_flow_id
request_content_persisted: false
response_content_persisted: false
recorded_at
```

The payload `actor_id` is exactly `local.node.operator`, copied with
`command_origin` and `authority_scope` from the immutable delegation scope; it
names the operator authority principal. It is distinct from the ledger event
actor, which remains the selected agent provider plugin under Section 9.0.

It contains no executable, argument, cwd, output, provider exception, PID,
token, low-entropy content hash, or secret.

Strict fresh readback of every T1 row and event precedes exactly one callback
entry through ADR-122's existing computer provider supervisor. Proven rollback
consumes no ordinal and calls no provider. Commit/readback uncertainty calls
no provider but conservatively freezes the Run. If T1 may have committed, its
intent-only projection consumes the ordinal and quarantines the physical
resource even if a later state-row update cannot be proven. It never
redispatches.

`computer.execute.operation_record.run_delegated.v1` contains exactly:

```text
schema_id, schema_version: 1
operation_id, invocation_id, job_id, run_id, move_id, move_sequence
delegation_id, delegation_scope_digest, allowance_ordinal
physical_resource_lock_id
binding_digest, policy_digest, limits_digest
plan_commitment, operation_request_commitment
state: intent_recorded | terminal_recorded
intent_event_id
terminal_event_id: UUID | null
provider_outcome: ADR-122 outcome | null
created_at, updated_at
```

`intent_recorded` requires both terminal fields null.
`terminal_recorded` requires both non-null. This table is a bounded projection
of the ledger events, not authority and not a duplicate of raw request data.

For one known valid provider response, computer T2 atomically:

```text
append kernel.computer.execution.run_delegated.terminal_recorded
terminalize the run-delegated operation
create core.move.attempted_computer_execution
terminalize the Move as completed
release the common physical-resource lock
clear the delegation's active operation
```

T2 admits the exact active operation while the delegation is
`active|exhausted|expired|revoked`. It preserves `revoked` and does not require
a live worker or callback channel; cancellation cannot erase a known admitted
effect. The first three states retain their state unless normal allowance
exhaustion or admission-only expiry already selected the corresponding state.
Raw response bytes remain transient even though terminal provenance and the
Move become durable.

The relation contains exactly:

```text
schema_version: 1
position 1: role=move, target_type=move, target_id=<current Move id>
position 2: role=computer_execution_intent_event, target_type=event,
            target_id=<exact run-delegated intent event id>
position 3: role=computer_execution_terminal_event, target_type=event,
            target_id=<exact run-delegated terminal event id>
```

`computer.execute.terminal.run_delegated.v1` contains exactly:

```text
schema_id, schema_version: 1
operation_id, intent_event_id
invocation_id, job_id, run_id, move_id, move_sequence
delegation_id, delegation_scope_digest, allowance_ordinal
physical_resource_lock_id
binding_digest, policy_digest, limits_digest
plan_commitment, operation_request_commitment
provider_outcome
streams_present
termination_kind: exit_code | signal | null
termination_code: integer | null
stdout_retained_byte_count: integer | null
stdout_complete: Boolean | null
stderr_retained_byte_count: integer | null
stderr_complete: Boolean | null
request_content_persisted: false
response_content_persisted: false
recorded_at
```

The outcome, stream, termination, byte-count, completeness, and nullability
cross-product is exactly ADR-122's accepted response/terminal grammar. The
intent and terminal commitments, ids, binding digests, and ordinal must match
exactly; no event or participant may be reused by another operation or Move.

Every structurally valid ADR-122 response, including `launch_failed`, nonzero
termination, `cancelled`, `deadline_exceeded`, or `output_limit_exceeded`, is a
known execution observation and completes T2 and the Move. Strict T2 readback
precedes any delivery decision.

After readback, the parent enters the same process-local critical section used
by cancellation for callback freeze and revocation. Fresh proof of the exact
Run, worker generation, live unfrozen callback owner, binding, fixed
output-destination invariant, and delegation state
`active|exhausted|expired` is held through one bounded frame enqueue. The
response then returns automatically and exactly once without another approval
or grant. If revocation/freeze/death won first, the parent sends neither a
success nor error frame and discards the transient response. These delivery
checks are destination and currentness checks, not output-specific authority.

Under ADR-123/175's 2026-11-03 delivery clarification, pure Run, private-turn,
Profile, runtime, Memory and grant checks consume one coherent delivery fact set,
including the exact acknowledged Move prefix. They do not open helper snapshots
or invoke a Computer resource resolver. Current captured binding/runtime metadata
still must match; actual effect admission retains resource resolution and fresh
post-resolver authority. Remote destination callbacks retain their authority checks.

Under the 2026-11-04 host-handoff clarification, the Move/model owner passes its
exact validated terminal Move to local session bookkeeping only after acknowledged
commit and confirmed cleanup. This internal return opens no delivery snapshot and
grants no authority. The actual worker window owns the fresh canonical/authority
comparison and bounded enqueue; it rejects revocation committed after settlement.
The session retains the exact acknowledged Move locally, and compares the current
delegation's identity, scope and allowed lifecycle state at that destination window.

Provider exception, supervisor/IPC/custody loss, invalid response, dispatch
ambiguity, cancellation-observation ambiguity, or a proven T2 rollback
discards output, records no terminal or relation, never refunds or retries,
terminates the agent worker, and may CAS the still-intent-only delegation to
`quarantined`. CAS failure or uncertainty does not weaken the authoritative
intent-without-terminal shared quarantine.

T2 commit or readback uncertainty is different: T2 may already have atomically
recorded the terminal/relation, completed the Move, cleared the active
operation, and released the durable lock. The host discards output, performs
no second T2 or delegation mutation, terminates the worker, returns
`outcome_unknown`, and retains a conservative process-local quarantine for
that physical lock. This private barrier blocks every alias for the remainder
of the owning host generation and is never persisted or cleared by a later
read. Fresh inspection trusts whichever complete durable branch exists:
intent-only remains shared durable quarantine; a valid committed T2 does not
become a guessed `quarantined` delegation, but the Run remains
`outcome_unknown` through lost custody/commit-readback classification.

Direct-supervised and Run-delegated paths use one durable computer operation
reservation namespace, one partial physical-lock invariant, one mounted
resource catalog, one provider-supervisor custody mechanism, and one
intent-without-terminal quarantine query. The Run path never calls
`DirectSupervisedComputerExecutionService` and does not reuse its challenge or
authority records.

## 10. Aggregate Terminalization And Observation

Zero-Move success is valid. Success requires:

```text
one validated provider result
callbacks frozen
worker normally terminated and reaped
no pending/running/failed/skipped Move
no prepared or approved computer-operation approval
contiguous completed Move sequences 1..N
every Move's exact mandatory facts and relation
no uncertain computer operation
unchanged immutable binding, authority scope, artifacts, ordinary grants, and
  fixed output-destination invariant
delegation state active | exhausted | expired, with no active operation
```

Revoked or quarantined delegation state forbids success. Exhaustion and expiry
are admission-only lifecycle changes and do not invalidate already completed
effects or a final result. Success linearizes in one transaction against the
same delegation revision used by cancellation: it appends one existing
successful outer agent capability trace, changes the delegation to
`closed/run_completed`, and completes Run and Job. Strict receipt validation follows
inside that writer under the 2026-11-03 aggregate-terminal amendment. Local freeze
seals only the already acknowledged prefix; the writer compares it with canonical
Move/provenance facts and selects the current delegation revision for its CAS.
Exceptional uncertainty classification remains separate from this normal path.
An explicitly reserved cancellation revision remains exact. The same transaction
checks private-turn cancellation before normal completion. An observed request
rolls back normal completion and transfers to the existing cancellation owner
before local cancellation handoff closes. Pure terminal metadata checks do not
resolve a new Computer resource. Validation cannot mutate storage, including via
rolled-back savepoints. Acknowledged commit and confirmed cleanup precede result
release; no separate normal readback transaction is required. Unknown commit or
unconfirmed cleanup withholds the result and cannot authorize a retry.

After acknowledged terminal commit and confirmed cleanup, the execution owner
drains any reserved cancellation handoff. A losing attempt's uncertain classification
cannot invalidate that terminal CAS. Committed revocation custody still follows
the cancellation owner; an unacknowledged terminal cannot use this rule to publish.

The 2026-11-04 aggregate-prefix clarification retains the writer's detached
validated Move/provenance facts for its own receipt validation. The fixed command
validates the exact terminal event and delegation/Run/Job results; it changes no
Move history, relation or approval. Receipt validation binds the same scope,
metadata, prefix and terminal reason. It cannot borrow another writer's proof,
repeat a consumed validation, authorize a later effect, or bypass the native
mutation guards around validators. No second scan of the unchanged prefix or
lookup of the fixed command's returned rows is required.

Under the 2026-11-04 turn-publication amendment, the conversation writer reads
and validates the complete terminal Run once, then publishes its output or honors
a pending private-turn cancellation. It validates the exact new canonical turn
facts against that writer's retained immutable Run facts before commit. The fixed
publication command does not mutate Run facts; pure validators cannot write or
replace their transaction. The exact returned terminal is released only after
acknowledged commit and confirmed cleanup, without another normal Run inspection.
Independent reads remain available for exceptional uncertainty classification;
neither lost acknowledgement nor failed cleanup permits effect replay.

The success trace is exactly the existing direct-operator capability trace:

```text
event source: kernel.capabilities.invocation
event type: kernel.capability.invocation.traced
event actor_id: exact initiator.actor_id, local.node.operator for this profile
payload schema_version: 2
invocation_id: exact Run invocation_id
command_name: kernel.agent_runs.invoke
command_origin: exact initiator origin
initiator: exact agent.run.initiator.v1
capability_name: agent.run
requested_provider_id: exact selected agent provider id
selected_provider_id: exact selected agent provider id
selected_provider_plugin_id: exact selected agent plugin id
selected_capability_name: agent.run
selected_risk_class: high
invocation_state: succeeded
invocation_reason: provider handler returned a JSON object.
provider_error_type, provider_error_reason, response_error: null
payload_persisted: false
response_data_persisted: false
```

There is exactly one such outer trace on success. Failed and cancelled Runs
record zero outer capability traces; a matching trace in either terminal shape
is structural invalidity.

`agent.run.sequential.response.v1` contains exactly:

```text
schema_id, schema_version: 1
job_id
run_id
move_count
final_move_id: UUID | null
output: exact agent.run.provider_result.v1 output tuple
```

`move_count=0` requires null `final_move_id`; positive count requires the last
completed Move id and `move_count == final Move.sequence`. Output is transient
and never recoverable through inspection.

Known failure and cancellation use one exact
`agent.run.sequential.terminal_closure.v1` payload:

```text
schema_id, schema_version: 1
terminal_kind: failed | cancelled
invocation_id, job_id, run_id
initiator
agent_provider_id, agent_provider_plugin_id
execution_profile, binding_digest, authority_scope_digest
delegation_id, delegation_scope_digest, delegation_revision_before_close
completed_prefix_count
tail_move_id: UUID | null
tail_move_sequence: integer | null
tail_move_type:
  agent.run.memory_recall.v1 |
  agent.run.model_inference.v1 |
  null
tail_intent_event_id: UUID | null
tail_terminal_event_id: UUID | null
tail_trace_event_id: UUID | null
tail_relation_id: null
reason_code
worker_termination_proven: true
outer_trace_recorded: false
payload_persisted: false
response_data_persisted: false
recorded_at
```

The canonical terminal Move grammar is `completed*` plus at most one final
failed Move. `completed_prefix_count=K` means sequences `1..K` are completed
with their exact mandatory facts and relations. All seven tail fields are null
when there is no failed tail. A tail has sequence `K+1`, state `failed`, a
non-null intent id, and only those terminal/trace ids whose exact role facts
committed; each non-null id must be canonical, role-correct, and unique.
`tail_relation_id` is always null because either role relation is created only
in the same transaction that completes its Move. No pending or running Move
may remain.

`terminal_kind=failed` appends
`kernel.agent.run.sequential.failure_closed`, fails Run and Job, and closes the
delegation as `run_failed`. Its reason is exactly one of:

```text
agent_result_invalid
worker_launch_failed
worker_failed
worker_protocol_invalid
callback_invalid
binding_or_authority_changed
memory_recall_failed
model_inference_failed
computer_admission_invalid
computer_delegation_expired
computer_delegation_exhausted
computer_operation_approval_denied
computer_operation_approval_expired
computer_resource_unavailable
```

The failure code is selected by the first fatal point in this fixed order:

| Stage | Exact code |
| --- | --- |
| Worker cannot clean-exec or finish its identity handshake, with termination proven | `worker_launch_failed` |
| Binding, artifact, ordinary grant, authority, or output-destination currentness fails | `binding_or_authority_changed` |
| Malformed/reentrant/retained callback use before a role-specific admission rule | `callback_invalid` |
| Memory Recall returns a known failure, invalid result, or invalid mandatory provenance | `memory_recall_failed` |
| Model inference returns a known failure, invalid result, or invalid mandatory provenance | `model_inference_failed` |
| Computer request/schema/predicate/cwd admission is invalid | `computer_admission_invalid` |
| A computer callback is attempted after admission-only expiry | `computer_delegation_expired` |
| A computer callback is attempted after allowance exhaustion | `computer_delegation_exhausted` |
| Exact per-operation presenter denial before T1 | `computer_operation_approval_denied` |
| Exact per-operation approval expiry before T1 | `computer_operation_approval_expired` |
| A proven canonical shared physical-lock quarantine blocks computer T1 | `computer_resource_unavailable` |
| Worker IPC framing, trailing traffic, close handshake, or identity protocol is invalid | `worker_protocol_invalid` |
| Worker exits with a known wrong status or otherwise has a known non-protocol failure | `worker_failed` |
| Final provider result is structurally invalid after normal worker close | `agent_result_invalid` |

Uncertainty at any stage produces no closure. If several facts become visible
together, the earliest row above wins; later symptoms do not replace it.
The 2026-11-04 known-denial clarification preserves a callback or delivery authority
denial through acknowledged Move settlements and aggregate failure closure as
`binding_or_authority_changed`. Later reapproval neither revives the attempt nor
replaces its fatal reason. That failure closure admits current ready or denied
authority facts, with original custody, exact settled prefix and termination
proof; unavailable authority evidence still forbids closure. Success continues
to require current ready authority, and uncertain effects or commits remain unknown.
There is no failed computer tail in this profile. After computer T1, only one
contract-valid ADR-122 response can terminalize and complete that Move;
provider, supervisor, provenance, IPC, or terminal-write failure outside that
response remains intent-without-terminal, quarantines the resource, and yields
`outcome_unknown`.

`terminal_kind=cancelled` appends
`kernel.agent.run.sequential.cancellation_closed`, cancels Run and Job, and
closes the delegation as `run_cancelled`. Its reason is exactly
`operator_cancelled`, `outer_authority_revoked`, or `host_shutdown`. An
already-admitted role effect and Move may reach their known durable terminal
after cancellation wins, but the frozen callback receives no later frame and
no later Move is admitted; the closure then uses the grammar above.

Failure closure and cancellation closure compare-and-swap the same delegation
revision. If revocation commits first, cancellation owns the outer closure and
a later known role failure can appear only as its optional failed tail. If
failure closure commits first from a non-revoked state, it closes
`run_failed`; a later cancellation reports the already-terminal Run. A failure
transaction may never close a `revoked` delegation as `run_failed`.

The event, optional failed-tail transition, delegation close, and Run/Job
terminal transitions commit atomically and are strictly read back. Known
rollback of that transaction returns unavailable without inventing a new
closure or failure reason. Commit or readback uncertainty is
`outcome_unknown`.

`outcome_unknown` is a host result/inspection classification, not a Job, Run,
Move, or closure state. Effect, worker-custody, commit, or readback uncertainty
creates no closure or guessed terminal transition.

In disabled mode, no observation owner, claim, terminal fact, provider call, or
finalization delay exists; every proven lifecycle reports
`observation_lane_state=disabled`. Any Memory observation fact is structural
invalidity.

In bound mode, after strict readback of a known completed, failed, or cancelled
Run, the same live Memory owner transferred at consumption must enter exactly
one observation attempt. The effect-owning start winner, and a cancellation
winner that commits the terminal cancellation closure, may not finalize its
idempotency row or return that known terminal result until the attempt has
reached an exactly validated, acknowledged terminal observation fact. Process or owner loss
before claim may leave `not_recorded`, but that path returns `outcome_unknown`,
keeps any fresh idempotency row `in_progress`, and cannot produce the
effect-owning terminal command result.

Before claiming that owner or invoking ADR-121, one transaction appends
`kernel.agent.run.sequential.observation_claimed` under source
`kernel.agent.runtime` and the selected agent-plugin actor. Its exact
`agent.run.sequential.observation_claim.v1` payload is:

```text
schema_id, schema_version: 1
invocation_id, job_id, run_id
agent_provider_id, agent_provider_plugin_id
execution_profile, binding_digest, authority_scope_digest
memory_observe_provider_id, memory_observe_binding_digest
memory_scope_digest
parent_operation_id: exact invocation_id
payload_persisted: false
response_data_persisted: false
recorded_at
```

The claim transaction requires the exact known terminal Run, live transferred
owner, matching prepared Observe identity, and zero prior claim or observation
terminal. Under the 2026-11-03 Observe-receipt amendment, exact receipt validation
occurs in that writer. Acknowledged commit and confirmed cleanup precede owner
claim or content disclosure; no independent normal receipt snapshot is required. Proven
rollback revokes the owner, invokes no observer, permits no retry, and returns
command `unavailable` with any fresh row finalized `failed` after strict proof.
Commit or cleanup uncertainty instead revokes the owner, invokes no observer,
permits no retry, returns `outcome_unknown`, and keeps any fresh row
`in_progress`.

The sole acknowledged writer claims its exact prepared Observe coordination and
presealed envelope. ADR-121 fan-out uses
`parent_operation_id=invocation_id`,
`causal_exclusion_id=invocation_id`, its preallocated opaque
`observation_id`, and the exact original-input snapshot. It creates no agent
Move.

The claim writer also appends the exact ADR-121 Memory intent after checking
current grants and runtime dependencies in that transaction. Preparing its
content-free draft is permitted before commit and does not claim or invoke the
lane. The acknowledged receipt supplies that intent to the one invocation;
standalone Memory callers continue to own their own intent transaction.

The live issuing ledger retains this exact acknowledged claim for local
thread-affine custody checks. Terminal Job/Run states and the claim event are
immutable; repeating those checks opens no database operation. Another ledger
cannot adopt the claim from durable IDs or copied values. Before its one terminal
attempt, the issuer retires local custody; rollback or uncertainty does not
restore it. Current Memory grants, selected-history admission and provider
dependencies remain required at actual effect/corpus use. Local claim custody
is neither an authorization verdict nor authority to recover or replay Observe.

After that one fan-out result, one no-retry transaction appends
`kernel.agent.run.sequential.observation_terminal_recorded` under source
`kernel.agent.runtime` and the same selected agent-plugin actor. Its exact
`agent.run.sequential.observation_terminal.v1` payload is:

```text
schema_id, schema_version: 1
invocation_id, job_id, run_id
claim_event_id
agent_provider_id, agent_provider_plugin_id
execution_profile, binding_digest, authority_scope_digest
memory_observe_provider_id, memory_observe_binding_digest
memory_scope_digest
observation_lane_state: succeeded | failed | outcome_unknown
memory_intent_event_id: UUID | null
memory_outcome_event_id: UUID | null
payload_persisted: false
response_data_persisted: false
recorded_at
```

`succeeded` requires the exact ADR-121 intent/outcome pair for the sole
observed retained-or-declined lane. `failed` requires either its exact known
failed intent/outcome pair or both ids null for a known
authority-denied/unavailable result before semantic effect. `outcome_unknown`
permits both ids null, one exact intent with null outcome, or the exact
intent/outcome pair reporting uncertainty; it never permits outcome without
intent. The profile's fixed persistence-admitted policy makes
`persistence_denied` and an outcome-only omitted lane invalid.

The terminal transaction requires the one exact claim, the still-canonical
agent terminal, zero prior observation terminal, and every supplied Memory
fact to match participant, binding, authority, parent correlation, and
cardinality. The writer validates those facts and its exact terminal receipt in
the same native transaction. Acknowledged commit and confirmed cleanup precede
reporting a terminal lane; no independent normal receipt snapshot is required.
For caller-owned Observe, the live owner returns a content-free outcome draft.
This transaction validates the acknowledged intent and zero prior Memory outcome,
appends the available Memory outcome and observation terminal atomically, and
derives their exact event references before commit. It replaces the separate
Memory outcome writer and provider-fact readback, not current effect authority.
Receipt validators cannot mutate storage, including through rolled-back savepoints.
Proven rollback, commit uncertainty, or cleanup uncertainty causes no second append
or fan-out; after owner revocation the durable claim without terminal
classifies `outcome_unknown`.

Bound-mode inspection and command results map exactly:

```text
no claim                                                     not_recorded
claim, no terminal, exact live owner                         in_progress
claim, no terminal, no exact live owner                      outcome_unknown
terminal fact                                                its exact state
```

The outer command result's `observation_lane_state`—not
`agent.run.sequential.response.v1` and not the outer command state—reports this
lane whenever that result proves a lifecycle; a result without a proven
lifecycle uses null. Observation never changes the known agent result. A crash
before claim can leave `not_recorded`; a crash after a proven claim is
`outcome_unknown`. Such crash-derived lanes are visible only to later
metadata-only classification because no effect-owning terminal command
finalized. A terminalizing cancellation winner waits for the existing live Run
owner; it never reconstructs or claims one. Duplicate requests, no-op
cancellation results, inspection, startup, and restart have no owner and never
redispatch. No observer runs for an agent `outcome_unknown` classification.

## 11. Cancellation, Restart, And Inspection

The 2026-11-04 cancellation-completion clarification distinguishes external
attempt admission from the original Run owner's remaining terminal work. A
local reservation cannot suppress the normal terminal writer's durable decision.
A rejected no-effect attempt preserves normal completion. If that writer already
observed a durable cancellation request, the original owner may reserve its one
completion attempt after worker return, using the existing cancellation CAS and
handoff. External attempts remain closed; no callback, provider effect or worker
is restarted. An uncertain attempt is never retried as a no-effect rejection.

Cancellation revalidates the exact
`agent.run.cancel_request.sequential_trusted_host.v1`, authority, Job, Run,
delegation id, and expected revision. Its CAS transaction freezes later
callback admission and changes `active`, `exhausted`, or `expired` delegation
state to `revoked`. This is the cancellation-versus-success linearization
point: if success closed the same revision first, cancellation reports the
already terminal Run and never rewrites it; if cancellation wins, success is
forbidden for the outer Run, although one already-admitted effect may still
reach its known durable terminal under the rules below.

Under the 2026-11-05 cancellation-authority amendment, the original function-tool
Run owner completing an exact durable turn cancellation request selects its
reason in this same writer: ready currentness selects `operator_cancelled`;
known denied currentness selects `outer_authority_revoked`. It first validates
the private turn request against its retained invocation. Unavailable or malformed
facts admit neither reason. Explicit cancellation callers still prove the
currentness required by their supplied reason. Once revocation wins, the sealed
handoff retains that reason through closure. Later known denial or reapproval
cannot undo cancellation; closure accepts either ready or denied authority while
still requiring exact private custody, known effects, frozen callbacks and proven
termination. Unavailable evidence permits no closure, effect replay or retry.

The same transaction invalidates any prepared or approved computer-operation
approval as `run_cancelled`. It consumes no operation approval, allowance, Move,
intent, or provider effect. An already consumed approval means computer T1 won
and follows the ordinary active-effect cancellation path.

An expected-revision mismatch before CAS and a CAS loss use one exact fresh
metadata classification. A strictly validated canonical terminal Run is
`already_terminal` without requiring a live owner or current generation.
Otherwise, the nonterminal race states require the current owning generation
and absence of a prior uncertain effect/commit: a still-running `revoked`
delegation is `cancellation_in_progress`, and a still-running
`active|exhausted|expired` delegation at another revision is
`revision_conflict`. A `quarantined` delegation, lost nonterminal
owner/generation, or prior uncertain effect/commit is `outcome_unknown`
instead and takes precedence over those two nonterminal states. None sends a
cancellation signal. Missing, contradictory, or unreadable facts return
command `unavailable` and inspection `invalid|unavailable` as applicable,
rather than a guessed race state.

If no role effect is in flight and every prior effect is known, the host
terminates/reaps the worker and commits the canonical cancellation closure.
An active model effect, or bound-mode Memory effect, reaches only its existing
known bounded terminal path; it completes or fails that Move and no later Move
follows. An active computer effect receives its operation-affine cancellation
signal and follows Section 9.3. The parent retains provider-supervisor custody
after freezing or terminating the worker. A later known valid response still
completes T2, the Move, lock release, active-operation clearing, and strict
readback while preserving `revoked`, but it is not delivered to the frozen
callback. Only then may cancellation close. Cancellation never proves provider
rollback.

If any active effect outcome or terminal write is uncertain, cancellation
returns `outcome_unknown`, leaves the running prefix, and preserves computer
quarantine. Repeated cancellation never calls a provider again.

Worker or host-generation loss invalidates all process-local handles. Startup,
mount, inspection, and HTTP duplicate classification never spawn a replacement
worker. No fresh process invokes the agent, model, Memory, computer provider,
or observer for a nonterminal Run.

A durable prepared or approved computer-operation approval without its exact
live callback owner and worker generation is never consumed or presented
again. Fresh inspection classifies the Run `outcome_unknown`; the first
eligible live stale-generation mutation may invalidate the approval as
`generation_changed` while following the existing delegation-revocation rule,
but creates no Move, allowance, intent, or provider effect.

Every later mutating access first compares the durable `host_generation_id`
with the current mounted generation. Mismatch denies all callbacks and, when
the delegation is `active`, `exhausted`, or `expired`, performs one best-effort
CAS to `revoked` without touching Job, Run, Move, role facts, or Memory
observation. CAS uncertainty is `outcome_unknown`; `closed` and `quarantined`
are unchanged. Read-only inspection performs no CAS. Restart creates no
synthetic closure and performs no reconciliation that completes or fails a
stale Run.

Metadata-only inspection classifies:

```text
running
completed
failed
cancelled
outcome_unknown
invalid
unavailable
```

The exact classification matrix is:

| Classification | Required canonical facts |
| --- | --- |
| `running` | Job/Run running in the current host generation; exact live owner; delegation nonterminal and not `quarantined`; no closure/success trace; `completed*` plus no active Move, one pending/approved operation approval, or one running Move in an exact role-specific staged prefix. A current live computer Move requires its exact matching shared resource projection. |
| `completed` | Job/Run completed; zero or more completed Moves; one success trace; no closure; delegation `closed/run_completed`; no unresolved computer operation owned by this Run. |
| `failed` | Job/Run failed; `completed*` plus optional failed tail; one failure closure matching that prefix; zero outer traces; delegation `closed/run_failed`; no unresolved computer operation owned by this Run. |
| `cancelled` | Job/Run cancelled; `completed*` plus optional failed tail; one cancellation closure matching that prefix; zero outer traces; delegation `closed/run_cancelled`; no unresolved computer operation owned by this Run. |
| `outcome_unknown` | Job/Run remains running and this Run's admitted role/terminalization prefix lacks exact live custody, worker custody/termination is unproven, a required commit/readback is uncertain, or this Run's delegation/current computer operation is `quarantined`. |
| `invalid` | Any gap, duplicate, reused participant, foreign fact, impossible state cross-product, contradictory closure, or other structural corruption. |
| `unavailable` | The bounded coherent read itself cannot be completed or validated. |

An active Move without its role intent is always `invalid`, because creation,
start, and intent are atomic. A lost host generation is never
`interrupted`: without durable worker-handle evidence, fresh inspection cannot
prove termination and therefore reports `outcome_unknown`. For bound mode,
terminal classifications permit observer lane
`in_progress|succeeded|failed|outcome_unknown|not_recorded` and nonterminal
classifications require `not_recorded`. Every disabled-mode canonical
lifecycle instead requires `disabled`. Inspection never mutates facts or
guesses a terminal result.

A shared quarantine projection owned by an unrelated direct or agent
operation blocks later computer admission and sets the resource metadata flag,
but does not by itself reclassify this Run or its healthy model/Memory work as
`outcome_unknown`.

`agent.run.sequential.inspection.v1` contains exactly:

```text
schema_id, schema_version: 1
classification
reason_code:
  run_in_progress | cancellation_in_progress |
  <exact failure closure reason> | <exact cancellation closure reason> |
  computer_effect_outcome_unknown | role_effect_outcome_unknown |
  worker_custody_unproven | commit_or_readback_unknown |
  structural_invalid | inspection_unavailable | null
record: closed record below | null
```

`record` is null exactly for `invalid|unavailable`, which allows those
classifications to represent missing/corrupt/unreadable root facts without
inventing ids. It is non-null for every other classification and contains
exactly:

```text
invocation_id, job_id, run_id
execution_profile
memory_mode: disabled | bound
job_state, run_state
binding_digest, authority_scope_digest
delegation_id, delegation_scope_digest
delegation_state, delegation_revision
delegation_terminal_reason:
  run_completed | run_failed | run_cancelled |
  computer_outcome_unknown | null
worker_custody_state:
  not_started_current | active_current | terminated_proven | unproven
agent_worker_trust_class: trusted_local_plugin
plugin_code_containment: none
move_count
active_move_id: UUID | null
active_move_sequence: integer | null
pending_computer_approval_id: UUID | null
pending_computer_approval_state: prepared | approved | null
success_trace_event_id: UUID | null
terminal_closure_event_id: UUID | null
observation_lane_state:
  disabled | in_progress | succeeded | failed |
  outcome_unknown | not_recorded
resource_quarantined: Boolean
move_page: agent.run.sequential.move_page.v1
```

`not_started_current` and `active_current` require the exact current
process-local owner; the first means Run initialization is proven but worker
launch has not begun, and the second means that owner holds the exact worker
handle (including a known callback/termination in progress).
`terminated_proven` is required by a canonical terminal classification.
`unproven` is required for a nonterminal Run with no exact current owner.
Fresh-process inspection can never manufacture either current state.

The active Move fields are both null or both non-null. The success trace is
non-null only for `completed`; the closure is non-null only for `failed` or
`cancelled`. The terminal reason and lifecycle states must match the matrix.
The pending approval fields are both null or both non-null, are available only
for `running`, require null active-Move fields, and reproduce the one exact
live approval record. Disabled Memory requires observation lane `disabled` and
no Memory facts; bound Memory forbids `disabled`.
`move_count` comes from SQL `COUNT` in the same coherent read and does not
materialize all Moves.

`resource_quarantined=true` exactly when that same coherent snapshot contains
any canonical shared quarantine projection for the delegation's physical lock.
It is therefore true during an exact live intent-only computer Move without
changing `running`, remains true with this Run's unresolved custody under
`outcome_unknown`, and may be true for an unrelated operation without changing
this Run's classification. False is inspection metadata, never resource-reuse
authority.

Reason-code mapping is exact:

```text
running + delegation not revoked                    run_in_progress
running + delegation revoked                        cancellation_in_progress
completed                                            null
failed                                               closure.reason_code
cancelled                                            closure.reason_code
outcome_unknown + this Run's unresolved computer op  computer_effect_outcome_unknown
outcome_unknown + active role-Move prefix             role_effect_outcome_unknown
outcome_unknown + unproven worker custody            worker_custody_unproven
other outcome_unknown                                commit_or_readback_unknown
invalid                                              structural_invalid
unavailable                                          inspection_unavailable
```

The rows are also precedence order within `outcome_unknown`.

`agent.run.sequential.move_page.v1` contains exactly:

```text
schema_id, schema_version: 1
job_id, run_id
after_sequence
page_limit
observed_total
items
next_after_sequence: integer | null
```

Each item is exact `agent.run.sequential.move_inspection_item.v1`:

```text
schema_id, schema_version: 1
move_id, sequence, move_type
state: running | completed | failed
selection_event_id: UUID | null
intent_event_id: UUID | null
started_event_id: UUID | null
terminal_event_id: UUID | null
trace_event_id: UUID | null
relation_id: UUID | null
validation_state: valid | incomplete
reason_code:
  move_in_progress | model_trace_pending |
  model_move_terminalization_pending | failed_tail | null
```

Every non-null id must be the unique role-correct fact for that Move.
Completed Memory/computer items are `valid/null`, require exact intent,
terminal, and relation, and require selection/started/trace null. A completed
model item is `valid/null` and requires its exact selection, intent, child
started, child terminal, child trace, and relation.

A failed item must be the one final tail, match every overlapping nullable
fact id declared by its closure, have null relation, obey the same
role-specific dependency order, and is `valid/failed_tail`. A running
Memory/computer item requires intent and all other fact ids null and is
`incomplete/move_in_progress`. A running model item always requires selection
and intent, always has null relation, and admits only these ordered staged
prefixes:

```text
started null, terminal null, trace null       move_in_progress
started set, terminal null, trace null        move_in_progress
started set, terminal set, trace null         model_trace_pending
started set, terminal set, trace set          model_move_terminalization_pending
```

With exact live custody each is a canonical `running` prefix. Without that
custody the item remains structurally `incomplete` under its same staged reason
while the top-level classification is `outcome_unknown`; it is not `invalid`.
Terminal without started, trace without terminal, a relation on a running
Move, a role-forbidden fact, a missing mandatory completed/failed fact, or any
other shape makes the whole inspection `invalid/structural_invalid` with null
record. No page or partial invalid Move item is returned.
Pages are ordered by sequence and contain at most 256 items.
`observed_total` is a count-only value from that same snapshot;
`next_after_sequence` is null when no later row exists and otherwise equals
the last returned sequence. Pagination bounds materialization, not semantic
Move count. Inspection tests must prove 1,000 Moves without adding a Core
ceiling.

The inspection application operation and HTTP query interpret omitted
`after_sequence` as zero and omitted `page_limit` as 256. A supplied
`after_sequence` is a nonnegative non-Boolean signed-64-bit integer; a supplied
`page_limit` is a non-Boolean integer from 1 through 256. Invalid values reject
before reading. Every non-null inspection record contains this non-null page,
including an empty `items` tuple.

`computer.execute.operation_inspection.run_delegated.v1` contains exactly:

```text
schema_id, schema_version: 1
operation_id: requested canonical UUID
validation_state: valid | incomplete | invalid | unavailable
reason_code:
  operation_in_progress | operation_outcome_unknown |
  structural_invalid | inspection_unavailable | null
record: closed record below | null
```

The closed non-null record contains exactly:

```text
operation_id, invocation_id, job_id, run_id, move_id, move_sequence
delegation_id, delegation_scope_digest, allowance_ordinal
physical_resource_lock_id
binding_digest, policy_digest, limits_digest
plan_commitment, operation_request_commitment
state: intent_recorded | terminal_recorded
intent_event_id
terminal_event_id: UUID | null
provider_outcome: ADR-122 outcome | null
resource_quarantined: Boolean
```

For `valid|incomplete`, `record` is non-null, its operation id equals the outer
id, and its state/terminal-event/provider-outcome nullability is identical to
the canonical operation record. `resource_quarantined` is true exactly for
`intent_recorded` and false for `terminal_recorded`. A terminal record is
`valid/null`; an exact live intent-only operation is
`incomplete/operation_in_progress`; intent-only without live custody is
`incomplete/operation_outcome_unknown`.

For `invalid|unavailable`, `record` is null. A contradictory readable shape is
`invalid/structural_invalid`; a missing or incoherently unreadable operation
is `unavailable/inspection_unavailable`. The inspector never copies corrupt
partial fields into a response. Neither envelope variant contains raw request
or output.

An intent-only computer operation always yields the shared
`computer.execute.resource_quarantine.v1` projection. A direct intent blocks
the Run-delegated path and a Run-delegated intent blocks the direct path for
the same physical lock. While exact live custody exists, that projection is an
in-progress reservation and alias-dispatch barrier, not an unknown agent
outcome; loss of custody makes the same unresolved projection authoritative
quarantine and top-level `outcome_unknown`.

## 12. CLI And HTTP

The CLI exposes:

```text
agent-runs sequential-invoke
agent-runs sequential-approve
agent-runs inspect <job_id>
```

`sequential-invoke` accepts explicit agent and model selections; explicit
`memory_mode` with no Memory selector when disabled or the exact Recall,
Observe, and scope selectors when bound; one live resource; exact cwd; one or
more exact-executable or advertised-shell predicates with explicit approval
requirements; explicit computer allowance; explicit delegation lifetime; and
the text request. It prepares, presents, approves, consumes, and invokes in one
foreground process and uses no HTTP idempotency row. A per-operation predicate
uses the same controlling terminal for its later exact prompt.

`sequential-approve` accepts one challenge packet pasted through the verified
foreground controlling terminal, not argv, stdin redirection, file, or
environment input, and uses the no-echo rule in Section 5.3.
While `sequential-invoke` owns the foreground Run, a verified local interrupt
such as `SIGINT` submits the exact current-revision cancel request through that
same live application coordinator and performs no idempotency-registry write.
There is no standalone CLI cancel command: a newly launched process has a new
generation and cannot prove the private Run owner, worker handle, callback
channel, or provider-cancellation custody. `inspect` is metadata-only and
paged.

Authenticated HTTP exposes:

```text
POST /api/v1/shell/presenter-sessions
POST /api/v1/shell/session-reattachments
POST /api/v1/shell/session-reattachments/proofs
GET  /api/v1/agent-runs/sequential/composition-options
POST /api/v1/agent-runs/sequential/challenges
POST /api/v1/agent-runs/sequential/challenges/{challenge_id}/approval-decisions
POST /api/v1/agent-runs/sequential
GET  /api/v1/agent-runs/sequential/challenges/{challenge_id}/computer-operation-approval
POST /api/v1/agent-runs/sequential/challenges/{challenge_id}/computer-operation-approvals/{approval_id}/decisions
POST /api/v1/agent-runs/sequential/{job_id}/cancellations
GET  /api/v1/agent-runs/{job_id}
```

Presenter bootstrap requires the ordinary command bearer, exact Shell Origin,
and a bounded closed `agent.run.web_shell_presenter_bootstrap.v1` body
containing exactly `schema_id`, `schema_version=1`, and the canonical
43-character `handoff_code`. Another origin, any extra field, or a
missing/stale/reused code rejects before session creation. One atomic
process-local operation consumes the code and creates the memory-only session
before returning the Section 5.3 no-store session result. There is no generic
session-list, session lookup, bearer refresh, or plugin-facing route. Only the
exact one-use Section 5.3 reattachment registration and proof routes exist.

The HTTP challenge POST body is exactly
`agent.run.prepare_request.sequential_trusted_host.v1`, including its mandatory
nullable `presenter_session_id`. A non-null value is the exact request-bound
Web presenter root; Core resolves only that live session or its authenticated
rotation successor and keeps the root sealed in the prepared plan. Null selects
only the CLI presenter under Section 5.2. No cookie, bearer, Origin, singleton
count, or most-recent-session rule supplies an omitted or substituted selection.

ADR-147's authenticated durable-conversation turn submission additionally
requires one `Branespace-Presenter-Session-Id` header when it selects either
conversation-specific sequential Web profile from Section 2.1. A generic
sequential profile is never substituted for this path. The value is a
canonical UUID selector, not a credential. Core resolves only that exact live
session or its authenticated rotation successor, requires enough remaining
lifetime for the challenge plus delegation, and records the original request
selector in the accepted turn fact and projection. A verified successor proves
current liveness but is not substituted into the durable command or its
idempotency material. Missing, duplicate, malformed, expired,
wrong-generation, or otherwise unavailable selection rejects before durable
turn acceptance. The worker revalidates the recorded selector before prepare,
and preparation resolves that same root again at its custody boundary so a
concurrent authenticated rotation cannot substitute or strand it. It never
infers a session from singleton count, recency, bearer authority, or Origin.

Authority verification and bounded body limits precede deep parsing or
local-state work. Every body is manually bounded and closed. Raw origin,
actor, risk, provider facts, authority, presenter id/method/nonce/key, policy,
limits, worker, `max_moves`, token/cost/time budget, `approved`, `confirmed`,
or equivalent override fields reject. The exact presenter-session selector is
accepted only in the closed prepare body, ADR-147's durable sequential-turn
submission header, and the proofs/GET header named here.
The exact `decision` discriminant is accepted only in the two dedicated
presenter-proof DTOs and is never start authority.

The two approval-decision routes require the ordinary command bearer, exact
trusted Shell Origin, a separate live host-bootstrap presenter session, and
one matching one-use presenter proof. They use no `Idempotency-Key` and never
execute a Run or computer operation. Initial approval performs only the
Section 5.4 state change. Operation approval performs only the Section 9.3
approval state change and signals its already-live owner.

The live operation-approval GET is authenticated, no-store, and bound to the
outer challenge plus exact presenter session. It requires the single request
header `Branespace-Presenter-Session-Id` with one canonical UUID. Packet reads
require that selector to equal the current Run-bound presenter session id or
its authenticated rotation successor. The header is a selector, not a credential, and
is otherwise accepted only by ADR-147's durable sequential-turn submission;
absent, duplicate, malformed, or null values reject without session search.
A different selector permits only a content-free `none` response when the
same server-generation owner is live, its Run-bound presenter remains live,
and it proves no approval is pending. The explicitly supplied requester must
resolve as a live exact presenter with the same actor, authority scope, Shell
Origin, and host generation. An unknown, stale, expired, wrong-scope, or
wrong-generation requester remains unavailable. This performs no session
search, chooses no presenter, and grants no packet or decision authority.
When an approval is pending, a mismatched selector remains unavailable.
Closed or missing ownership remains unavailable; recorded uncertainty cannot
become `none` through this exception.
The GET returns the sole
transient packet only while that same server-generation coordinator owns the
pending callback. It exposes no challenge token, session key, or proof
material. No live owner returns metadata-only
`unavailable|outcome_unknown`; restart never reconstructs the packet. A
`local.http` plan containing any `per_operation` predicate must bind the
trusted Web presenter session at prepare. The out-of-process CLI approval path
remains eligible only when every predicate is `run_delegated`.

For this same-origin proxy GET only, an absent request `Origin` is admitted;
if `Origin` is supplied, it must exactly match the configured trusted Shell
Origin. Presenter bootstrap and both approval-decision POSTs still require the
exact trusted Shell Origin.

Only HTTP invocation and cancellation require `Idempotency-Key`, in separate
command namespaces. Invocation scope binds origin, HTTP authority scope,
challenge, exact profile/binding, plan commitment, and key. Its request digest
contains no goal or deterministic goal hash; the token-keyed plan commitment
already commits the exact transient request. Cancellation scope binds origin,
authority scope, job/run/delegation, expected current revision, and key without
content.

For both namespaces, normal key validation rejects every 43-byte ASCII value
matching the canonical challenge-token alphabet `[A-Za-z0-9_-]{43}` before
registry access. This domain separation prevents any canonical challenge token
from becoming a cancellation key even after its process-local bytes are lost.
Start additionally performs the exact token comparison below.

Web Run approval ordering is exact: authenticate command and presenter
sessions; verify exact Origin, bounds, closed decision, proof, packet MAC,
challenge snapshot, expiry, and path equality without mutation; then in one
transaction consume the target nonce by compare-and-swapping the challenge
from `prepared` to `approved` or to `invalidated/presenter_denied`; and
strictly read it back. Any verification failure leaves the challenge
unchanged. Transaction or readback uncertainty returns `outcome_unknown`,
never claims approval, and never starts or retries, although the state change
may have committed. Every response is `Cache-Control: no-store`.

HTTP start ordering is exact:

1. verify bearer authority, header/body bounds, closed packet shape, and the
   bearer/key collision rule;
2. prove the token MAC and immutable challenge snapshot without mutation,
   reject expiry and constant-time key/challenge-token equality, and derive
   the content-free start digest and registry scope;
3. atomically reserve a fresh key or classify a matching duplicate/conflict;
   every duplicate/conflict returns before challenge mutation, import, worker
   launch, or provider work;
4. only the fresh reservation may revalidate and atomically consume the
   challenge plus create Job, Run, and delegation;
5. strict Run-initialization readback must succeed before one worker launch
   and handshake;
6. run to a known terminal plus observation-lane result, strictly read it
   back, then finalize the idempotency row; and
7. return transient output only after finalization is strictly proven.

Proven pre-consumption rollback finalizes the fresh row as failed. A challenge
CAS loss under a different key launches no worker and requires one fresh
classification: a consumed challenge with a strictly validated running or
terminal lifecycle returns `already_running` or `already_terminal`; an
expired challenge returns `challenge_expired`; and an invalidated or other
proven no-lifecycle challenge returns `unavailable`. Each finalizes failed.
Inability to prove one of those shapes, initialization commit/readback
uncertainty, Run uncertainty, or idempotency-finalization uncertainty leaves
or conservatively treats the row as `in_progress`, returns
`outcome_unknown` with no output, and never redispatches.

HTTP cancellation uses the same authenticate/validate/digest/reserve-or-
classify discipline in its independent namespace. Only its fresh winner may
perform the expected-revision CAS from Section 11. Matching duplicates return
before another cancellation signal; known cancellation terminalization is
strictly read back, followed by the mandatory terminal observation lane, before
finalization. A stale expected revision or CAS loss uses Section 11's fresh
classification. `cancellation_in_progress`, `revision_conflict`, or
`already_terminal` sends no cancellation signal, finalizes the fresh row as
`failed`, and returns that exact state. Any CAS, terminal, observation, or
finalization uncertainty keeps the row `in_progress`, returns
`outcome_unknown`, and never calls a provider again.

Fresh-row disposition is exact. In the start namespace:

```text
succeeded                                      completed
failed | cancelled                             failed
already_running | already_terminal             failed
challenge_expired after fresh reservation      failed
proven pre-consumption rollback or unavailable failed
outcome_unknown or finalization uncertainty    in_progress
```

In the cancellation namespace:

```text
cancelled                                      completed
cancellation_in_progress | revision_conflict   failed
already_terminal                               failed
proven no-effect rollback or unavailable       failed
outcome_unknown or finalization uncertainty    in_progress
```

In bound mode, the effect-owning start `succeeded|failed|cancelled` rows and the
terminalizing cancellation `cancelled` row may finalize only after the
observation rule in Section 10. Disabled mode has no observation wait and
finalizes with lane `disabled`. Metadata-only `already_terminal` never invokes
or waits for an observer; it reports the current durable lane and finalizes
failed. A command
rejected before fresh reservation, a duplicate, or an idempotency conflict
creates or changes no row. Every state not admitted by the table for that
namespace is invalid. Same-key replay of `completed`, `failed`, or
`in_progress` returns `duplicate_completed`, `duplicate_failed`, or
`duplicate_in_progress` respectively.

The HTTP verifier rejects an idempotency key equal to the live raw bearer
token, its complete `Bearer ...` presentation, or—on start—the exact canonical
challenge token through verifier-owned constant-time collision predicates.
The bearer token and its presentation are never passed to application
services, persisted, hashed for this check, or exposed. The challenge token
crosses only inside the closed challenge packet into the exact
challenge-affine coordinator and its private parent Run session for plan and
operation HMAC verification. It never reaches the idempotency registry,
provider, worker, durable state, inspection, diagnostics, or logs. The
challenge-token comparison occurs only after strict canonical decoding and
before idempotency reservation; neither collision check creates a separate
secret hash.

Matching duplicates return metadata only and never spawn a worker, call a
role, replay final text, or rerun Memory observation. A new key cannot reuse a
consumed challenge, escape a revoked/exhausted delegation, or bypass physical
quarantine. HTTP disconnect, task cancellation, broken output, or response
serialization never redispatches or implicitly cancels. Explicit cancellation
is required.

Duplicate projection is namespace-specific and exact. `duplicate_in_progress`
performs one bounded coherent metadata read and sets `lifecycle_present=true`
if and only if that read proves the registry row's exact canonical lifecycle;
otherwise it is false. A start duplicate retains the exact validated
challenge/invocation pair even when no lifecycle is proven. A cancellation
duplicate has null challenge id and, when no lifecycle is proven, all lifecycle
ids null. `duplicate_completed` requires one strict canonical terminal
lifecycle read; failure to prove it returns `unavailable`, never a malformed
completed duplicate. `duplicate_failed` performs no lifecycle projection and
has all ids null. None of these reads accesses an owner, worker, provider,
token, request content, or transient output.

Every HTTP response and error uses `Cache-Control: no-store`. Provider
exceptions, worker details, idempotency keys, private handles, and unrelated
or long-lived secret values never appear. Intentional transient sensitive
responses are limited to: the one presenter session key in its bootstrap
result; the reattachment key in registration; the fresh command, presenter,
and replacement reattachment material after one valid proof; the challenge
token plus raw request/cwd/predicates in the prepare result; and the exact
executable/arguments/cwd in a live operation-approval packet. Each reaches
only its exact trusted recipient, is no-store, bounded, never logged or
persisted as raw text, and is unavailable through inspection or duplicate
projection. Start/cancel results, approval decision results, duplicates,
inspection, diagnostics, and errors carry none of them.

`agent.run.sequential.command_result.v1` has exactly:

```text
schema_id, schema_version: 1
state
lifecycle_present: Boolean
challenge_id: UUID | null
invocation_id: UUID | null
job_id: UUID | null
run_id: UUID | null
delegation_id: UUID | null
reason_code
duplicate_state: in_progress | completed | failed | null
resource_quarantined: Boolean
response: agent.run.sequential.response.v1 | null
observation_lane_state:
  disabled | in_progress | succeeded | failed |
  outcome_unknown | not_recorded | null
```

The closed states are:

```text
command_denied
unavailable
challenge_required
challenge_expired
approval_denied
duplicate_in_progress
duplicate_completed
duplicate_failed
idempotency_conflict
already_running
cancellation_in_progress
revision_conflict
already_terminal
cancelled
failed
outcome_unknown
succeeded
```

The discriminated-union matrix is exact:

| State | `lifecycle_present` | `reason_code` | `duplicate_state` | Response | Observation |
| --- | --- | --- | --- | --- | --- |
| `command_denied` | false | `authority_denied` | null | null | null |
| `unavailable` | false or true | `unavailable` | null | null | null when false; current lane when true |
| `challenge_required` | false | `approval_required` | null | null | null |
| `challenge_expired` | false | `challenge_expired` | null | null | null |
| `approval_denied` | false | `approval_denied` | null | null | null |
| `duplicate_in_progress` | false or true | `duplicate_in_progress` | `in_progress` | null | null when false; current lane when true |
| `duplicate_completed` | true | `duplicate_completed` | `completed` | null | terminal lane, not `in_progress` |
| `duplicate_failed` | false | `duplicate_failed` | `failed` | null | null |
| `idempotency_conflict` | false | `idempotency_conflict` | null | null | null |
| `already_running` | true | `already_running` | null | null | mode lane |
| `cancellation_in_progress` | true | `cancellation_in_progress` | null | null | mode lane |
| `revision_conflict` | true | `delegation_revision_changed` | null | null | mode lane |
| `already_terminal` | true | `already_terminal` | null | null | current terminal lane |
| `cancelled` | true | exact cancellation reason | null | null | terminal lane, not `in_progress` |
| `failed` | true | exact failure reason | null | null | terminal lane, not `in_progress` |
| `outcome_unknown` | false or true | `outcome_unknown` | null | null | null when false; current lane when true |
| `succeeded` | true | null | null | non-null | terminal lane, not `in_progress` |

When `lifecycle_present=true`, `invocation_id`, `job_id`, `run_id`, and
`delegation_id` are all non-null and `observation_lane_state` is the exact
non-null current lane from Section 10. Every lifecycle-present start-namespace
result has its exact non-null challenge id; every cancellation-namespace
result has null challenge id. When `lifecycle_present=false`, Job, Run, and
delegation ids and `observation_lane_state` are null. In the start namespace,
`challenge_required|challenge_expired|approval_denied` and
`duplicate_in_progress` carry the exact non-null challenge/invocation pair;
all other states have both null. Every lifecycle-absent cancellation result
has both challenge and invocation ids null.

For every lifecycle-present disabled-mode row, `mode lane` and every other
observation cell is exactly `disabled`. For bound mode, `mode lane` is
`not_recorded` and all other cells retain the Section 10 bound-lane grammar.
No lifecycle-absent result may use `disabled`.

`already_running` is the exact fresh different-key start loser after its
challenge CAS observes the winner's strictly validated running lifecycle; that
loser's idempotency row finalizes failed and it never launches. Its same-key
retry is `duplicate_failed`. If the winner is already terminal, the row is
`already_terminal` instead and has the same failed/retry disposition.
`cancellation_in_progress` is the exact fresh cancellation whose validated
Job/Run remain running but whose delegation is already `revoked`; it sends no
second cancellation signal and finalizes its idempotency row as `failed`.
`revision_conflict` is the exact fresh cancellation whose validated Job/Run
remain running while an `active|exhausted|expired` delegation has a different
revision from the request; it likewise sends no signal and finalizes failed.
Their same-key retries are `duplicate_failed`. All four race/no-op states are
lifecycle-present and metadata-only.

`lifecycle_present=true` means that one exact lifecycle was strictly read and
validated for this result. False means that no lifecycle is proven to this
response; for `unavailable|outcome_unknown` it does not assert that creation
rolled back or that no lifecycle exists. Those two states select true only
when the strict read is available and otherwise select false.

For every lifecycle-present row, `resource_quarantined` is true exactly when
the result's coherent metadata snapshot proves any canonical shared quarantine
projection for the bound physical lock, whether owned by this Run or an
unrelated operation. That flag alone does not change the command state.
Pre-lifecycle rows have false. False means only that canonical quarantine was
not proven to this response; it never authorizes resource reuse. Every new
admission independently queries the shared quarantine authority. Only the
first live `succeeded` result carries transient output. Duplicates and every
other state are metadata-only.

## 13. Required Conformance

### 13.1 Architecture and registration

- The existing model-only and Memory-aware profiles remain byte- and
  behavior-compatible.
- The two conversation-v1 packages independently reproduce Section 2.1's
  first-published component/package vectors and still reject padded or
  whitespace-only prior-message text. The current text-v4/contextual-v5 pair
  admits the host's v2 count and coverage digest, rejects inline messages,
  and preserves free-form prior text in the authorized host source. Contextual
  v5 receives exact artifact blocks only through Core-private callback custody.
- The live source catalog contains no conversation-v1, tool-capable v2/v3, or contextual-v4
  package. Historical validation accepts only Section 2.1's complete immutable
  recorded vectors and is unreachable from provider registration,
  compatibility, presets, preparation, dispatch, authority, or retry. The
  separate generic sequential/contextual v1 packages remain live and exact.
- Current managed-standard presets use family
  `agent.run.composition_preset.sequential_trusted_host.v4` and only the
  text-v4/contextual-v5 profile pair. Families v2/v3 remain historical. A deterministic managed-default
  upgrade is one canonical compare-and-swap event sequence after all exact
  bound providers are current and ready; custom, ambiguous, stale, and partial
  states remain unchanged and unavailable.
- No provider is eligible until the later exact ADR-117 package, four
  independently reproduced digests, matching ADR-118 sidecar, pins, and
  complete conformance evidence exist. Once published, only that exact
  provider/package/sidecar/worker-handler intersection is eligible.
- The combined registration declaration materializes exactly one host-fixed
  runtime requirement and one exact worker-handler facet; duplicate,
  separately contributed, or handlerless recipe declarations are ineligible.
- Child-handshake tests prove the exact callable/signature rules; every
  mismatch closes as known `worker_launch_failed` before semantic IPC, never as
  parent-process inspection or provider readiness. It creates no agent Move or
  Recall/model/computer callback. Bound mode still runs its mandatory
  post-terminal Observe lane exactly once on the live known-failure path;
  disabled mode performs no Memory work and reports `disabled`.
- The runtime requirement reproduces the exact ordered two-entry accepted
  ADR-122 computer-contract tuple and digest.
- The dynamic handler module never loads or executes in the parent process.
- No production source adds a generic role/capability invoker, service locator,
  provider discovery, generic Run delegation, generic isolated-plugin runtime,
  worker pool, scheduler, checkpoint, lease, or recovery engine.
- Core and the agent package contain no provider-specific OpenAI, Ollama,
  Memory-strategy, or local-computer implementation.

### 13.2 Binding and authority

- Multiple installed providers coexist; the exact agent, model, and computer
  identities always bind, while Memory binds only as the correlated exact pair
  in bound mode. There is no sole-candidate fallback.
- The agent/model plugins differ, and every repeated model callback reaches
  only the one bound ADR-116 terminal leaf provider and model.
- The profile-scoped options projection is sanitized, non-authorizing, and
  absent from the worker. Saved agent-plugin/UI defaults remain inert; every
  Run selection is independently host-resolved and sealed.
- Every `memory_mode`/nullable-field half-pair rejects before Job creation.
  Bound Recall/Observe share one exact plugin/artifact and explicit scope; one
  challenge-affine owner carries their exact prepared ADR-121 coordinations.
  Recreated, copied, stale-generation, lost-owner, or second-preflight paths
  cannot create a Job or invoke either lane.
- Disabled mode is proved with a valid installed, active, and otherwise
  authorized Memory plugin present: the host performs zero Memory resolution,
  provider-options query, preflight, pin read, grant use, disclosure, callback,
  Move, fact, handle, observation, retention, or Memory-related model cost.
- In bound mode, host-fixed Memory recipient, downstream-flow, policy, limits,
  and dependency identities are reproduced independently of provider code,
  settings defaults, or registry order.
- Every package/reference/sidecar/artifact/grant/active-generation/resource
  intersection is exact and generation-coherent.
- A prepared bound-Memory owner abandoned at a stalled approval prompt is
  deadline-revoked without Job/Run/delegation creation. Deterministic
  expiry-versus-consumption and stale-timer-versus-successor races prove that
  exactly one tuple-gate winner acts and the loser is an exact no-op.
- The fixed output-destination identity is reproduced across binding, plan,
  authority, policy, delegation, worker plan, and intent; possession of its
  literal alone authorizes nothing.
- The warning proves `trusted_local_plugin` / worker containment `none` and
  says mediated predicates and allowance do not constrain direct worker OS
  access; it discloses automatic unredacted bound computer-result flow and the
  selected Memory mode, including possible original-input retention only when
  bound.
- No raw request, provider result, or plugin field can override a binding,
  risk, authority, limit, route, resource, Memory mode, or destination.

### 13.3 Dynamic behavior and Moves

- Zero, one, two, seventeen, and one thousand sequential Moves complete with
  no Core cardinality ceiling.
- The first-party external engine proves that absent plugin-owned `max_moves`
  maps internally to `None` and that an explicit finite positive integer works
  through its own validated settings schema. Explicit JSON null rejects.
  Core-owned schemas, vocabulary, durable agent facts, and source remain free
  of `max_moves`, Move-limit, token, cost, inference-cost, and agent-time
  policy; generic settings custody treats the key as opaque.
- Task/subtask evaluation, semantic verification, critique, retry/replanning,
  and completion judgment remain engine behavior using ordinary callbacks.
  No Core schema, Move, role, or lifecycle state interprets those decisions.
- Bound Memory recall is attempted at most once over the original input.
  Disabled recall or a Memory layout entry is fatal before any Move or effect.
  Model and computer callbacks may alternate and repeat while their exact
  authorities remain live.
- Original input is exactly the ordered text tuple from `request["goal"]`;
  metadata, recalled content, transcript, generated output, transient blocks,
  and computer content never enter bound Recall or Observe; disabled mode
  discloses the tuple to no Memory role.
- The branespace-free handler ABI proves immutable mapping/tuple access, exact
  callback signatures, one-to-one opaque handles, layout uniqueness, closed
  generation maps, and closed provider-free callback results.
- Maximum-valid nested Memory, model, and two-stream ADR-122 computer results
  fit their size-shadow/wrapper and complete IPC-frame ceilings; one-byte-over
  and envelope-overhead cases reject after the effect but before disclosure,
  without truncation.
- A contract-valid leaf-model response with omitted optional `stop_reason`
  maps to explicit null in the worker result; no stop reason is synthesized.
- One active Move, contiguous sequence, strict per-Move intent, terminal
  facts, relation, and readback hold at every callback.
- Known empty/negative role observations complete a Move. Provider/protocol/
  structural failures are fatal and never produce later Moves.
- Retained, reentrant, concurrent, cross-thread, cross-Run, stale-handle,
  duplicate-ordinal, and trailing-frame use is side-effect-free after the
  first fatal classification.

### 13.4 Delegation and computer effects

- Challenge preparation/approval/consumption, both presenter pairs, exact CLI
  phrase, Web proof, TTY/Origin/session refusal, expiry, invalidation,
  replacement, count bounds, and token/proof non-persistence match the closed
  state machine.
- An HTTP-prepared packet is approved out of process using only its exact
  request/safe descriptor and the durable content-free challenge snapshot.
  Every reconstructed plan field and descriptor digest matches without
  mounting or resolving the server generation; maximum-valid packet,
  prepare-result, and complete approval-decision wrappers fit their distinct
  canonical and HTTP ceilings.
- The trusted Web Shell renders approval in host-owned chrome after genuine
  user activation. Its separate five-minute launch-fragment handoff, one-use
  redemption, eight-hour generation-bound session, non-extractable client key,
  exact HMAC proof, Origin binding, and no-store behavior are proved without
  changing ADR-042's command-bearer response. Reload loses the old command and
  presenter material; the distinct non-extractable reattachment key proves
  one-use rotation into fresh in-memory material without listing sessions,
  approving a target, or mutating a Run. Wrong-Origin, expired, replayed,
  storage-unavailable, and Core-restarted cases fail closed. Plugin UI and raw
  bearer clients receive no presenter material or approval RPC.
- Different-key start races prove that challenge consumption plus lifecycle
  initialization is one launch fence and that no losing request imports or
  starts a worker. A loser maps exactly to lifecycle-present
  `already_running` or `already_terminal`.
- Allowances above the former ceiling of 16 and lifetimes above the former
  ceiling of 3,600 pass when they fit explicitly configured current policy,
  exact representation and presenter/deadline requirements. Under-policy and
  exact-policy requests pass; over-policy requests reject without clamping.
- Zero, negative, fractional, Boolean, `None`, non-finite and lossy values
  reject before lifecycle. Direct preparation still requires both fields;
  ordinary omission follows Section 5.2's captured-current-policy rule.
- Numeric and timestamp overflow reject before lifecycle/effects, with no SQL
  constraint surprise or rounded authority. Historical v1 readback remains
  16/1800, old explicit snapshots keep their exact values, and changing policy
  never expands an already sealed grant or request. Predicate count 17 remains
  invalid independently of a computer allowance greater than 16.
- Every executable/shell/cwd predicate bypass, descriptor drift, shell
  misclassification, duplicate executable admission key, multiple match, and
  Unicode/path ambiguity fails before T0 or T1.
- Run-delegated predicates proceed without later prompts. Every per-operation
  predicate creates at most one pending approval before T1; exact approval is
  consumed atomically with T1, while denial/expiry/cancellation creates no
  Move, allowance, intent, lock, or computer effect and follows its exact
  fatal/cancelled outcome. Approval replay, request widening, stale revision,
  owner loss, presenter mismatch, and restart never execute.
- Every computer intent and terminal reproduce the same token-keyed
  per-operation request commitment while raw request and predicate values
  remain process-local.
- Revocation/admission races at every barrier prove the T1 linearization rule,
  unique ordinals, no refund, and no post-revocation admission.
- Direct and agent operations race across provider aliases and prove one
  physical lock and one shared quarantine domain in both directions.
- A proven unrelated live or unresolved shared projection at computer T1
  creates no Move, reservation, intent, or effect and closes the Run with
  outer reason `computer_resource_unavailable`; its sole callback-error frame
  uses `role=computer_execution, reason=unavailable`. Read or closure
  uncertainty is `outcome_unknown`.
- Every T1/T2 rollback, commit uncertainty, readback uncertainty, provider
  crash, supervisor loss, response invalidity, cancellation ambiguity, and
  worker loss proves zero retry and correct quarantine. After T1, every failure
  outside one contract-valid ADR-122 response remains intent-without-terminal;
  no failed computer tail or known failure closure is manufactured.
- T2 commit/readback uncertainty performs no second durable mutation and keeps
  only process-local conservative quarantine. Fresh inspection accepts either
  exact durable branch—intent-only shared quarantine or fully committed T2—
  without rewriting one into the other; the Run remains `outcome_unknown`.
- Every known schema-valid ADR-122 response completes exactly one T2, terminal
  fact, operation, and Move and clears the active operation before strict
  readback, including when cancellation already selected `revoked`. Raw
  response content remains transient.
- The serialized delivery gate proves two branches: delivery first returns the
  byte-for-byte response exactly once with DTO state
  `active|exhausted|expired`; revocation, callback freeze, or worker death
  first emits zero success/error frames and discards the response after T2.
  Cancellation wins after T1, after T2 commit, after strict readback, and
  immediately before enqueue each prove one durable terminal/Move, preserved
  `revoked`, and zero frames. No branch uses output-specific approval, grant,
  redaction, or classification.
- On a delivered branch, computer -> model -> computer loops can reuse
  response-derived transient text only through the exact bound
  model/provider/egress and its ordinary current model authority.
- No host-mediated API can send computer output to Memory, another model,
  another plugin/agent, durable content/artifact storage, or an external
  message destination. Invalid, oversized, uncertain, or unread-back results
  never reach the worker.

### 13.5 Worker, cancellation, HTTP, and restart

- Worker handshake identity, clean-exec artifact loading, one-in-flight frames,
  normal close/reap, TERM/KILL fallback, parent death, malformed/truncated/
  duplicate/trailing frames, and competing-reaper loss are covered.
- A final frame followed by a hang or wrong exit never becomes success.
- Cancellation before a callback, during model or bound-Memory work, during a
  pending operation approval, and during every computer phase never admits
  later work or overclaims cleanup.
- Foreground CLI interrupt cancels only through the exact live
  `sequential-invoke` coordinator. A new CLI process exposes no cancel command
  and cannot terminate, resume, or claim a prior Run; authenticated HTTP
  cancellation succeeds only inside the owning server generation.
- Cancel-first versus callback-first races for bound Memory, model, operation
  approval, and computer callbacks prove the shared delegation-revision
  linearization point and the same process-local delivery gate held through
  frame enqueue or freeze/revocation.
- A fresh cancellation against a still-running revoked delegation returns
  lifecycle-present `cancellation_in_progress`, sends no second signal,
  finalizes its fresh row as `failed`, and maps a same-key retry to
  `duplicate_failed`.
- Initial stale revisions and every cancellation CAS loss classify from one
  fresh read. A canonical terminal lifecycle is `already_terminal` without an
  owner. For nonterminal lifecycles with the current owner/generation and no
  prior uncertainty, another live `active|exhausted|expired` revision is
  `revision_conflict` and revoked is `cancellation_in_progress`; quarantine,
  nonterminal owner/generation loss, or prior uncertainty is
  `outcome_unknown`. The first three known states finalize failed and replay
  as `duplicate_failed`; every branch sends no signal.
- HTTP command authority cannot approve. The two dedicated approval routes
  additionally require exact host-owned presenter session/proof and mutate only
  approval state; raw Boolean self-approval rejects. Prepare and approval use
  no idempotency key; start/cancel require separate keys. Bearer-key and start
  challenge-token/key collisions, canonical-token-shaped keys, duplicate
  suppression, disconnect, no-store, exact reserve/initialization/finalize
  ordering, namespace-specific dispositions, finalization uncertainty, and
  metadata-only duplicates are proved.
- Duplicate tests prove the exact bounded lifecycle read: in-progress is
  lifecycle-present only with a canonical root, completed requires that root,
  failed projects none, start retains only its specified challenge/invocation
  ids, and every cancellation duplicate has null challenge id.
- Fresh-process inspection is bounded and paged, never resumes, never invokes
  a provider or observer, and correctly classifies completed, failed,
  cancelled, running, outcome-unknown, invalid, and unavailable prefixes.
- Pending-operation inspection and live packet query reproduce only the exact
  current owner/session. Owner or generation loss never re-presents, approves,
  resumes, or executes the request.
- A structurally invalid Move makes the aggregate inspection
  `invalid/structural_invalid` with null record; no partial invalid Move item is
  emitted. Run-delegated operation inspection likewise uses a null-record
  `invalid|unavailable` envelope, while only canonical terminal or intent-only
  records appear in `valid|incomplete` envelopes.
- Every command-result union row proves its exact lifecycle-id nullability,
  reason, duplicate state, quarantine flag, response, and observation lane;
  lifecycle-present rows always report the non-null current lane and
  lifecycle-absent rows always report null.
- Disabled lifecycles always report observation lane `disabled`; bound
  lifecycles never do. No disabled Run waits for or invokes an observer.

### 13.6 Content and regression

- Goal, prompt, transcript, model output, Memory text/vector/score/item id,
  computer executable/arguments/cwd/output, challenge token, ordinary content
  digest, presenter session key/proof material, approval activation MAC,
  secret, provider body/exception, private handle, worker recipe/PID, and
  bearer-token sentinels are absent from Core-managed SQLite/state, Core
  events, relations, traces, inspection, errors, diagnostics, and Core logs as
  content artifacts of this profile. Content-free presenter-session ids remain
  in the exact schemas above. ADR-121's selected plugin may independently
  retain the original input and Memory items in its own private database under
  its sealed policy.
- Ordinary HTTP idempotency keys occur only in the bounded ADR-040 registry and
  are absent from events, relations, traces, inspection, errors, diagnostics,
  and Core logs. Keys equal to bearer material or shaped/equal to a challenge
  token are rejected and remain absent from the registry too.
- In bound mode, post-terminal Memory observation remains host-coordinated: the
  live owner
  attempts it exactly once for every live known-terminal path before the
  effect-owning start or terminalizing cancellation winner finalizes or
  returns. A crash may omit it but then that winner remains
  `outcome_unknown`/in-progress; metadata-only results, duplicates, and restart
  never redispatch it. It creates no agent Move and never changes the agent
  terminal result.
- Observation tests prove acknowledged claim commit and confirmed cleanup precede
  owner claim or disclosure, the sole terminal transaction and exact receipt
  validation under its native writer
  follow the one ADR-121 fan-out, exact Memory fact ids and nullability match
  the terminal state, both events use `kernel.agent.runtime` and the same
  selected agent-plugin actor, and neither transaction is replayed after
  uncertainty.
  A durable claim without a terminal fact becomes `outcome_unknown` after
  owner loss; known pre-effect authority denial or unavailability becomes
  `failed` with both Memory fact ids null.
- The Observe lane proves exact invocation correlation and all
  `in_progress|succeeded|failed|outcome_unknown|not_recorded`
  classifications. Known failure and cancellation preserve the prepared
  Observe coordination until its one claim; agent outcome uncertainty never
  invokes it.
- Disabled mode proves lane `disabled` for every canonical lifecycle, zero
  claim/terminal fact, zero finalization wait, and structural rejection of any
  Memory fact.
- The full ADR-115/116/121/122 regressions, project architecture checks, native
  computer-provider tests, external agent/Memory/provider gates, and
  CLI/authenticated-HTTP live smokes pass against exact clean pins.

ADR-123 acceptance makes this architecture and companion current authority; it
does not make the profile production-eligible. The exact ADR-117 manifest
package and four independently reproduced digests now exist. The external
`ai.branespace.core.agentic_engine` `0.3.0` source candidate declares the
matching reference, ADR-118 sidecar, and worker-only handler identity and adds
one closed private computer -> model -> computer strategy. Its exact staged
source completes three ordered just-in-time Moves through current Core without
importing Core or another plugin.

Core now exposes the same coordinator through the accepted production
`agent-runs sequential-invoke` and `agent-runs sequential-approve` commands,
sequential inspection dispatch, authenticated local HTTP route family, and
host-owned Web Shell presenter handoff/session/proof path. The shared
transport-neutral service retains real one-use initial consent, exact
per-operation consent, atomic challenge/Job/Run/delegation consumption,
content-free T0 custody, atomic computer T1 admission, exactly one ADR-122
supervised attempt, atomic known-response T2, serialized one-shot delivery,
fail-closed cancellation and quarantine, and non-resuming inspection.

That implementation clears the public Core surface gate only. The profile is
not production-eligible until the external Agentic Engine, a real leaf
model/provider, and the real macOS current-user computer provider operate
together against final exact clean Core and plugin pins, and the complete
scoped conformance matrix and external review pass. Source candidates, public
surfaces, exact proofs, pins, and test matrices remain conformance evidence;
none is release authority by itself.

## Request-limited Web Shell command approval (2026-11-25)

An explicit request-scoped decision signs a distinct computer target kind and
the exact original approval commitment. The live presenter may remember the
reviewed command on its exact Run, generation, delegation, predicate,
resource, principal and output flow. The contract, executable, argument vector
and working directory must match. Fresh T0, presenter, cancellation, T1,
deadline and allowance checks apply to every invocation. Consent becomes
usable after its acknowledged decision and consumption. Each repeat stores a
content-free receipt pointing to the original signed choice in the same approval
transaction. A presenter rotation requires a new choice. Denial, closure and
uncertain outcomes cannot create or restore it.

A separately signed folder choice binds the reviewed absolute directory, computer,
live request and presenter. The executing provider must enforce containment at
open time for every path component. The grant covers directory entries and local
acquisition of file bytes. Model disclosure, edits, commands and paths outside
the directory require their own approval. The signed target is
`computer_folder_for_request`. The local POSIX provider explicitly opts into
no-follow file acquisition. A basic directory listing uses a fixed, isolated
argv program that opens each path component with `O_DIRECTORY | O_NOFOLLOW`
and enumerates the opened directory. The exact program and folder are bound by
the command commitment. Legacy exact-command signatures retain their original meaning.
