# iMessage R&D verification

## Catalog preparation uncertainty during pairing — 2026-09-27

After removing an old pairing, the user reported an unknown tool refresh while
reviewing its replacement. Read-only canonical inspection confirmed revocation,
an expired but successful latest catalog, and ready OAuth authorization with
settled successful refreshes. These facts do not identify the original HTTP
failure; the browser no longer retained its request details. No live pairing,
credential or message was changed during diagnosis.

Disposable HTTP reproduction found that an expired review rejected before OAuth
refresh or catalog reservation returned generic 503, which the Shell correctly
treated conservatively as an unknown mutation. That exact initial gate now
returns existing 409 conflict, while explicit uncertainty and all later OAuth
or catalog failures retain their original treatment. A separate regression
reproduced the Shell incorrectly retaining uncertainty for the exact command's
`unavailable/not_started` result after confirmed reservation rollback. It now
reports a recoverable failure and allows a later explicit attempt. Neither fix
retries automatically or relaxes the pending-operation fences.

The channel bridge also stops labelling failed tool preparation as an uncertain
channel action: the channel command has not been dispatched. The panel explains
that pairing or connection review did not start, retains the user's choices,
and clears that error after a later successful explicit review. Catalog
uncertainty stays in its existing owner; fresh independently admitted metadata
can support a new review without attributing success to a lost request. Actual
uncertain channel effects keep their persistent warning.

Focused commands (repository root unless marked otherwise):

```sh
# From shell/web:
npm run test:interaction -- src/bridge/functionTools/profiles/functionToolCatalogReadiness.test.ts src/bridge/plugins/channelSetupClient.test.ts src/host/system/channels/ChannelSetupPanel.interaction.test.tsx
npm run typecheck
# From the repository root:
.venv/bin/python -m unittest tests.integration.extensions.mcp_gateway.commands.test_http_catalog_recovery -v
.venv/bin/python -m unittest \
  tests.integration.extensions.mcp_gateway.catalog.test_catalog_discovery.CatalogDiscoveryTests.test_missing_grant_and_invalid_origin_fail_before_dns_or_reservation \
  tests.integration.extensions.mcp_gateway.commands.test_discovery_commands.CatalogDiscoveryCommandTests.test_in_progress_retry_and_conflicting_or_stale_intents_never_dispatch_again \
  tests.integration.extensions.mcp_gateway.commands.test_discovery_commands.CatalogDiscoveryCommandTests.test_lost_completion_acknowledgement_withholds_contents_and_retry_is_metadata_only -v
.venv/bin/python -m unittest tests.integration.extensions.mcp_gateway.commands.test_discovery_commands.CatalogDiscoveryCommandTests.test_failed_reservation_rolls_back_command_and_operation_before_explicit_retry -v
.venv/bin/ruff check branespace/app/services/governance/connections/catalog/discovery.py tests/integration/extensions/mcp_gateway/commands/test_http_catalog_recovery.py
.venv/bin/ruff format --check branespace/app/services/governance/connections/catalog/discovery.py tests/integration/extensions/mcp_gateway/commands/test_http_catalog_recovery.py
```

All **94 focused tests pass**: 87 frontend tests, three new HTTP tests and four
existing backend regressions. TypeScript, Ruff and formatting pass. One rollback
test initially could not bind its disposable loopback server inside the sandbox;
the permitted rerun passed. The expired-review reproduction and Shell rollback
regression failed before the corrections. Independent review found no material
issue. The skill's default structure checker passes on the five affected source
and test directories (catalog, Profile bridge, plugin bridge, channel panel and
MCP command tests); only generated Python cache directories were excluded.

A separate disposable probe ran the existing successful proactive OAuth catalog
refresh scenario through `discover_command(local.http)` rather than direct
discovery and passed. Normal token rotation preserves the authorization binding;
the original review deadline remains finite. This does not prove which failure
occurred in the user's attempt.

This is focused R&D, not release qualification. No full product suite or native
iPhone pairing was run. Restart Core and reload the Web Shell to activate both
parts, then make a new explicit pairing review. No plugin reinstall is needed.

## Changed Profile pairing recovery — 2026-09-27

The user reported a paused connection whose **Review and enable** action said
the Profile changed without offering a recovery path. The pairing retained the
previous Profile revision, as required; enablement cannot adopt a new revision.
Focused bridge and rendered-panel regressions reproduced the generic error and
missing recovery action before the change.

The Shell now identifies a changed revision only when its bounded catalog
contains the same Profile identity at a different revision. It shows an inline
explanation and **Pair again** instead of the unusable enable action. The user
confirms removal first. Only a successful response containing the exact route,
unchanged configuration, next revision and revoked state opens the replacement
draft. The current Profile and conversation type are suggested; destination
metadata and all three consents reset. Reading the chat list, selecting the chat,
reviewing pairing and enabling permissions remain explicit. The old local
conversation survives, and the new pairing starts a fresh one.

Generic success, failed or uncertain removal, missing or mismatched route facts,
catalog omission and late completion after closing cannot advance that recovery
or repeat removal. The bridge also gives actionable re-pairing guidance before
tool discovery when it observes the exact Profile mismatch. A missing Profile
in the bounded list is not treated as proof of a change. Existing backend
commands and ADR-170 authority remain unchanged; no rebind operation or new
permission was introduced.

Final focused commands:

```sh
# From shell/web:
npm run test:interaction -- src/host/system/channels/ChannelSetupPanel.interaction.test.tsx src/bridge/plugins/channelSetupClient.test.ts
npm run typecheck
# From the repository root:
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -m unittest tests.integration.governance.channels.test_setup_workflow tests.integration.governance.channels.test_setup_service.SetupServiceTests.test_revoke_completion_loss_never_returns_a_confirmed_route_or_replays
.venv/bin/ruff check tests/integration/governance/channels/test_setup_service.py tests/integration/governance/channels/test_setup_workflow.py
.venv/bin/ruff format --check tests/integration/governance/channels/test_setup_service.py tests/integration/governance/channels/test_setup_workflow.py
```

All **47 focused tests pass**: 44 panel/bridge checks in 2.39 seconds and three
backend checks in 47.122 seconds. TypeScript, Ruff, formatting and scoped
structure/diff checks pass. The installed-plugin HTTP rehearsal uses a simulated
native helper and real disposable Profile, route, session and grant owners. It
proves stale enablement is rejected, explicit removal and fresh pairing recover,
enablement remains separate, and the old session is unchanged. The recovery
case makes no model call or send. Injected listener-stop and journal-completion
failures preserve canonical revocation without false confirmation or replay.
An intermediate import failed during a concurrent unrelated source move; the
final backend run above completed after the source settled. Independent review
of the UI/bridge change found no material issue.

This is focused R&D, not release qualification. No full product suite or native
iPhone recovery was run, no live pairing was changed, and no plugin artifact was
rebuilt. Reload the Web Shell and reopen the module to use the new recovery UI.

## Remote task preflight and expired MCP readiness — 2026-09-27

The user confirmed a successful native phone greeting and reply, then reported
that a Downloads-folder request could not start. Read-only inspection of the
correlated canonical metadata found that selected MCP readiness expired at
09:55:39.832 Europe/Prague; the request was rejected at 09:56:04.806, before a
durable turn claim or computer action. The paired Profile, computer selection
and phone-approval setting remained present. The worker prepared the Profile
without the new-task catalog preflight already available to the trusted Shell.

Under the user-approved ADR-159/170 amendment, a fresh admitted remote task now
refreshes expired or nearly expired selected catalogs through the existing
catalog operation owner. Private custody binds the exact route, message,
unchanged Profile and saved selection. It retains remote provenance and existing
catalog grants; public remote catalog commands remain inadmissible. Duplicate
lookup precedes preflight, and Profile preparation and turn claim follow it.
Fresh readiness makes no discovery request. Changed tools, revoked authority,
pending or uncertain discovery and route/cancellation changes stop the attempt.
Bounded status messages distinguish these failures without revealing provider
errors or private connection details. Prepared tools and Runs keep their old
witnesses and deadlines; this introduces no grants, Profile edits or retries of
uncertain effects. Independent OAuth maintenance retains its own authority over
any exchange already admitted before route revocation.

The expired-readiness reproduction failed before the fix in 15.244 seconds.
The new disposable integration fixture exercises real channel admission,
catalog journaling, Profile preparation, phone approval and canonical reply,
using synthetic model, channel and computer providers and a loopback MCP server.
The computer provider records one approved invocation and returns its existing
synthetic cancellation result; no native command or message is executed. The
success case verifies one catalog discovery, unchanged grants and saved
bindings, an expired old preparation, and no repeat dispatch or reply for the
same message. Adversarial cases cover changed/quarantined catalogs, revoked
grants, early stop/cancel/revoke, revocation between reservation and dispatch,
unresolved refreshes across both duplicate and new messages, and rejection of
bare remote origins and counterfeit private custody.

Independent review found a race between reading the latest catalog operation
and reserving the new one. Revalidation now permits only this attempt's exact
bound operation when an unresolved operation is present, including inside the
existing reservation transaction. The retained regression injects a competing
reservation after inspection and verifies that it remains intact with zero
network requests or model calls.

Focused commands:

```sh
.venv/bin/python -m unittest \
  tests.integration.governance.channels.test_catalog_readiness -v
.venv/bin/python -m unittest \
  tests.integration.extensions.mcp_gateway.catalog.test_catalog_discovery.CatalogDiscoveryTests.test_missing_grant_and_invalid_origin_fail_before_dns_or_reservation \
  tests.integration.extensions.mcp_gateway.catalog.test_catalog_discovery.CatalogDiscoveryTests.test_real_discover_journals_before_bytes_and_publishes_complete_catalog_after_commit \
  tests.integration.extensions.mcp_gateway.catalog.test_catalog_discovery.CatalogDiscoveryTests.test_grant_revocation_before_marker_blocks_all_request_bytes \
  tests.integration.extensions.mcp_gateway.catalog.test_catalog_discovery.CatalogDiscoveryTests.test_revocation_after_dispatch_prevents_catalog_admission \
  tests.integration.extensions.mcp_gateway.catalog.test_catalog_runtime_observation.CatalogRuntimeObservationTests.test_four_reservation_fences_share_one_independent_load_then_release_it
.venv/bin/python -B -m unittest \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_phone_message_uses_locally_reviewed_grants_and_returns_canonical_reply_once -v
.venv/bin/python -m unittest \
  tests.architecture.capabilities.test_remote_channel_catalog_preflight_adr \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs.AcceptedAgentToolsAdrTests.test_catalog_preflight_amendment_is_user_triggered_and_uses_existing_authority \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs.AcceptedAgentToolsAdrTests.test_catalog_readiness_amendment_keeps_saved_identity_and_prepared_deadlines \
  tests.architecture.capabilities.test_accepted_agent_tools_adrs.AcceptedAgentToolsAdrTests.test_joint_acceptance_is_bounded_and_has_no_unfrozen_placeholders
.venv/bin/python -m unittest \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound
```

All **24 distinct focused tests pass**. The final nine-test remote preflight
file passes in 170.034 seconds. The five existing catalog checks pass in
28.477 seconds; the no-MCP phone path passes in 15.419 seconds.
Nine distinct architecture checks pass in two batches
(0.010 and 0.039 seconds); the three new checks also pass after the final OAuth
wording adjustment (0.003 seconds). The existing catalog and no-MCP checks ran
before the private operation-binding guard was added; the final new integration
file exercises that guard. Scoped Ruff check/format and source structure checks
pass. The fake-server tests require permission for a disposable loopback bind;
an initial sandbox bind denial was not a product failure.

This is focused R&D. No live request was replayed, private-home state changed,
native message sent, real computer operation performed, plugin rebuilt or Core
process restarted. No full product suite, release qualification or dependent
repository repin was run. Restarting Core loads this change; plugin 0.1.4 needs
no reinstall. The native Downloads-folder request still needs a new phone
message and, when prompted, the exact fresh approval code.

## Bound model origin provenance cleanup — 2026-09-27

Following the user-approved cleanup, four private model-execution files no
longer maintain interface-origin allowlists. They require exact-string,
nonempty, unpadded provenance and preserve the equality checks between the
expected origin, preparation and invocation envelope. The child executors
continue to require exact provider/model bindings, live scoped grants, runtime
verification and the owning operation's revalidation callback. The typed sinks
also retain command, capability, risk and handler checks. No new authority
object, public invocation route or plugin API was introduced.

ADR-023 and ADR-170 now clarify the distinction between outer command admission
and inherited provenance, with reciprocal metadata and the Current Decision
Spine updated. Public command policies continue to reject remote, plugin-runtime
and unfamiliar fixture origins. Removing a private helper's surface vocabulary
does not admit any of those labels as an external command origin.

Before the cleanup, both real private-child fixture paths failed for
`internal.fixture.bound_parent` despite exact grants and a current parent;
their existing local-origin cases passed (two failing tests, 79.789 seconds).
The regression tests now check inherited origin attribution, malformed values,
parent-origin mismatch, exact-grant denial and parent revalidation. The full
remote Memory rehearsal still uses disposable synthetic providers and confirms
query embedding, retention inference, document embedding and canonical reply.

Final focused commands:

```sh
.venv/bin/python -m unittest \
  tests.integration.models.embedding.test_bound_model_embedding_invocations.BoundModelEmbeddingInvocationTests.test_exact_query_child_preserves_local_and_unfamiliar_parent_origins \
  tests.integration.models.embedding.test_bound_model_embedding_invocations.BoundModelEmbeddingInvocationTests.test_invalid_host_input_or_origin_never_starts_or_invokes \
  tests.integration.models.embedding.test_bound_model_embedding_invocations.BoundModelEmbeddingInvocationTests.test_typed_sink_rejects_parent_origin_mismatch_before_handler \
  tests.integration.models.embedding.test_bound_model_embedding_invocations.BoundModelEmbeddingInvocationTests.test_child_revocation_inside_successful_outer_checkpoint_fails_closed -v
.venv/bin/python -m unittest \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_exact_child_preserves_local_and_unfamiliar_parent_origins \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_invalid_request_or_origin_never_starts_or_invokes \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_typed_sink_rejects_parent_origin_mismatch_before_handler \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_missing_and_revoked_exact_grants_deny_before_content_or_provider \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_outer_denial_and_final_child_revocation_prevent_egress \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_runtime_drift_during_outer_checkpoint_is_caught_before_egress -v
.venv/bin/python -m unittest \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_memory_runs_query_retention_and_document_children \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_memory_cannot_regrant_revoked_model_children \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_memory_rechecks_embedding_grant_at_child_dispatch \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_worker_retains_bound_memory_recall_and_observation -v
.venv/bin/python -B -m unittest \
  tests.integration.models.embedding.test_model_embedding_invocation.ModelEmbeddingInvocationTests.test_deterministic_staged_provider_passes_the_full_typed_path \
  tests.integration.models.embedding.test_model_embedding_invocation.ModelEmbeddingInvocationTests.test_typed_non_cli_origin_denies_before_runtime_or_payload_work -v
.venv/bin/python -B -m unittest \
  tests.architecture.models.embedding.test_bound_model_embedding_architecture \
  tests.architecture.models.inference.test_bound_model_inference_architecture -q
.venv/bin/python -B -m unittest \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adrs_have_valid_dates_core_sections_and_statuses \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_adr_references_resolve \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_is_the_complete_accepted_corpus \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_cross_adr_amendments_have_reciprocal_metadata \
  tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound -q
```

All **34 distinct tests pass**: four private embedding checks (106.768 seconds),
six private inference checks (136.010 seconds), four remote Memory checks
(83.713 seconds), two public embedding checks (13.923 seconds), 12 model
architecture checks (0.026 seconds), and six ADR structural checks
(0.067 seconds). The inference success case was also rerun alone after
simplifying its capture fixture; it passed in 40.878 seconds. Scoped Ruff,
formatting, diff and source-structure checks pass. Independent review of the
four production files found no material issue.

This is focused R&D. No live request was replayed, real message sent, permission
granted, plugin release rebuilt or Core process restarted. Loading the cleanup
requires restarting Core; a native phone-to-Agent answer remains unverified.
No full product suite or release-qualification gate was run.

## Remote Memory child model origin correction — 2026-09-27

The user successfully paired the route, sent a phone request, and received the
host-authored task-failure status in iMessage. Read-only inspection of that
route's canonical turn and correlated events found one failed turn, a bound
contextual-tools v2 Run, and a first Move of `agent.run.memory_recall.v1`.
The required local-vector Memory provider recorded
`memory_operation_authority_revalidation_unavailable`; no main-model Move or
embedding-child start event existed. Diagnostics printed only state, reason
codes, event structure and provider identities, not private Memory, messages,
participant handles or credentials. The assistant did not replay the request.

The private presealed model-child executors and typed provider sinks omitted
the admitted `remote.channel` origin. Memory forwarded that exact origin, so
query embedding failed before provider dispatch. The same omission affected
Memory's document embedding and retention inference. The earlier remote Memory
test used a synthetic provider that returned recalled text without invoking
its configured model children, so it did not cover this path.

The correction preserves remote provenance in those private child paths.
The existing Memory coordination owner still requires a sealed remote Run
identity, and exact child grants, runtime/binding checks and outer-operation
currentness remain required. Public model and generic capability command
policies continue to reject `remote.channel`. No new permission, grant,
fallback to a local origin or automatic retry is introduced.

Focused checks use disposable homes and synthetic model/channel providers:

```sh
.venv/bin/python -m unittest \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_memory_runs_query_retention_and_document_children \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_memory_cannot_regrant_revoked_model_children \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_memory_rechecks_embedding_grant_at_child_dispatch \
  tests.integration.governance.channels.test_conversation_host.ChannelConversationHostTests.test_remote_worker_retains_bound_memory_recall_and_observation -v
.venv/bin/python -m unittest \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_exact_child_succeeds_for_cli_and_private_http_parent_origins \
  tests.integration.models.inference.test_bound_model_inference_invocations.BoundModelInferenceInvocationTests.test_outer_denial_and_final_child_revocation_prevent_egress \
  tests.integration.models.inference.test_bound_structured_inference.BoundStructuredInferenceTests.test_exact_complete_result_uses_unchanged_leaf_grant_and_content_free_facts -v
.venv/bin/python -B -m unittest \
  tests.architecture.models.embedding.test_bound_model_embedding_architecture \
  tests.architecture.models.inference.test_bound_model_inference_architecture -q
```

The new full Memory regression failed before the correction at embedding
invocation validation (16.892 seconds). The final four-test channel batch passes
in 83.857 seconds: query embedding, retention inference, document embedding,
both successful Memory outcomes, content-free remote provenance, pre-turn child
revocation, dispatch-time embedding revocation and the prior unpinned Memory
path. Revocation leaves existing conservative terminal classification intact;
the assertions require zero child-provider and main-model calls. The 11 model
architecture tests pass, including public remote-command denial.

A broader 55-test bound-model command was stopped as its fixture cost became
clear, after 15 embedding tests completed successfully. That command was not
completed and is not a full-suite pass. Validation continued with the three
specific inference checks above, all passing in 69.102 seconds. Scoped Ruff, formatting, diff and structure
checks pass. Independent source review found no additional issue in the change.

Native intake and failure-status transport have now been observed. A successful
phone-to-Agent answer with this correction remains unverified until the running
Core loads it and the user sends a new request. Plugin 0.1.4 needs no change for
this Core correction. This is focused R&D, not release qualification.

## Pairing review and expired MCP readiness — 2026-09-27

After activating plugin 0.1.4, the user confirmed that conversation selection
worked. **Review pairing** then showed the generic unavailable error. A live
browser reproduction observed HTTP 503 from the setup command before any pairing
confirmation. Read-only inspection of the selected Profile and its existing
catalog store found three remote MCP tools whose latest admitted readiness facts
had expired. Only counts, mode/feature flags and expiry facts were printed; no
credentials, tool contents, conversation history or private endpoints were read
into diagnostic output. The user then ran **Discover tools** and reported that pairing worked, confirming
recovery after renewing the MCP metadata.

The normal Shell already refreshes selected MCP catalogs for explicit Send and
permission review. Channel setup omitted that preflight. It now reuses that
owner for explicit **Review pairing** and **Review and enable**, sharing its
uncertain-refresh tracking with other Shell consumers. Refresh uses existing
exact catalog grants, checks the saved Profile before and after, and stops on
changed definitions, missing authorization or uncertain outcomes. Enablement
also rechecks the exact route, revision and Profile after the preflight. Module
opening, status refresh and confirmation never discover tools. No new access,
permission bypass, or extension of an already prepared Run is introduced.

Core now preserves an expired-readiness exception through the catalog, remote
tool and Profile preparation layers. Pairing review and pre-effect pairing
confirmation map Profile failures to bounded recovery messages. A known failed
confirmation completes its existing journal entry and is never replayed; no
pairing or native effect is performed. Raw exception text stays private. The
existing deadline, changed-lineage quarantine and exact authority checks remain
unchanged.

Focused validation:

```sh
.venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_service -q
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_workflow tests.integration.governance.channels.test_http_setup -q
.venv/bin/python -m unittest \
  tests.integration.agents.function_tool_preparation.profiles.test_remote_preparation.RemoteFunctionToolPreparationTests.test_expired_saved_readiness_is_distinct_without_network_or_durable_changes \
  tests.integration.agents.function_tool_preparation.profiles.test_remote_preparation.RemoteFunctionToolPreparationTests.test_expired_saved_lineage_uses_explicit_identical_refresh_without_extending_old_run \
  tests.integration.agents.function_tool_preparation.profiles.test_remote_preparation.RemoteFunctionToolPreparationTests.test_changed_then_identical_catalog_never_revives_old_saved_lineage -v
# From shell/web:
npm run test:interaction -- src/bridge/plugins/channelSetupClient.test.ts src/bridge/functionTools/profiles/functionToolCatalogReadiness.test.ts src/host/system/channels/ChannelSetupPanel.interaction.test.tsx
npm run typecheck
```

Backend results: **23 setup-service tests**, **12 installed-workflow/HTTP tests**,
and **3 MCP expiry/refresh regressions** pass. The expiry-propagation regression
failed at all three layers before the fix. These backend rehearsals used
disposable homes, a localhost fake MCP server and simulated native transport.
The final combined frontend run passes **63 bridge/readiness/UI tests**, and
TypeScript, scoped Ruff, whitespace/diff and affected structure checks pass.
The user verified recovery after manual MCP discovery; the new automatic
preflight is covered by focused tests but has not been observed refreshing an
expired live catalog. The phone round trip remains unverified. The assistant
issued no real message, pairing confirmation or new permission grant. This is R&D,
without full suites, release qualification, repinning or new plugin artifacts.

## Native direct-chat identity correction — 2026-09-27

A user-run, redacted diagnostic from the authorized PyCharm launch context
confirmed that the newest chat had service `iMessage`, `is_group: false`, one
participant, all required fields, and a three-part `any;-;` GUID whose target
matched the identifier. The native account login had an `E:` prefix. Version
0.1.3 rejected this row with `direct_imessage_required` because it admitted only
`iMessage;-;` GUIDs. The earlier incomplete-row fix did not resolve this case.
No addresses, names, message bodies or history were returned by the diagnostic.

The installed helper version, `imsg` 0.15.9, explicitly supports this shape in
[DirectParticipantTarget](https://github.com/openclaw/imsg/blob/v0.15.9/Sources/IMsgCore/DirectParticipantTarget.swift),
its [tests](https://github.com/openclaw/imsg/blob/v0.15.9/Tests/IMsgCoreTests/DirectParticipantTargetTests.swift),
and [ChatTargetResolver](https://github.com/openclaw/imsg/blob/v0.15.9/Sources/imsg/ChatTargetResolver.swift).
Plugin **0.1.4** accepts those two known direct GUID formats, still requiring
explicit iMessage service, a direct marker, one matching participant and complete
account evidence. The exact GUID remains unchanged through pairing, current-route
checks, reception and sending. Unknown formats, groups, SMS/RCS and identity
drift remain rejected; sending remains iMessage-only with SMS fallback disabled.
Native account login is retained as an exact opaque identity like account ID,
instead of being changed by participant-address normalization. Older pairings
whose stored account login was normalized can fail closed and require local
re-pairing; no migration guesses a native identity.

New synthetic format tests failed against 0.1.3 before the correction. The focused
plugin tests cover both directions, exact GUID/account preservation, admission
rejection cases, route drift, provider settings round trip and exact send target.
The disposable installed-plugin HTTP workflow now uses `any;-;` and an `E:`
account login through inspection, pairing, enablement, simulated send and pause,
and asserts that no simulated send occurs during inspection.

Checks against the copied source:

```sh
# From branespace_plugins/channel.imessage:
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest discover -s tests -q
/Users/ivansivak/dev/projects/branespace/.venv/bin/ruff check --no-cache imessage_channel tests
# From Core:
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_workflow -q
.venv/bin/ruff check --no-cache tests/integration/governance/channels/test_setup_workflow.py
```

Results: **57 plugin tests**, **one installed-plugin HTTP workflow**, and scoped
Ruff checks pass. The changed source/test directories satisfy the 15-entry and
1,000-line limits (interpreter caches excluded). A separate review found no
material blocker and identified the old-pairing compatibility limit above.
The six plugin files were copied byte-for-byte from the tested staging copy.
Core production code, UI, permissions and live installed state were not changed
for this correction. Actual UI selection after replacing the installed plugin,
and the real Mac/iPhone round trip, remain unverified. No real send was performed.
No full suite, release qualification, release artifact or compatibility repin ran.

The separately supplied Core shutdown traces showed successful supervised plugin
replacements after request-drain cancellation. They did not identify the chat
lookup failure. No shutdown timeout or cancellation behavior was changed.

## Conversation lookup and recovery correction — 2026-09-27

The user reported no conversation choices after confirming metadata access, with
two uncertain-effect warnings and disabled pairing. They confirmed restarting
PyCharm and Core after granting Full Disk Access. No private chat metadata was
read during this investigation, so the exact live provider failure is not proven.

Inspection of the installed `imsg` 0.15.9 version's
[output schema](https://raw.githubusercontent.com/openclaw/imsg/v0.15.9/Sources/imsg/OutputModels.swift)
and [chat reader](https://raw.githubusercontent.com/openclaw/imsg/v0.15.9/Sources/IMsgCore/MessageStore+Chats.swift)
confirmed that account fields may be absent on individual rows. The plugin
previously failed the whole lookup on one such row. Plugin **0.1.3** excludes
incomplete individual chats while preserving every admission and active-route
identity check. Invalid catalog envelopes and native/RPC failures still fail;
valid catalogs with zero eligible chats return an empty list. Regression tests
failed against the old implementation before this correction.

Core now returns a sanitized failed-read result for a channel inspection failure.
The frontend no longer invents uncertain delivery for a lost metadata response;
actual uncertain effects retain their detail in one persistent warning. A prior
uncertain native/send action is not cleared by a later failed read. No action is
automatically retried. The UI explains eligibility and empty-list recovery.

Focused checks:

```sh
# From the disposable plugin staging directory:
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest discover -s tests -q
/Users/ivansivak/dev/projects/branespace/.venv/bin/ruff check --no-cache imessage_channel tests
# From Core, after copying the tested plugin files byte-for-byte to its source:
.venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_service -q
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_workflow tests.integration.governance.channels.test_http_setup -q
# From shell/web:
npm run test:interaction -- src/host/system/channels/ChannelSetupPanel.interaction.test.tsx
npm run typecheck
```

Results: **51 plugin tests**, **21 setup-service tests**, **12 installed-workflow
and HTTP tests**, and **11 UI interaction tests** pass; Ruff and TypeScript pass.
The installed workflow includes an incomplete native chat ahead of a valid one,
returns only the valid choice, and verifies no simulated send before pairing.
It then completes the existing pairing/enable/test/pause flow. The user's
installed plugin and running Core require replacement/restart before live
verification. No real message, permission prompt, or chat-list read was performed.
This remains R&D; no release artifact or compatibility lock was produced.

## Messages application target correction — 2026-09-27

The user reported **Allow Messages automation** returning "Open Messages
manually and check sign-in." Inspection found both app launch and Apple Events
permission targeting obsolete `com.apple.iChat`. The installed system Messages
`Info.plist` identifies `com.apple.MobileSMS`. A read-only LaunchServices lookup
outside the development sandbox returned `-10814` / unresolved for the former
and `0` / resolved for the latter. The sandboxed lookup returned `-10661` for
both and was not treated as application evidence.

Plugin **0.1.2** uses one fixed Messages identity for launch and permission
checks on its supported macOS 14+ systems. Launch-failure wording now describes
the actual failure and states that permission was not requested. It makes no
sign-in claim. Added tests failed before correction, then passed, covering the
native descriptor in both prompting and non-prompting modes, fixed launch argv,
system-app metadata, and refusal to prompt after a failed launch.

Checks from the disposable plugin staging directory:

```sh
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B -m unittest discover -s tests -q
/Users/ivansivak/dev/projects/branespace/.venv/bin/ruff check --no-cache imessage_channel tests
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -B imessage_channel/native_automation.py status
```

All **49 tests** and Ruff pass. The non-prompting worker exited cleanly with
`not_running` / `-600` in the sandbox; this does not verify permission in the
user's PyCharm launch context. The six corrected files were copied byte-for-byte
to the standalone plugin source. Against that source, from Core:

```sh
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_workflow -q
```

The **one installed-plugin HTTP setup workflow passes**, using simulated native
I/O. The user's installed release still needs local replacement and activation.
No Messages content, native permission prompt, real send or real app launch was
exercised by these checks. This is focused R&D evidence, not release qualification.

## Guided setup and managed host — 2026-09-27

This follow-up adds **System → Modules → iMessage** and a Core-owned listener.
It remains R&D evidence. Native setup uses injected fakes; the installed plugin
rehearsals use disposable `imsg` subprocesses. No real Messages account, native
installation, permission prompt or iPhone delivery was exercised.

The updated source is iMessage plugin **0.1.1**. The existing installed release
must be replaced and activated, and the running Core/Web Shell must load these
source changes. No release artifact, registry publication or compatibility lock
was produced.

Focused checks run from the Core repository:

```sh
.venv/bin/python -B -m unittest discover -s tests/unit/app/channels -q
.venv/bin/python -B -m unittest tests.integration.governance.channels.test_runtime -v
.venv/bin/python -B -m unittest tests.integration.governance.channels.test_http_setup -q
.venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_service -q
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -B -m unittest tests.integration.governance.channels.test_setup_workflow -q
BRANESPACE_IMESSAGE_SOURCE=/Users/ivansivak/dev/projects/branespace_plugins/channel.imessage \
  .venv/bin/python -B -m unittest tests.integration.governance.channels.test_installed_conversation -q
```

Results: **41, 5, 11, 20, 1 and 1 tests pass**, respectively. The HTTP setup
rehearsal uses the installed plugin, a real saved Profile, a current trusted Shell
presenter, actual HTTP request boundaries and a simulated native helper. It
reviews metadata access, pairs, prepares Profile grants separately for review
and confirmation, enables managed listening, sends one canonical test despite
two confirmations, pauses and revokes. Setup makes no model call. Only native
preflight is substituted so the test cannot inspect this Mac's permissions.
The final rehearsal also revokes a real Shell presenter after grant preparation;
the original grant owner refuses authorization without changing grant states or
revisions. Service regressions cover consumed/expired reviews, helper/runtime
drift, presenter revocation, durable replay fences, failed and uncertain native
results, and retaining old enabled routes beyond newer revoked history.

From `shell/web`, `npm run typecheck` passes, as does:

```sh
npm run test:interaction -- \
  src/bridge/plugins/channelSetupClient.test.ts \
  src/host/system/channels/ChannelSetupPanel.interaction.test.tsx \
  src/host/system/modules/DeclaredModuleHost.interaction.test.tsx \
  src/host/permissions/PermissionPromptabilityPanel.interaction.test.tsx
```

All **31 interaction/client tests** pass. A disposable Chrome/Vite preview with
mock operations exercised the actual dialog at 800×700 and 390×700: native setup,
selectors and separate consents, a long review, failed/uncertain outcomes, and an
active connection. A retained-scroll defect was fixed and regression-tested.
Long reviews scroll within the dialog without horizontal overflow. The preview
server and browser were closed and both temporary preview files removed.

The managed conversation rehearsal consumes a phone computer approval and sends
the canonical reply. A replacement host receiving the same external message
identity creates no second Run or reply. Focused lifecycle tests verify startup
after session recovery, shutdown before runtime teardown, explicit failure pause,
and refusing teardown when cleanup is incomplete. A separate durable policy
roundtrip passes, as do the original canonical-reply and cancellation regressions.

The standalone plugin's **46 tests** and Ruff pass. Native setup subprocess
tests bound time/output, preserve uncertain installation results, and reject
arbitrary actions. The installer does not bootstrap Homebrew or upgrade an
existing helper. Upstream [chat JSON fields](https://github.com/openclaw/imsg/blob/main/docs/json.md)
were rechecked on 2026-09-27 for `account_id` and `account_login`; documentation
conformance does not establish native compatibility or permission attribution.

The challenge pass identified exact-helper binding, presenter revocation during
preflight, failed/uncertain result presentation, opaque review-token parsing and
self-chat command guidance as required corrections. The implementation and
focused regression tests address those findings. Real macOS/iPhone validation
and release qualification remain outstanding.

Changed channel Python paths pass Ruff and `git diff --check`. The 35 import/Core
boundary tests pass; the exact Core Conversations inventory and five selected
ADR structure/reference/precedence checks pass. Repository-wide structural
qualification is not claimed: the architecture guard reports unrelated active
work in Agentic/Spatial directories, and the app-service inventory check reported
the concurrent tool-context/preparation additions. No exclusions were added.
The 22 HTTP architecture checks produced 21 passes; after adding the exact new
channel command to the mutating-route inventory, the remaining failure is the
concurrently added notification-attention route missing from that inventory.

## Initial slice — 2026-09-25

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

## Remaining work recorded for the initial slice

- Select a compatible immutable `imsg` build and verify launcher-specific macOS
  permission attribution. No helper was installed or selected on this account.
- With an explicitly selected test chat and harmless content, test a real
  Mac/iPhone request/reply, approval, denial, revocation, helper loss and restart.
  The simulator cannot establish Apple delivery or account/device authentication.
- This slice uses local CLI setup and a foreground host. A combined setup UI,
  login service, offline catch-up, attachments and broader Profile modes are not
  implemented. The supported scope is described in the
  [integration guide](imessage-integration.md).
  The 2026-09-27 follow-up above implements guided setup and Core-managed
  listening; separate login service, offline catch-up, attachments and broader
  Profile modes remain outside this slice.
- Release qualification requires separate owner approval after native validation.
  No publication, dependent-repository repinning, compatibility-lock generation,
  release artifacts or canonical release evidence were produced. The entire
  repository test suite was not run.
