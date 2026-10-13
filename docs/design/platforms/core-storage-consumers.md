# Core application consumer audit — 2026-10-12

R&D source inventory for G01. Non-authoritative; this records application
registration and composition, not architecture, test success or managed eligibility.
The [workflow checklist](core-storage-workflows.md) owns the workflow outcomes;
the [coverage report](core-storage-coverage.md) owns recorded behavior evidence.

Scope update, 2026-10-12: the owner selected the first managed profile and deferred
managed tools/computer actions, Memory/Relevance, channels and schedules. The
registered entrypoint inventory below was refreshed on 2026-10-12 to include the
contextual recipient/attachment additions. It does not authorize unexposed
search/stream features. The background-candidate list retains its 2026-10-11 scope. Current private attachment and contextual queue evidence
is indexed in M08 of the workflow checklist. In particular, the earlier absence
of attachment admission is superseded by that bounded implementation.

Delivery closeout, 2026-10-12: the [final R&D review](core-storage-coverage.md#final-rd-delivery-review--2026-10-12)
closes the agreed first-profile delivery using the completed provider-boundary
refactor, native checks, real-interface rehearsals and reviewed authorization
owners. This inventory's deeper per-entrypoint/background evidence catalogue
remains partial; it is not represented as completed by that delivery decision.
It remains useful follow-up audit work rather than an additional requirement to
document hundreds of individual operations before the owner's manual test.

## What is established

Current executable registration yields **222 handler-bearing CLI parser paths**
(161 distinct handlers), **316 local HTTP method/path pairs**, **31 managed HTTP
pairs**, and **9 pre-Core setup HTTP pairs**: **578 registered entrypoints**.
Aliases/parameterized commands retain their parser paths. Framework-generated
OpenAPI/docs routes are excluded from the application count. HTTP verb alone
is not an effect classification: several POST routes inspect state.
The local count includes **16 deliberately rejecting method/path pairs** for
browser-binding guards. They are registered negative boundaries, not 16 supported
application operations; their handler is explicit in H36 below.

All 578 are indexed below with source handlers and workflow-family assignments.
The local route table names the supplied surface-service ports at module scope;
these are a family-wide superset, not a claim that each route calls every port.
Two imported helper seams were inspected explicitly: conversation construction
uses `agent_session_endpoint`; Profile grant routes use `function_tool_preset_endpoint`.

Registration was read without starting an ASGI lifespan, listening socket,
Core home, database or plugin runtime. CLI `build_parser()` and all three ASGI
factories were inspected using inert dependencies. The managed catalog includes
its explicitly optional execution, queue and artifact routers; it is not an enablement
change. The actual local composition intentionally leaves the record-neighborhood
endpoint unbound, so those declared routes do not establish a working feature.

## Composition and scope

| Boundary | Supplied ports / owner | Data and authority scope | Evidence / remaining exit |
| --- | --- | --- | --- |
| Ordinary local HTTP | `HttpServices` contracts; concrete composition in `app/server/application/main.py` | Personal home principal, local operator/browser, current host generation; ordinary local routes are not mounted on the managed service. | P01–P25 contain bounded evidence. Map each inner persistence call and its positive/negative test before declaring G01 complete. |
| Personal Core persistence | `ConversationStorageProvider` / `ConversationStorageSession`, participating store ports, transaction and read snapshot; startup selects the adapter. | Exact selected store/history, with private-parent checks where required. Native adapter internals remain legitimate concrete code. | The 96/560 method inventory is separate. A service-field or type annotation alone is not proof of behavior. |
| Configuration and policy | Selected Profile/plugin configuration, permissions and operational storage composed in the application. | Personal configuration and capability authority; managed policy publication has a separate descriptor and owner. | P05/P06/P14/P16/P24; verify retained services and caller-supplied history, not only construction. |
| Objects and provider facets | `ObjectStore`, mounted model/computer/Memory/Relevance/channel/tool contracts; local vault and provider-private storage remain distinct. | Local object/provider custody does not become shared merely because Core uses remote SQL. | P13/P14/P17–P20/P25. Managed bytes/search/cache/streams require M08–M11. |
| CLI | `build_parser()` plus `main._dispatch`, explicit command wrappers and process-owning commands. | Normal commands acquire selected local runtime custody; setup/maintenance/backup/managed service own their separate entry boundaries. | The family mapping below is complete for registered paths, but the 161 distinct handlers still require individual port/authority traces. |
| Managed service HTTP | `ManagedConversationEndpoint`, `ManagedExecutionEndpoint`, `ManagedInputEndpoint`, `ManagedArtifactEndpoint`, selected conversation storage and `ManagedRuntimeHandle`. | Exact deployment/history, authenticated principal/private space, current membership, compatible contract and enrolled origin custody. | M01–M05/M08/M13. M08 includes bounded history/artifact disclosure and separately negotiated exact-version contextual Send/Queue. M09–M11 remain unexposed and are deferred by the owner. |
| Local managed client | Context, conversation and queue service contracts; issuer client, protected tokens and transport. | Local context/store plus remote private service authority; no shared SQL credentials. | M02/M03/M05/I05; combine real ID/vault/browser and failure cases in G02. |
| Pre-Core setup | `StorageSetupServices`, native setup authority and retained setup owner; admitted infrastructure factory and independent vault custody. | Exact home/process/Origin/purpose; no ordinary Core or account access. | P02/P04/M01/M06. Setup remains independent of inaccessible Core authority. |
| Recovery and retained observers | Explicit runtime/operation owners, detailed in the background candidate table and source seams below. | Original operation, host generation, store/history and effect custody; observation does not authorize replay. | P04/P09/P12/P15/P17/P20/P21/L04/M05–M07/M13. Candidate discovery is not yet a closed owner audit. |

Composition sources:

- [branespace/app/cli/main/__init__.py](../../../branespace/app/cli/main/__init__.py)
- [branespace/app/server/application/main.py](../../../branespace/app/server/application/main.py)
- [branespace/surfaces/http/application/services.py](../../../branespace/surfaces/http/application/services.py)
- [branespace/app/server/application/managed.py](../../../branespace/app/server/application/managed.py)
- [branespace/surfaces/http/application/managed.py](../../../branespace/surfaces/http/application/managed.py)
- [branespace/app/server/application/storage_setup.py](../../../branespace/app/server/application/storage_setup.py)
- [branespace/kernel/ports/agents/conversation_storage.py](../../../branespace/kernel/ports/agents/conversation_storage.py)
- [branespace/kernel/ports/substrate/namespace.py](../../../branespace/kernel/ports/substrate/namespace.py)

## Remaining G01 obligations

This audit moves G01 to **partial**, not complete. The remaining work is explicit:

1. Trace the 161 distinct CLI handlers and each HTTP service method into its
   supplied persistence/effect ports. Record exact positive and negative tests,
   with engine/profile and fixture limits; a workflow-family label is not that proof.
2. Classify every background candidate below as an independent owner, an awaited
   operation, or transport support. Trace retained readers, startup recovery,
   deletion cleanup, late evidence and shutdown after revocation/history changes.
3. Check routes whose implementations are optional/unbound and separate local-only
   inspection from permitted managed audit metadata. Generic ledger/object/Job
   inspection cannot be admitted remotely merely because it works personally.
   The [seven captain read-command families](managed-workspace-rd.md#inspect-permitted-operational-metadata)
   now have an explicit scope/authority map. Their independent operator boundary
   does not expose the personal permission-audit route or create a remote admin API.
4. Account for the native OIDC callback below, module entrypoints, dynamically
   composed callbacks and plugin-facing application contracts. Static call-site
   discovery cannot establish a complete dynamic call graph.
5. For every remaining consumer, record whether storage is supplied, deliberately
   composed at a new operation boundary, provider-private or absent. Optional
   `storage_provider=None` helpers exist in substrate inspection: the real HTTP
   composition supplies the provider, while standalone calls can read the saved
   selection. That is a trace obligation, not evidence of SQLite fallback.
6. Link discoveries to explicit workflow rows. Feedback is now P25; this reveals
   an existing assessment workflow rather than adding a product requirement.

No product source changes or new application authority follow from this inventory.

## Local HTTP service families

### H01 — agents/agent_debugger/routes.py

Workflows: P06, P15. Surface ports: `agent_debugger_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-debugger/profiles/{preset_id}` | [inspect_profile](../../../branespace/surfaces/http/features/agents/agent_debugger/routes.py#L45) |
| `PUT /api/v1/agent-debugger/profiles/{preset_id}/capture` | [set_capture](../../../branespace/surfaces/http/features/agents/agent_debugger/routes.py#L91) |
| `POST /api/v1/agent-debugger/profiles/{preset_id}/clear` | [clear_capture](../../../branespace/surfaces/http/features/agents/agent_debugger/routes.py#L111) |
| `GET /api/v1/agent-debugger/profiles/{preset_id}/requests/{move_id}` | [inspect_request](../../../branespace/surfaces/http/features/agents/agent_debugger/routes.py#L65) |

### H02 — agents/agent_run_composition_presets/routes.py

Workflows: P06, P08. Surface ports: `agent_run_composition_preset_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-run-composition-presets` | [get_agent_run_composition_presets](../../../branespace/surfaces/http/features/agents/agent_run_composition_presets/routes.py#L55) |
| `POST /api/v1/agent-run-composition-presets` | [post_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/agent_run_composition_presets/routes.py#L147) |
| `DELETE /api/v1/agent-run-composition-presets/default` | [delete_agent_run_composition_preset_default](../../../branespace/surfaces/http/features/agents/agent_run_composition_presets/routes.py#L110) |
| `PUT /api/v1/agent-run-composition-presets/default` | [put_agent_run_composition_preset_default](../../../branespace/surfaces/http/features/agents/agent_run_composition_presets/routes.py#L75) |
| `DELETE /api/v1/agent-run-composition-presets/{preset_id}` | [delete_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/agent_run_composition_presets/routes.py#L224) |
| `GET /api/v1/agent-run-composition-presets/{preset_id}` | [get_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/agent_run_composition_presets/routes.py#L173) |
| `PUT /api/v1/agent-run-composition-presets/{preset_id}` | [put_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/agent_run_composition_presets/routes.py#L191) |

### H03 — agents/agent_runs/function_tools/routes.py

Workflows: P11, P15. Surface ports: `function_tool_inspection_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-runs/{job_id}/function-tool-inspection` | [function_tool_run_inspection](../../../branespace/surfaces/http/features/agents/agent_runs/function_tools/routes.py#L28) |
| `GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}/tool-receipts` | [function_tool_turn_receipts](../../../branespace/surfaces/http/features/agents/agent_runs/function_tools/routes.py#L70) |

### H04 — agents/agent_runs/model_profiles/memory_aware_routes.py

Workflows: P10, P17. Surface ports: `memory_aware_agent_run_command`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/agent-runs/memory-aware` | [post_memory_aware_agent_run](../../../branespace/surfaces/http/features/agents/agent_runs/model_profiles/memory_aware_routes.py#L173) |

### H05 — agents/agent_runs/model_profiles/model_only_routes.py

Workflows: P08, P10, P24. Surface ports: `agent_run_command`, `agent_run_model_authority_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/agent-runs` | [post_agent_run](../../../branespace/surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py#L137) |
| `DELETE /api/v1/agent-runs/model-authority` | [delete_agent_run_model_authority](../../../branespace/surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py#L101) |
| `GET /api/v1/agent-runs/model-authority` | [get_agent_run_model_authority](../../../branespace/surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py#L43) |
| `PUT /api/v1/agent-runs/model-authority` | [put_agent_run_model_authority](../../../branespace/surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py#L69) |

### H06 — agents/agent_runs/sequential/routes.py

Workflows: P10, P12, P13, P15. Surface ports: `sequential_agent_runs_http_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/agent-runs/sequential` | [post_sequential_run_start](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L258) |
| `POST /api/v1/agent-runs/sequential/challenges` | [post_sequential_run_challenge](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L147) |
| `POST /api/v1/agent-runs/sequential/challenges/{challenge_id}/approval-decisions` | [post_sequential_run_initial_approval_decision](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L204) |
| `GET /api/v1/agent-runs/sequential/challenges/{challenge_id}/computer-operation-approval` | [get_sequential_computer_operation_approval](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L302) |
| `POST /api/v1/agent-runs/sequential/challenges/{challenge_id}/computer-operation-approvals/{approval_id}/decisions` | [post_sequential_computer_operation_approval_decision](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L339) |
| `GET /api/v1/agent-runs/sequential/composition-options` | [get_sequential_run_composition_options](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L96) |
| `POST /api/v1/agent-runs/sequential/{job_id}/cancellations` | [post_sequential_run_cancellation](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L393) |
| `GET /api/v1/agent-runs/{job_id}` | [get_profile_aware_agent_run_inspection](../../../branespace/surfaces/http/features/agents/agent_runs/sequential/routes.py#L440) |

### H07 — agents/agent_sessions/construction_routes.py

Workflows: P10, P12. Surface ports: `agent_session_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}/response-construction` | [response_construction_review](../../../branespace/surfaces/http/features/agents/agent_sessions/construction_routes.py#L66) |
| `POST /api/v1/agent-sessions/{session_id}/turns/{turn_id}/response-construction/decisions` | [decide_response_construction](../../../branespace/surfaces/http/features/agents/agent_sessions/construction_routes.py#L86) |

### H08 — agents/agent_sessions/function_tool_routes.py

Workflows: P11, P12, P13, L04. Surface ports: `function_tool_web_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-runs/{job_id}/computer-artifact-approval` | [computer_artifact_approval](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L353) |
| `POST /api/v1/agent-runs/{job_id}/computer-artifact-approvals/{approval_id}/decisions` | [decide_computer_artifact](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L378) |
| `GET /api/v1/agent-runs/{job_id}/function-tool-operation-approval` | [function_tool_operation_approval](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L298) |
| `POST /api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session` | [function_tool_presenter_session](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L254) |
| `DELETE /api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session/{tool_presenter_session_id}` | [retire_function_tool_presenter_session](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L274) |
| `POST /api/v1/agent-runs/{job_id}/function-tool-operation-approval/{approval_id}/{decision}` | [decide_function_tool_operation](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L323) |
| `POST /api/v1/agent-sessions/{session_id}/function-tool-turns` | [submit_function_tool_turn](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L117) |
| `GET /api/v1/agent-sessions/{session_id}/function-tool-turns/submission` | [read_function_tool_submission](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L155) |
| `GET /api/v1/agent-sessions/{session_id}/function-tool-turns/{turn_id}/initial-consent` | [initial_function_tool_consent](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L190) |
| `POST /api/v1/agent-sessions/{session_id}/function-tool-turns/{turn_id}/initial-consent/{challenge_id}/{decision}` | [decide_initial_function_tool_consent](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L218) |
| `GET /api/v1/agent-tools/remembered-approvals` | [list_remembered_tool_approvals](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L93) |
| `POST /api/v1/agent-tools/remembered-approvals/{consent_id}/revoke` | [revoke_remembered_tool_approval](../../../branespace/surfaces/http/features/agents/agent_sessions/function_tool_routes.py#L102) |

### H09 — agents/agent_sessions/input_routes.py

Workflows: P09, P24. Surface ports: `pending_input_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-sessions/{session_id}/inputs` | [snapshot](../../../branespace/surfaces/http/features/agents/agent_sessions/input_routes.py#L98) |
| `POST /api/v1/agent-sessions/{session_id}/inputs` | [enqueue](../../../branespace/surfaces/http/features/agents/agent_sessions/input_routes.py#L108) |
| `POST /api/v1/agent-sessions/{session_id}/inputs/control` | [control](../../../branespace/surfaces/http/features/agents/agent_sessions/input_routes.py#L143) |
| `POST /api/v1/agent-sessions/{session_id}/inputs/{input_id}` | [edit](../../../branespace/surfaces/http/features/agents/agent_sessions/input_routes.py#L155) |

### H10 — agents/agent_sessions/routes.py

Workflows: P07, P08, P09, P15, P24. Surface ports: `agent_session_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-sessions` | [list_agent_sessions](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L67) |
| `POST /api/v1/agent-sessions` | [create_agent_session](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L177) |
| `GET /api/v1/agent-sessions/corpus-revision` | [wait_for_agent_session_corpus_revision](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L94) |
| `DELETE /api/v1/agent-sessions/{session_id}` | [archive_agent_session](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L245) |
| `GET /api/v1/agent-sessions/{session_id}` | [get_agent_session](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L310) |
| `PATCH /api/v1/agent-sessions/{session_id}` | [rename_agent_session](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L209) |
| `POST /api/v1/agent-sessions/{session_id}/delete-permanently` | [delete_agent_session_permanently](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L277) |
| `POST /api/v1/agent-sessions/{session_id}/restore` | [restore_agent_session](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L261) |
| `GET /api/v1/agent-sessions/{session_id}/stream` | [stream_agent_session](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L344) |
| `GET /api/v1/agent-sessions/{session_id}/turn-submission` | [read_agent_session_turn_submission](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L484) |
| `POST /api/v1/agent-sessions/{session_id}/turns` | [submit_agent_session_turn](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L513) |
| `GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}` | [get_agent_session_turn](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L400) |
| `GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}/artifacts/{artifact_version_id}/content` | [get_agent_session_artifact_content](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L451) |
| `POST /api/v1/agent-sessions/{session_id}/turns/{turn_id}/cancel` | [cancel_agent_session_turn](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L598) |
| `GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}/sequential-challenge` | [get_agent_session_sequential_challenge](../../../branespace/surfaces/http/features/agents/agent_sessions/routes.py#L424) |

### H11 — agents/agent_sessions/routing_routes.py

Workflows: P21. Surface ports: `routing_submission_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/agent-sessions/{session_id}/routing-turns` | [submit_routing_turn](../../../branespace/surfaces/http/features/agents/agent_sessions/routing_routes.py#L84) |
| `GET /api/v1/agent-sessions/{session_id}/routing-turns/submission` | [routing_submission](../../../branespace/surfaces/http/features/agents/agent_sessions/routing_routes.py#L114) |
| `POST /api/v1/agent-sessions/{session_id}/routing-turns/{attempt_id}/cancel` | [cancel_routing_submission](../../../branespace/surfaces/http/features/agents/agent_sessions/routing_routes.py#L134) |
| `GET /api/v1/agent-sessions/{session_id}/turns/{turn_id}/routing` | [turn_routing_provenance](../../../branespace/surfaces/http/features/agents/agent_sessions/routing_routes.py#L156) |

### H12 — agents/response_construction_selection/routes.py

Workflows: P06, P10. Surface ports: `response_construction_selection_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/response-construction-selection` | [get_operator_provider_ids](../../../branespace/surfaces/http/features/agents/response_construction_selection/routes.py#L89) |
| `PUT /api/v1/response-construction-selection` | [put_operator_provider_ids](../../../branespace/surfaces/http/features/agents/response_construction_selection/routes.py#L102) |

### H13 — agents/routing_profiles/routes.py

Workflows: P06, P21, P24. Surface ports: `routing_profiles_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/routing-profiles` | [list_profiles](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L108) |
| `POST /api/v1/routing-profiles` | [create](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L138) |
| `GET /api/v1/routing-profiles/choices` | [choices](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L131) |
| `DELETE /api/v1/routing-profiles/{profile_id}` | [delete](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L170) |
| `GET /api/v1/routing-profiles/{profile_id}` | [get](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L147) |
| `PUT /api/v1/routing-profiles/{profile_id}` | [replace](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L156) |
| `POST /api/v1/routing-profiles/{profile_id}/authorize` | [authorize](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L197) |
| `GET /api/v1/routing-profiles/{profile_id}/review` | [review](../../../branespace/surfaces/http/features/agents/routing_profiles/routes.py#L184) |

### H14 — agents/scheduling/routes.py

Workflows: P21, L04. Surface ports: `scheduler_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/scheduled-tasks` | [snapshot](../../../branespace/surfaces/http/features/agents/scheduling/routes.py#L99) |
| `POST /api/v1/scheduled-tasks` | [save](../../../branespace/surfaces/http/features/agents/scheduling/routes.py#L105) |
| `GET /api/v1/scheduled-tasks/presentation/{session_id}/{turn_id}` | [presentation](../../../branespace/surfaces/http/features/agents/scheduling/routes.py#L154) |
| `POST /api/v1/scheduled-tasks/{schedule_id}/control` | [control](../../../branespace/surfaces/http/features/agents/scheduling/routes.py#L136) |

### H15 — agents/sequential_presets/function_tool_grant_routes.py

Workflows: P06, P12, P24. Surface ports: `function_tool_preset_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements` | [get_grant_requirements](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_grant_routes.py#L40) |
| `POST /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements/authorize-all` | [post_authorize_grant_requirements](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_grant_routes.py#L73) |
| `POST /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/grant-requirements/{requirement_id}/revoke` | [post_revoke_grant_requirement](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_grant_routes.py#L96) |

### H16 — agents/sequential_presets/function_tool_routes.py

Workflows: P06, P11. Surface ports: `function_tool_preset_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-run-sequential-function-tool-composition-options` | [get_composition_choices](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L53) |
| `GET /api/v1/agent-run-sequential-function-tool-composition-presets` | [get_tool_presets](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L102) |
| `POST /api/v1/agent-run-sequential-function-tool-composition-presets` | [post_tool_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L168) |
| `DELETE /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}` | [delete_tool_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L202) |
| `GET /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}` | [get_tool_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L120) |
| `PUT /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}` | [put_tool_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L183) |
| `GET /api/v1/agent-run-sequential-function-tool-composition-presets/{preset_id}/tool-leaf-dependents` | [get_tool_leaf_dependents](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L137) |
| `GET /api/v1/agent-run-sequential-function-tool-options` | [get_tool_options](../../../branespace/surfaces/http/features/agents/sequential_presets/function_tool_routes.py#L75) |

### H17 — agents/sequential_presets/routes.py

Workflows: P06, P10. Surface ports: `sequential_agent_run_composition_preset_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-run-sequential-composition-presets` | [get_sequential_agent_run_composition_presets](../../../branespace/surfaces/http/features/agents/sequential_presets/routes.py#L51) |
| `POST /api/v1/agent-run-sequential-composition-presets` | [post_sequential_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/routes.py#L142) |
| `DELETE /api/v1/agent-run-sequential-composition-presets/default` | [delete_sequential_agent_run_composition_preset_default](../../../branespace/surfaces/http/features/agents/sequential_presets/routes.py#L106) |
| `PUT /api/v1/agent-run-sequential-composition-presets/default` | [put_sequential_agent_run_composition_preset_default](../../../branespace/surfaces/http/features/agents/sequential_presets/routes.py#L72) |
| `DELETE /api/v1/agent-run-sequential-composition-presets/{preset_id}` | [delete_sequential_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/routes.py#L231) |
| `GET /api/v1/agent-run-sequential-composition-presets/{preset_id}` | [get_sequential_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/routes.py#L169) |
| `PUT /api/v1/agent-run-sequential-composition-presets/{preset_id}` | [put_sequential_agent_run_composition_preset](../../../branespace/surfaces/http/features/agents/sequential_presets/routes.py#L197) |

### H18 — artifacts/routes.py

Workflows: P13. Surface ports: `artifact_import_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/artifact-imports` | [post_artifact_import](../../../branespace/surfaces/http/features/artifacts/routes.py#L41) |

### H19 — computer_executions/routes.py

Workflows: P13. Surface ports: `computer_execution_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/computer-execution-challenges` | [post_computer_execution_challenge](../../../branespace/surfaces/http/features/computer_executions/routes.py#L79) |
| `POST /api/v1/computer-executions` | [post_computer_execution](../../../branespace/surfaces/http/features/computer_executions/routes.py#L107) |
| `GET /api/v1/computer-executions/{operation_id}` | [get_computer_execution](../../../branespace/surfaces/http/features/computer_executions/routes.py#L138) |
| `GET /api/v1/computer-resources` | [get_computer_resources](../../../branespace/surfaces/http/features/computer_executions/routes.py#L59) |

### H20 — extensions/domain_record_authorities/routes.py

Workflows: P19. Surface ports: `domain_record_authority_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/domain-record-authorities` | [list_domain_record_authorities](../../../branespace/surfaces/http/features/extensions/domain_record_authorities/routes.py#L37) |
| `GET /api/v1/domain-record-authorities/{plugin_id}` | [inspect_domain_record_authority](../../../branespace/surfaces/http/features/extensions/domain_record_authorities/routes.py#L47) |
| `POST /api/v1/domain-record-authorities/{plugin_id}/select-external` | [select_external_domain_record_authority](../../../branespace/surfaces/http/features/extensions/domain_record_authorities/routes.py#L62) |
| `POST /api/v1/domain-record-authorities/{plugin_id}/select-local` | [select_local_domain_record_authority](../../../branespace/surfaces/http/features/extensions/domain_record_authorities/routes.py#L86) |

### H21 — extensions/domain_records/routes.py

Workflows: P19. Surface ports: `domain_record_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/domain-record-types` | [get_domain_record_types](../../../branespace/surfaces/http/features/extensions/domain_records/routes.py#L60) |
| `POST /api/v1/domain-records/create` | [post_domain_record_create](../../../branespace/surfaces/http/features/extensions/domain_records/routes.py#L169) |
| `POST /api/v1/domain-records/inspect-action` | [post_domain_record_inspect_action](../../../branespace/surfaces/http/features/extensions/domain_records/routes.py#L137) |
| `POST /api/v1/domain-records/query` | [post_domain_record_query](../../../branespace/surfaces/http/features/extensions/domain_records/routes.py#L76) |
| `POST /api/v1/domain-records/read` | [post_domain_record_read](../../../branespace/surfaces/http/features/extensions/domain_records/routes.py#L106) |
| `POST /api/v1/domain-records/replace` | [post_domain_record_replace](../../../branespace/surfaces/http/features/extensions/domain_records/routes.py#L196) |
| `POST /api/v1/domain-records/tombstone` | [post_domain_record_tombstone](../../../branespace/surfaces/http/features/extensions/domain_records/routes.py#L226) |

### H22 — extensions/plugin_management/routes.py

Workflows: P05, P06. Surface ports: `activated_plugin_contract_reader`, `plugin_contract_catalog_reader`, `plugin_lifecycle_command`, `plugin_list_reader`, `plugin_preflight_reader`, `plugin_settings_schema_catalog_reader`, `plugin_settings_service`, `skill_management_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/activated-plugin-contracts` | [get_activated_plugin_contracts](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L66) |
| `GET /api/v1/plugin-contracts` | [get_plugin_contracts](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L87) |
| `GET /api/v1/plugin-settings` | [get_plugin_settings_list](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L112) |
| `GET /api/v1/plugin-settings-schemas` | [get_plugin_settings_schemas](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L278) |
| `GET /api/v1/plugin-settings/{plugin_id}` | [get_plugin_settings](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L129) |
| `PUT /api/v1/plugin-settings/{plugin_id}` | [put_plugin_settings](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L148) |
| `GET /api/v1/plugins` | [get_plugins](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L299) |
| `GET /api/v1/plugins/preflight` | [get_plugin_preflight](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L312) |
| `POST /api/v1/plugins/{plugin_id}/activate` | [post_plugin_activate](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L451) |
| `POST /api/v1/plugins/{plugin_id}/disable` | [post_plugin_disable](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L387) |
| `POST /api/v1/plugins/{plugin_id}/enable` | [post_plugin_enable](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L368) |
| `POST /api/v1/plugins/{plugin_id}/install` | [post_plugin_install](../../../branespace/surfaces/http/features/extensions/plugin_management/routes.py#L325) |

### H23 — extensions/plugin_management/skills_routes.py

Workflows: P06. Surface ports: `skill_management_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/skills` | [list_skills](../../../branespace/surfaces/http/features/extensions/plugin_management/skills_routes.py#L39) |
| `POST /api/v1/skills` | [save_skill_package](../../../branespace/surfaces/http/features/extensions/plugin_management/skills_routes.py#L66) |
| `GET /api/v1/skills/{skill_id}/package` | [read_skill_package](../../../branespace/surfaces/http/features/extensions/plugin_management/skills_routes.py#L51) |

### H24 — extensions/plugin_registry_sources/routes.py

Workflows: P05. Surface ports: `plugin_registry_source_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/plugin-registries` | [get_plugin_registry_sources](../../../branespace/surfaces/http/features/extensions/plugin_registry_sources/routes.py#L56) |
| `POST /api/v1/plugin-registries` | [post_plugin_registry_source](../../../branespace/surfaces/http/features/extensions/plugin_registry_sources/routes.py#L94) |
| `POST /api/v1/plugin-registries/probe` | [post_plugin_registry_probe](../../../branespace/surfaces/http/features/extensions/plugin_registry_sources/routes.py#L72) |
| `DELETE /api/v1/plugin-registries/{source_id}` | [delete_plugin_registry_source](../../../branespace/surfaces/http/features/extensions/plugin_registry_sources/routes.py#L202) |
| `GET /api/v1/plugin-registries/{source_id}` | [get_plugin_registry_source](../../../branespace/surfaces/http/features/extensions/plugin_registry_sources/routes.py#L120) |
| `PUT /api/v1/plugin-registries/{source_id}` | [put_plugin_registry_source](../../../branespace/surfaces/http/features/extensions/plugin_registry_sources/routes.py#L171) |
| `GET /api/v1/plugin-registries/{source_id}/catalog` | [get_plugin_registry_catalog](../../../branespace/surfaces/http/features/extensions/plugin_registry_sources/routes.py#L143) |

### H25 — extensions/plugin_runtime/routes.py

Workflows: P05. Surface ports: `plugin_runtime_inspection_reader`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/plugins/runtime` | [get_plugin_runtime](../../../branespace/surfaces/http/features/extensions/plugin_runtime/routes.py#L16) |

### H26 — extensions/plugin_views/routes.py

Workflows: P19, P25. Surface ports: `plugin_view_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/plugin-view-assets/read` | [post_plugin_view_asset_read](../../../branespace/surfaces/http/features/extensions/plugin_views/routes.py#L129) |
| `POST /api/v1/plugin-view-operations/invoke` | [post_plugin_view_operation](../../../branespace/surfaces/http/features/extensions/plugin_views/routes.py#L82) |
| `GET /api/v1/plugin-view-results` | [get_plugin_view_results](../../../branespace/surfaces/http/features/extensions/plugin_views/routes.py#L39) |
| `POST /api/v1/plugin-view-results/read` | [post_plugin_view_result_read](../../../branespace/surfaces/http/features/extensions/plugin_views/routes.py#L57) |
| `GET /api/v1/plugin-view-types` | [get_plugin_view_types](../../../branespace/surfaces/http/features/extensions/plugin_views/routes.py#L113) |

### H27 — extensions/update_setup/routes.py

Workflows: P05, P06. Surface ports: `update_setup_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/update-setup` | [inspect_setup](../../../branespace/surfaces/http/features/extensions/update_setup/routes.py#L27) |

### H28 — feedback/routes.py

Workflows: P25. Surface ports: `feedback_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/feedback/assessments` | [record_feedback](../../../branespace/surfaces/http/features/feedback/routes.py#L52) |
| `POST /api/v1/feedback/inspect` | [inspect_feedback](../../../branespace/surfaces/http/features/feedback/routes.py#L33) |

### H29 — governance/agent_run_policy/routes.py

Workflows: P24. Surface ports: `agent_run_policy_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-run-policy` | [get_policy](../../../branespace/surfaces/http/features/governance/agent_run_policy/routes.py#L106) |
| `PUT /api/v1/agent-run-policy` | [put_policy](../../../branespace/surfaces/http/features/governance/agent_run_policy/routes.py#L119) |

### H30 — governance/capabilities/routes.py

Workflows: P11, P15, P24. Surface ports: `capability_catalog_reader`, `capability_invocation_command`, `capability_invocation_preflight_reader`, `capability_invocation_trace_reader`, `local_http_capability_invocation_preflight_reader`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/capabilities` | [get_capabilities](../../../branespace/surfaces/http/features/governance/capabilities/routes.py#L32) |
| `POST /api/v1/capability-invocations` | [post_capability_invocation](../../../branespace/surfaces/http/features/governance/capabilities/routes.py#L48) |
| `GET /api/v1/capability-invocations/local-http-preflight` | [get_local_http_capability_invocation_preflight](../../../branespace/surfaces/http/features/governance/capabilities/routes.py#L132) |
| `GET /api/v1/capability-invocations/preflight` | [get_capability_invocation_preflight](../../../branespace/surfaces/http/features/governance/capabilities/routes.py#L193) |
| `GET /api/v1/capability-invocations/traces` | [get_capability_invocation_traces](../../../branespace/surfaces/http/features/governance/capabilities/routes.py#L248) |

### H31 — governance/channel_setup/routes.py

Workflows: P20. Surface ports: `channel_setup_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/channels/setup/catalog` | [get_channel_setup_catalog](../../../branespace/surfaces/http/features/governance/channel_setup/routes.py#L33) |
| `POST /api/v1/channels/setup/command` | [post_channel_setup_command](../../../branespace/surfaces/http/features/governance/channel_setup/routes.py#L46) |

### H32 — governance/computer_delegation_policy/routes.py

Workflows: P12, P24. Surface ports: `computer_delegation_policy_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/computer-delegation-policy` | [get_policy](../../../branespace/surfaces/http/features/governance/computer_delegation_policy/routes.py#L111) |
| `PUT /api/v1/computer-delegation-policy` | [put_policy](../../../branespace/surfaces/http/features/governance/computer_delegation_policy/routes.py#L124) |

### H33 — governance/connections/oauth_routes.py

Workflows: P14. Surface ports: `oauth_callback_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/connections/{connection_id}/oauth` | [authorization_status](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L90) |
| `POST /api/v1/connections/{connection_id}/oauth/actions/cancel` | [authorization_action](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L196) |
| `POST /api/v1/connections/{connection_id}/oauth/actions/disconnect` | [authorization_action](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L196) |
| `POST /api/v1/connections/{connection_id}/oauth/actions/reconcile` | [authorization_action](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L196) |
| `POST /api/v1/connections/{connection_id}/oauth/decide` | [authorization_setup](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L131) |
| `POST /api/v1/connections/{connection_id}/oauth/inspect` | [authorization_setup](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L131) |
| `POST /api/v1/connections/{connection_id}/oauth/prepare` | [authorization_setup](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L131) |
| `POST /api/v1/connections/{connection_id}/oauth/select` | [authorization_setup](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L131) |
| `GET /api/v1/oauth/callback` | [callback](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L53) |
| `GET /api/v1/oauth/complete` | [complete](../../../branespace/surfaces/http/features/governance/connections/oauth_routes.py#L84) |

### H34 — governance/connections/remote_tool_routes.py

Workflows: P11, P14. Surface ports: `remote_tool_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/agent-tool-remote-sources` | [list_sources](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L64) |
| `POST /api/v1/agent-tool-remote-sources` | [create_source](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L94) |
| `DELETE /api/v1/agent-tool-remote-sources/{source_id}` | [delete_source](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L134) |
| `GET /api/v1/agent-tool-remote-sources/{source_id}` | [get_source](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L78) |
| `PUT /api/v1/agent-tool-remote-sources/{source_id}` | [update_source](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L106) |
| `DELETE /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority` | [revoke_catalog](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L263) |
| `GET /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority` | [get_catalog_authority](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L219) |
| `PUT /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority` | [authorize_catalog](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L249) |
| `GET /api/v1/agent-tool-remote-sources/{source_id}/catalog-authority/{authority_requirement_id}` | [inspect_catalog_authority](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L230) |
| `GET /api/v1/agent-tool-remote-sources/{source_id}/catalog-operations` | [latest_catalog](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L303) |
| `POST /api/v1/agent-tool-remote-sources/{source_id}/catalog-operations` | [discover_catalog](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L289) |
| `GET /api/v1/agent-tool-remote-sources/{source_id}/catalog-operations/{operation_id}` | [inspect_catalog](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L317) |
| `POST /api/v1/agent-tool-remote-sources/{source_id}/disable` | [disable_source](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L120) |
| `DELETE /api/v1/agent-tool-remote-sources/{source_id}/remote-client-binding` | [delete_client_choice](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L201) |
| `GET /api/v1/agent-tool-remote-sources/{source_id}/remote-client-binding` | [get_client_choice](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L171) |
| `PUT /api/v1/agent-tool-remote-sources/{source_id}/remote-client-binding` | [put_client_choice](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L187) |
| `GET /api/v1/agent-tool-remote-sources/{source_id}/remote-client-options` | [get_client_options](../../../branespace/surfaces/http/features/governance/connections/remote_tool_routes.py#L155) |

### H35 — governance/connections/routes.py

Workflows: P14. Surface ports: `connection_command`, `connection_reader`.

| Method and path | Registered handler |
| --- | --- |
| `PUT /api/v1/connection-defaults/global` | [put_global_connection_default](../../../branespace/surfaces/http/features/governance/connections/routes.py#L194) |
| `GET /api/v1/connections` | [get_connections](../../../branespace/surfaces/http/features/governance/connections/routes.py#L36) |
| `POST /api/v1/connections` | [post_connection](../../../branespace/surfaces/http/features/governance/connections/routes.py#L71) |
| `DELETE /api/v1/connections/{connection_id}` | [delete_connection](../../../branespace/surfaces/http/features/governance/connections/routes.py#L168) |
| `PUT /api/v1/connections/{connection_id}` | [put_connection](../../../branespace/surfaces/http/features/governance/connections/routes.py#L107) |
| `POST /api/v1/connections/{connection_id}/disable` | [post_connection_disable](../../../branespace/surfaces/http/features/governance/connections/routes.py#L142) |

### H36 — governance/local_access/browser_binding_routes.py

Workflows: P04, P24. Surface ports: `browser_binding_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `CONNECT /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `DELETE /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `GET /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `HEAD /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `OPTIONS /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `PATCH /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `PUT /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `TRACE /api/v2/shell/browser-bindings` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `POST /api/v2/shell/browser-bindings/registration-challenges` | [create_registration_challenge](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L71) |
| `POST /api/v2/shell/browser-bindings/registrations` | [complete_registration](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L85) |
| `POST /api/v2/shell/browser-bindings/{binding_id}/inventory` | [complete_inventory](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L194) |
| `POST /api/v2/shell/browser-bindings/{binding_id}/management-challenges` | [create_management_challenge](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L175) |
| `POST /api/v2/shell/browser-bindings/{binding_id}/pairing-challenges` | [create_pairing_challenge](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L137) |
| `POST /api/v2/shell/browser-bindings/{binding_id}/pairings` | [complete_pairing](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L156) |
| `POST /api/v2/shell/browser-bindings/{binding_id}/renewal-challenges` | [create_renewal_challenge](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L99) |
| `POST /api/v2/shell/browser-bindings/{binding_id}/renewals` | [complete_renewal](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L118) |
| `POST /api/v2/shell/browser-bindings/{binding_id}/revocations` | [complete_revocation](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L213) |
| `CONNECT /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `DELETE /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `GET /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `HEAD /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `OPTIONS /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `PATCH /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `POST /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_unknown_browser_binding_route](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L245) |
| `PUT /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |
| `TRACE /api/v2/shell/browser-bindings/{unmatched_path:path}` | [reject_browser_binding_method](../../../branespace/surfaces/http/features/governance/local_access/browser_binding_routes.py#L232) |

### H37 — governance/local_access/identity_routes.py

Workflows: P01, M02. Surface ports: `local_identity_reader`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/identity/local` | [get_local_identity](../../../branespace/surfaces/http/features/governance/local_access/identity_routes.py#L19) |

### H38 — governance/local_access/presenter_routes.py

Workflows: P12, P24. Surface ports: `shell_session_reattachment_command`, `web_shell_presenter_bootstrap_command`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/shell/presenter-sessions` | [post_web_shell_presenter_session](../../../branespace/surfaces/http/features/governance/local_access/presenter_routes.py#L67) |
| `POST /api/v1/shell/session-reattachments` | [post_shell_session_reattachment_registration](../../../branespace/surfaces/http/features/governance/local_access/presenter_routes.py#L123) |
| `POST /api/v1/shell/session-reattachments/proofs` | [post_shell_session_reattachment_proof](../../../branespace/surfaces/http/features/governance/local_access/presenter_routes.py#L162) |

### H39 — governance/local_access/restart_routes.py

Workflows: P04, P08. Surface ports: `runtime_restart_command`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/shell/runtime/restart` | [restart_runtime](../../../branespace/surfaces/http/features/governance/local_access/restart_routes.py#L28) |

### H40 — governance/local_access/routes.py

Workflows: P01, P04. Surface ports: `shell_authority_handoff_command`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/shell/authority-handoff` | [post_shell_authority_handoff](../../../branespace/surfaces/http/features/governance/local_access/routes.py#L26) |

### H41 — governance/managed_contexts/routes.py

Workflows: M02, M05, I05. Surface ports: `managed_context_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/identity/contexts/attempts` | [start](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L90) |
| `POST /api/v1/identity/contexts/attempts/{attempt_id}/cancel` | [decide](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L113) |
| `POST /api/v1/identity/contexts/attempts/{attempt_id}/complete` | [decide](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L113) |
| `POST /api/v1/identity/contexts/attempts/{attempt_id}/inspect` | [inspect](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L100) |
| `POST /api/v1/identity/contexts/query` | [list_contexts](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L70) |
| `POST /api/v1/identity/contexts/review` | [review](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L80) |
| `POST /api/v1/identity/contexts/session/attempts/{attempt_id}/cancel` | [session_decide](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L186) |
| `POST /api/v1/identity/contexts/session/attempts/{attempt_id}/complete` | [session_decide](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L186) |
| `POST /api/v1/identity/contexts/session/attempts/{attempt_id}/inspect` | [session_inspect](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L173) |
| `POST /api/v1/identity/contexts/{context_id}/leave` | [leave](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L128) |
| `POST /api/v1/identity/contexts/{context_id}/session/end` | [session_state](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L158) |
| `POST /api/v1/identity/contexts/{context_id}/session/query` | [session_state](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L158) |
| `POST /api/v1/identity/contexts/{context_id}/session/start` | [session_start](../../../branespace/surfaces/http/features/governance/managed_contexts/routes.py#L141) |

### H42 — governance/managed_conversations/routes.py

Workflows: M03, M04, M13. Surface ports: `managed_conversation_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/managed/contexts/{context_id}/conversations/create` | [collection](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L81) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/metadata-operations/{operation_id}/inspect` | [inspect_metadata_operation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L129) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/operations/{operation_id}/inspect` | [inspect_operation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L110) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/presets/query` | [presets](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L96) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/query` | [collection](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L81) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/archive` | [managed_operation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L150) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/delete` | [managed_operation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L150) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/history` | [managed_operation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L150) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inspect` | [conversation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L182) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/rename` | [managed_operation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L150) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/restore` | [managed_operation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L150) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/turns` | [conversation](../../../branespace/surfaces/http/features/governance/managed_conversations/routes.py#L182) |

### H42a — governance/managed_conversations/artifact_routes.py

Workflows: M08, M13. Surface port: `managed_conversation_endpoint`; native material methods retain the current human session and exact joined workspace.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/managed/contexts/{context_id}/artifacts/imports/{operation_id}` | [import_artifact](../../../branespace/surfaces/http/features/governance/managed_conversations/artifact_routes.py#L17) |
| `POST /api/v1/managed/contexts/{context_id}/artifacts/imports/{operation_id}/inspect` | [inspect_import](../../../branespace/surfaces/http/features/governance/managed_conversations/artifact_routes.py#L55) |
| `POST /api/v1/managed/contexts/{context_id}/artifacts/{artifact_id}/versions/{version_id}/content` | [content](../../../branespace/surfaces/http/features/governance/managed_conversations/artifact_routes.py#L77) |

### H43 — governance/managed_queue/routes.py

Workflows: M05, M08, M13. Surface ports: `managed_queue_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/control` | [queue](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L86) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/enqueue` | [queue](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L86) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/query` | [queue](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L86) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/recipient` | [queue](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L86) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/{input_id}/edit` | [item](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L115) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/{input_id}/inspect` | [item](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L115) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/{input_id}/remove` | [item](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L115) |
| `POST /api/v1/managed/contexts/{context_id}/conversations/{conversation_id}/inputs/{input_id}/reorder` | [item](../../../branespace/surfaces/http/features/governance/managed_queue/routes.py#L115) |

### H44 — governance/permissions/routes.py

Workflows: P24. Surface ports: `permission_decision_reader`, `permission_grant_audit_reader`, `permission_grant_reader`, `permission_promptability_reader`, `permission_recovery_command`. These are personal routes; M12 uses the separately admitted [captain inspection commands](managed-workspace-rd.md#inspect-permitted-operational-metadata).

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/permission-decisions/inspect` | [get_permission_decision](../../../branespace/surfaces/http/features/governance/permissions/routes.py#L74) |
| `GET /api/v1/permission-grants` | [get_permission_grants](../../../branespace/surfaces/http/features/governance/permissions/routes.py#L20) |
| `GET /api/v1/permission-grants/audit` | [get_permission_grant_audit](../../../branespace/surfaces/http/features/governance/permissions/routes.py#L42) |
| `GET /api/v1/permission-promptability/system-gate` | [get_permission_promptability_system_gate](../../../branespace/surfaces/http/features/governance/permissions/routes.py#L103) |
| `POST /api/v1/permission-recovery/system-gate` | [post_permission_recovery_system_gate](../../../branespace/surfaces/http/features/governance/permissions/routes.py#L131) |

### H45 — governance/secrets/routes.py

Workflows: P14. Surface ports: `secret_command`.

| Method and path | Registered handler |
| --- | --- |
| `PUT /api/v1/connections/default-credential` | [put_default_connection_credential](../../../branespace/surfaces/http/features/governance/secrets/routes.py#L71) |
| `GET /api/v1/connections/default-credential-status` | [get_default_connection_credential_status](../../../branespace/surfaces/http/features/governance/secrets/routes.py#L38) |
| `POST /api/v1/connections/onboard` | [post_connection_onboard](../../../branespace/surfaces/http/features/governance/secrets/routes.py#L203) |
| `POST /api/v1/secrets/delete` | [post_secret_delete](../../../branespace/surfaces/http/features/governance/secrets/routes.py#L173) |
| `POST /api/v1/secrets/store` | [post_secret_store](../../../branespace/surfaces/http/features/governance/secrets/routes.py#L111) |
| `POST /api/v1/secrets/update` | [post_secret_update](../../../branespace/surfaces/http/features/governance/secrets/routes.py#L142) |

### H46 — memory/manager_routes.py

Workflows: P17. Surface ports: `memory_manager_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/memory/items/forget` | [post_memory_item_forget](../../../branespace/surfaces/http/features/memory/manager_routes.py#L68) |
| `POST /api/v1/memory/items/query` | [post_memory_items_query](../../../branespace/surfaces/http/features/memory/manager_routes.py#L39) |

### H47 — memory/routes.py

Workflows: P17. Surface ports: `memory_revectorization_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/memory-revectorizations` | [post_memory_revectorization](../../../branespace/surfaces/http/features/memory/routes.py#L114) |
| `POST /api/v1/memory-revectorizations/preview` | [preview_memory_revectorization](../../../branespace/surfaces/http/features/memory/routes.py#L81) |
| `GET /api/v1/memory-revectorizations/{job_id}` | [get_memory_revectorization](../../../branespace/surfaces/http/features/memory/routes.py#L216) |
| `POST /api/v1/memory-revectorizations/{job_id}/cancel` | [post_memory_revectorization_cancel](../../../branespace/surfaces/http/features/memory/routes.py#L175) |

### H48 — model_embedding_target_presets/routes.py

Workflows: P06, P18. Surface ports: `model_embedding_target_preset_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/model-embedding-target-presets` | [get_model_embedding_target_presets](../../../branespace/surfaces/http/features/model_embedding_target_presets/routes.py#L55) |
| `POST /api/v1/model-embedding-target-presets` | [post_model_embedding_target_preset](../../../branespace/surfaces/http/features/model_embedding_target_presets/routes.py#L147) |
| `DELETE /api/v1/model-embedding-target-presets/default` | [delete_model_embedding_target_preset_default](../../../branespace/surfaces/http/features/model_embedding_target_presets/routes.py#L110) |
| `PUT /api/v1/model-embedding-target-presets/default` | [put_model_embedding_target_preset_default](../../../branespace/surfaces/http/features/model_embedding_target_presets/routes.py#L75) |
| `DELETE /api/v1/model-embedding-target-presets/{preset_id}` | [delete_model_embedding_target_preset](../../../branespace/surfaces/http/features/model_embedding_target_presets/routes.py#L222) |
| `GET /api/v1/model-embedding-target-presets/{preset_id}` | [get_model_embedding_target_preset](../../../branespace/surfaces/http/features/model_embedding_target_presets/routes.py#L173) |
| `PUT /api/v1/model-embedding-target-presets/{preset_id}` | [put_model_embedding_target_preset](../../../branespace/surfaces/http/features/model_embedding_target_presets/routes.py#L191) |

### H49 — models/account_catalog_routes.py

Workflows: P08, P23, L01, L03. Surface ports: `model_provider_account_catalog_reader`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/model-provider-account-catalog/{provider_id}/query` | [post_model_provider_account_catalog_query](../../../branespace/surfaces/http/features/models/account_catalog_routes.py#L35) |

### H50 — models/routes.py

Workflows: P08, P23, L01. Surface ports: `model_provider_options_reader`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/model-provider-options/{provider_id}` | [get_model_provider_options](../../../branespace/surfaces/http/features/models/routes.py#L25) |

### H51 — models/usage_routes.py

Workflows: P08, P16. Surface ports: `model_token_usage_reader`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/model-token-usage` | [get_model_token_usage](../../../branespace/surfaces/http/features/models/usage_routes.py#L17) |

### H52 — notifications/routes.py

Workflows: P16. Surface ports: `notification_center_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/background-work` | [list_background_work](../../../branespace/surfaces/http/features/notifications/routes.py#L84) |
| `GET /api/v1/notifications` | [list_notifications](../../../branespace/surfaces/http/features/notifications/routes.py#L25) |
| `POST /api/v1/notifications/{notification_id}/attention` | [set_notification_attention](../../../branespace/surfaces/http/features/notifications/routes.py#L54) |

### H53 — onboarding/routes.py

Workflows: P05, P08, P23, L01. Surface ports: `onboarding_command`, `onboarding_reader`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/onboarding` | [get_onboarding](../../../branespace/surfaces/http/features/onboarding/routes.py#L134) |
| `POST /api/v1/onboarding/apply` | [post_onboarding_apply](../../../branespace/surfaces/http/features/onboarding/routes.py#L206) |
| `GET /api/v1/onboarding/native-tool-options` | [get_native_tool_options](../../../branespace/surfaces/http/features/onboarding/routes.py#L105) |
| `POST /api/v1/onboarding/native-tool-options/check` | [check_native_tool_compatibility](../../../branespace/surfaces/http/features/onboarding/routes.py#L70) |
| `POST /api/v1/onboarding/native-tool-options/query` | [query_native_tool_options](../../../branespace/surfaces/http/features/onboarding/routes.py#L39) |
| `POST /api/v1/onboarding/prepare-provider` | [post_onboarding_prepare_provider](../../../branespace/surfaces/http/features/onboarding/routes.py#L162) |

### H54 — operational/routes.py

Workflows: P16, P18, P23. Surface ports: `operational_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/operational-failures/{failure_id}/actions` | [post_operational_failure_action](../../../branespace/surfaces/http/features/operational/routes.py#L85) |
| `GET /api/v1/operational-failures/{failure_id}/history` | [get_operational_failure_history](../../../branespace/surfaces/http/features/operational/routes.py#L49) |
| `GET /api/v1/operational-status` | [get_operational_status](../../../branespace/surfaces/http/features/operational/routes.py#L28) |

### H55 — relevance/relevance_federation/routes.py

Workflows: P18. Surface ports: `relevance_federation_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/relevance-federations/authorizations` | [get_relevance_authorizations](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L202) |
| `POST /api/v1/relevance-federations/authorizations/grant` | [grant_relevance_authorization](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L228) |
| `POST /api/v1/relevance-federations/authorizations/revoke` | [revoke_relevance_authorization](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L254) |
| `POST /api/v1/relevance-federations/embedding-authorizations/grant` | [grant_relevance_embedding_authorization](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L150) |
| `GET /api/v1/relevance-federations/indexes` | [inspect_indexes](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L62) |
| `POST /api/v1/relevance-federations/indexes/reindex` | [start_reindex](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L74) |
| `GET /api/v1/relevance-federations/maintenance-authorizations` | [get_relevance_maintenance_authorizations](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L105) |
| `POST /api/v1/relevance-federations/maintenance-authorizations/grant` | [grant_relevance_maintenance_authorization](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L123) |
| `POST /api/v1/relevance-federations/maintenance-authorizations/revoke` | [revoke_relevance_maintenance_authorization](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L175) |
| `POST /api/v1/relevance-federations/query` | [post_relevance_federation_query](../../../branespace/surfaces/http/features/relevance/relevance_federation/routes.py#L280) |

### H56 — relevance/spatial_semantic_neighborhoods/routes.py

Workflows: P18, P23, L03. Surface ports: `spatial_semantic_neighborhood_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/spatial-semantic-neighborhoods/paged-query` | [post_spatial_semantic_neighborhood_page_query](../../../branespace/surfaces/http/features/relevance/spatial_semantic_neighborhoods/routes.py#L88) |
| `POST /api/v1/spatial-semantic-neighborhoods/query` | [post_spatial_semantic_neighborhood_query](../../../branespace/surfaces/http/features/relevance/spatial_semantic_neighborhoods/routes.py#L50) |

### H57 — relevance/spatial_semantic_record_neighborhoods/routes.py

Workflows: P18, P23, L03. Surface ports: `spatial_semantic_record_neighborhood_endpoint`.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/spatial-semantic-record-neighborhoods/paged-query` | [post_spatial_semantic_record_neighborhood_page_query](../../../branespace/surfaces/http/features/relevance/spatial_semantic_record_neighborhoods/routes.py#L76) |
| `POST /api/v1/spatial-semantic-record-neighborhoods/query` | [post_spatial_semantic_record_neighborhood_query](../../../branespace/surfaces/http/features/relevance/spatial_semantic_record_neighborhoods/routes.py#L45) |

### H58 — substrate_inspection/routes.py

Workflows: P07, P15, P16, G01. Surface ports: `brane_registry_reader`, `event_ledger_reader`, `object_store_reader`, `relation_registry_reader`, `runtime_job_reader`, `runtime_move_reader`, `runtime_run_reader`, `setting_registry_reader`, `status_service`.

| Method and path | Registered handler |
| --- | --- |
| `GET /api/v1/branes` | [get_branes](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L27) |
| `GET /api/v1/events` | [get_events](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L50) |
| `GET /api/v1/jobs` | [get_jobs](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L190) |
| `GET /api/v1/moves` | [get_moves](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L225) |
| `GET /api/v1/objects/{object_id}` | [get_object](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L147) |
| `GET /api/v1/relations` | [get_relations](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L164) |
| `GET /api/v1/runs` | [get_runs](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L204) |
| `GET /api/v1/settings` | [get_settings](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L249) |
| `GET /api/v1/status` | [get_status](../../../branespace/surfaces/http/features/substrate_inspection/routes.py#L276) |

## Managed service HTTP

Workflows: M01, M02, M03, M04, M05, M08, M13. These routes use their separate composition and authority described above.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/managed/v1/artifact-imports` | [import_artifact](../../../branespace/surfaces/http/features/governance/managed_access/artifact_routes.py#L18) |
| `POST /api/managed/v1/artifact-imports/{operation_id}/inspect` | [inspect_import](../../../branespace/surfaces/http/features/governance/managed_access/artifact_routes.py#L48) |
| `GET /api/managed/v1/artifacts/{artifact_id}/versions/{version_id}/content` | [artifact_content](../../../branespace/surfaces/http/features/governance/managed_access/artifact_routes.py#L67) |
| `GET /api/managed/v1/conversation-presets` | [conversation_presets](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L85) |
| `GET /api/managed/v1/conversations` | [list_conversations](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L129) |
| `POST /api/managed/v1/conversations` | [create](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L103) |
| `POST /api/managed/v1/conversations/metadata-operations/{operation_id}/inspect` | [inspect_metadata_operation](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L160) |
| `DELETE /api/managed/v1/conversations/{conversation_id}` | [delete_conversation](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L223) |
| `GET /api/managed/v1/conversations/{conversation_id}` | [get_conversation](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L146) |
| `POST /api/managed/v1/conversations/{conversation_id}/archive` | [archive_conversation](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L213) |
| `POST /api/managed/v1/conversations/{conversation_id}/cleanup` | [cleanup_conversation](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L228) |
| `GET /api/managed/v1/conversations/{conversation_id}/history` | [conversation_history](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L181) |
| `GET /api/managed/v1/conversations/{conversation_id}/inputs` | [list_inputs](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L44) |
| `POST /api/managed/v1/conversations/{conversation_id}/inputs` | [enqueue](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L49) |
| `POST /api/managed/v1/conversations/{conversation_id}/inputs/control` | [control](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L54) |
| `GET /api/managed/v1/conversations/{conversation_id}/inputs/{input_id}` | [detail](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L59) |
| `GET /api/managed/v1/conversations/{conversation_id}/inputs/recipient/{preset_id}/{preset_revision}` | [recipient](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L64) |
| `POST /api/managed/v1/conversations/{conversation_id}/inputs/{input_id}/edit` | [edit](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L71) |
| `POST /api/managed/v1/conversations/{conversation_id}/inputs/{input_id}/hold` | [hold](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L86) |
| `POST /api/managed/v1/conversations/{conversation_id}/inputs/{input_id}/promote` | [promote](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L91) |
| `POST /api/managed/v1/conversations/{conversation_id}/inputs/{input_id}/remove` | [remove](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L81) |
| `POST /api/managed/v1/conversations/{conversation_id}/inputs/{input_id}/reorder` | [reorder](../../../branespace/surfaces/http/features/governance/managed_access/queue_routes.py#L76) |
| `POST /api/managed/v1/conversations/{conversation_id}/rename` | [rename_conversation](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L208) |
| `POST /api/managed/v1/conversations/{conversation_id}/restore` | [restore_conversation](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L218) |
| `GET /api/managed/v1/deployment` | [deployment](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L49) |
| `POST /api/managed/v1/execution/complete` | [complete](../../../branespace/surfaces/http/features/governance/managed_access/execution_routes.py#L42) |
| `POST /api/managed/v1/execution/model/evidence` | [model_evidence](../../../branespace/surfaces/http/features/governance/managed_access/execution_routes.py#L37) |
| `POST /api/managed/v1/execution/model/start` | [model_start](../../../branespace/surfaces/http/features/governance/managed_access/execution_routes.py#L32) |
| `POST /api/managed/v1/execution/node/proof` | [node_proof](../../../branespace/surfaces/http/features/governance/managed_access/execution_routes.py#L22) |
| `POST /api/managed/v1/execution/turns` | [submit](../../../branespace/surfaces/http/features/governance/managed_access/execution_routes.py#L27) |
| `GET /api/managed/v1/profile` | [profile](../../../branespace/surfaces/http/features/governance/managed_access/routes.py#L76) |

## Pre-Core setup HTTP

Workflows: P02, P04, M01, M06. These routes use their separate composition and authority described above.

| Method and path | Registered handler |
| --- | --- |
| `POST /api/v1/storage-setup/abandon` | [abandon](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L197) |
| `POST /api/v1/storage-setup/authority-handoff` | [handoff](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L153) |
| `POST /api/v1/storage-setup/cleanup` | [cleanup](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L192) |
| `POST /api/v1/storage-setup/continue` | [continue_setup](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L213) |
| `POST /api/v1/storage-setup/create` | [create](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L182) |
| `POST /api/v1/storage-setup/inspect` | [inspect](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L166) |
| `POST /api/v1/storage-setup/maintain` | [maintain](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L202) |
| `POST /api/v1/storage-setup/prepare` | [prepare](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L177) |
| `POST /api/v1/storage-setup/reconcile` | [reconcile](../../../branespace/surfaces/http/features/governance/storage_setup/routes.py#L187) |

## CLI command paths

The handler link identifies code, including the underlying function of a partial.
A family can span several workflows; each handler still needs the detailed trace
listed above. No command was executed to collect this registration.

### agent-runs

Workflows: P06, P08, P10, P11, P12, P15, P24.

| Command path | Registered handler |
| --- | --- |
| `agent-runs authority grant` | [run_agent_runs_authority_grant](../../../branespace/app/cli/commands/agentic/agents.py#L612) |
| `agent-runs authority revoke` | [run_agent_runs_authority_revoke](../../../branespace/app/cli/commands/agentic/agents.py#L616) |
| `agent-runs function-tool-inspect` | [run_function_tool_inspect](../../../branespace/app/cli/sequential/function_tool_inspection.py#L15) |
| `agent-runs function-tool-presets delete` | [run](../../../branespace/app/cli/sequential/function_tool_presets.py#L46) |
| `agent-runs function-tool-presets list` | [run](../../../branespace/app/cli/sequential/function_tool_presets.py#L46) |
| `agent-runs function-tool-presets show` | [run](../../../branespace/app/cli/sequential/function_tool_presets.py#L46) |
| `agent-runs inspect` | [run_agent_runs_inspect](../../../branespace/app/cli/sequential/sequential_agent_runs.py#L428) |
| `agent-runs invoke` | [run_agent_runs_invoke](../../../branespace/app/cli/commands/agentic/agents.py#L586) |
| `agent-runs memory-authority grant` | [run_memory_aware_agent_run_authority_grant](../../../branespace/app/cli/commands/agentic/agents.py#L799) |
| `agent-runs memory-authority revoke` | [run_memory_aware_agent_run_authority_revoke](../../../branespace/app/cli/commands/agentic/agents.py#L803) |
| `agent-runs memory-aware-invoke` | [run_memory_aware_agent_run_invoke](../../../branespace/app/cli/commands/agentic/agents.py#L771) |
| `agent-runs presets clear-default` | [run_agent_run_presets_clear_default](../../../branespace/app/cli/commands/agentic/agents.py#L711) |
| `agent-runs presets create` | [run_agent_run_presets_create](../../../branespace/app/cli/commands/agentic/agents.py#L647) |
| `agent-runs presets delete` | [run_agent_run_presets_delete](../../../branespace/app/cli/commands/agentic/agents.py#L679) |
| `agent-runs presets list` | [run_agent_run_presets_list](../../../branespace/app/cli/commands/agentic/agents.py#L620) |
| `agent-runs presets replace` | [run_agent_run_presets_replace](../../../branespace/app/cli/commands/agentic/agents.py#L662) |
| `agent-runs presets set-default` | [run_agent_run_presets_set_default](../../../branespace/app/cli/commands/agentic/agents.py#L695) |
| `agent-runs presets show` | [run_agent_run_presets_show](../../../branespace/app/cli/commands/agentic/agents.py#L634) |
| `agent-runs sequential-approve` | [run_agent_runs_sequential_approve](../../../branespace/app/cli/sequential/sequential_agent_runs.py#L409) |
| `agent-runs sequential-invoke` | [run_agent_runs_sequential_invoke](../../../branespace/app/cli/sequential/sequential_agent_runs.py#L293) |
| `agent-runs sequential-presets clear-default` | [run_clear_default](../../../branespace/app/cli/sequential/sequential_agent_run_presets.py#L147) |
| `agent-runs sequential-presets delete` | [run_delete](../../../branespace/app/cli/sequential/sequential_agent_run_presets.py#L116) |
| `agent-runs sequential-presets list` | [run_list](../../../branespace/app/cli/sequential/sequential_agent_run_presets.py#L82) |
| `agent-runs sequential-presets set-default` | [run_set_default](../../../branespace/app/cli/sequential/sequential_agent_run_presets.py#L131) |
| `agent-runs sequential-presets show` | [run_show](../../../branespace/app/cli/sequential/sequential_agent_run_presets.py#L104) |

### agent-sessions

Workflows: P07, P08, P09, P11, P15.

| Command path | Registered handler |
| --- | --- |
| `agent-sessions archive` | [run_archive](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L271) |
| `agent-sessions cancel` | [run_cancel](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L296) |
| `agent-sessions create` | [run_create](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L181) |
| `agent-sessions list` | [run_list](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L164) |
| `agent-sessions rename` | [run_rename](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L254) |
| `agent-sessions restore` | [run_restore](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L275) |
| `agent-sessions run-tools` | [run](../../../branespace/app/cli/sequential/function_tool_run.py#L128) |
| `agent-sessions show` | [run_show](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L196) |
| `agent-sessions submit` | [run_submit](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L233) |
| `agent-sessions tool-receipts` | [run_tool_receipts](../../../branespace/app/cli/sequential/function_tool_inspection.py#L30) |
| `agent-sessions turn` | [run_turn](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L221) |
| `agent-sessions watch` | [run_watch](../../../branespace/app/cli/commands/agentic/agent_sessions.py#L313) |

### agent-tools

Workflows: P11, P12, P14.

| Command path | Registered handler |
| --- | --- |
| `agent-tools catalog-grant-requirement authorize` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools catalog-grant-requirement revoke` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools catalog-grant-requirement show` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools grant-requirements authorize-all` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools grant-requirements list` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools grant-requirements revoke` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools list` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools refresh` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools remembered-approvals list` | [run_consents](../../../branespace/app/cli/commands/agentic/agent_tool_consents.py#L25) |
| `agent-tools remembered-approvals revoke` | [run_consents](../../../branespace/app/cli/commands/agentic/agent_tool_consents.py#L25) |
| `agent-tools remote-clients clear` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools remote-clients list` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools remote-clients select` | [run_setup](../../../branespace/app/cli/commands/agentic/agent_tool_setup.py#L106) |
| `agent-tools remote-sources create` | [run_remote_sources](../../../branespace/app/cli/commands/agentic/agent_tools.py#L75) |
| `agent-tools remote-sources delete` | [run_remote_sources](../../../branespace/app/cli/commands/agentic/agent_tools.py#L75) |
| `agent-tools remote-sources disable` | [run_remote_sources](../../../branespace/app/cli/commands/agentic/agent_tools.py#L75) |
| `agent-tools remote-sources list` | [run_remote_sources](../../../branespace/app/cli/commands/agentic/agent_tools.py#L75) |
| `agent-tools remote-sources update` | [run_remote_sources](../../../branespace/app/cli/commands/agentic/agent_tools.py#L75) |

### artifacts

Workflows: P13.

| Command path | Registered handler |
| --- | --- |
| `artifacts import` | [run_artifact_import](../../../branespace/app/cli/commands/agentic/artifacts.py#L53) |

### backup

Workflows: P22.

| Command path | Registered handler |
| --- | --- |
| `backup create` | [run_backup_create](../../../branespace/app/cli/main/backups.py#L88) |
| `backup restore` | [run_backup_restore](../../../branespace/app/cli/main/backups.py#L123) |
| `backup verify` | [run_backup_verify](../../../branespace/app/cli/main/backups.py#L108) |

### capability-admissions

Workflows: P24.

| Command path | Registered handler |
| --- | --- |
| `capability-admissions inspect` | [run_capability_admissions_inspect](../../../branespace/app/cli/commands/agentic/capabilities.py#L639) |

### capability-bindings

Workflows: P24.

| Command path | Registered handler |
| --- | --- |
| `capability-bindings inspect` | [run_capability_bindings_inspect](../../../branespace/app/cli/commands/agentic/capabilities.py#L656) |

### capability-invocations

Workflows: P11, P15, P24.

| Command path | Registered handler |
| --- | --- |
| `capability-invocations invoke` | [run_capability_invocations_invoke](../../../branespace/app/cli/commands/agentic/capabilities.py#L690) |
| `capability-invocations preflight` | [run_capability_invocations_preflight](../../../branespace/app/cli/commands/agentic/capabilities.py#L672) |
| `capability-invocations traces` | [run_capability_invocations_traces](../../../branespace/app/cli/commands/agentic/capabilities.py#L726) |

### capability-routes

Workflows: P24.

| Command path | Registered handler |
| --- | --- |
| `capability-routes inspect` | [run_capability_routes_inspect](../../../branespace/app/cli/commands/agentic/capabilities.py#L741) |

### channels

Workflows: P20.

| Command path | Registered handler |
| --- | --- |
| `channels authorize-transport` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |
| `channels enable` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |
| `channels inspect` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |
| `channels list` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |
| `channels pair` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |
| `channels pause` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |
| `channels revoke` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |
| `channels run` | [run](../../../branespace/app/cli/commands/common/channels.py#L139) |

### computer-executions

Workflows: P13.

| Command path | Registered handler |
| --- | --- |
| `computer-executions approve` | [run_computer_executions_approve](../../../branespace/app/cli/commands/agentic/computer_executions.py#L302) |
| `computer-executions execute` | [run_computer_executions_execute](../../../branespace/app/cli/commands/agentic/computer_executions.py#L196) |
| `computer-executions show` | [run_computer_executions_show](../../../branespace/app/cli/commands/agentic/computer_executions.py#L315) |

### computer-resources

Workflows: P13.

| Command path | Registered handler |
| --- | --- |
| `computer-resources list` | [run_computer_resources_list](../../../branespace/app/cli/commands/agentic/computer_executions.py#L165) |

### connections

Workflows: P14.

| Command path | Registered handler |
| --- | --- |
| `connections create` | [run_connections_create](../../../branespace/app/cli/commands/common/administration.py#L791) |
| `connections default-set` | [run_connections_default_set](../../../branespace/app/cli/commands/common/administration.py#L919) |
| `connections delete` | [run_connections_delete](../../../branespace/app/cli/commands/common/administration.py#L900) |
| `connections disable` | [run_connections_disable](../../../branespace/app/cli/commands/common/administration.py#L876) |
| `connections inspect` | [run_connections_inspect](../../../branespace/app/cli/commands/common/administration.py#L949) |
| `connections list` | [run_connections_list](../../../branespace/app/cli/commands/common/administration.py#L938) |
| `connections oauth connect` | [run_with_runtime](../../../branespace/app/cli/commands/common/oauth_authorizations.py#L139) |
| `connections oauth disconnect` | [run_disconnect](../../../branespace/app/cli/commands/common/oauth_authorizations.py#L111) |
| `connections oauth reauthorize` | [run_with_runtime](../../../branespace/app/cli/commands/common/oauth_authorizations.py#L139) |
| `connections oauth reconcile` | [run_with_runtime](../../../branespace/app/cli/commands/common/oauth_authorizations.py#L139) |
| `connections oauth recover-tool-use` | [run_recover_tool_use](../../../branespace/app/cli/commands/common/oauth_authorizations.py#L187) |
| `connections oauth show` | [run_show](../../../branespace/app/cli/commands/common/oauth_authorizations.py#L99) |
| `connections oauth-client-registrations register` | [run_register](../../../branespace/app/cli/commands/common/oauth_clients.py#L130) |
| `connections oauth-client-registrations show` | [run_show](../../../branespace/app/cli/commands/common/oauth_clients.py#L115) |
| `connections oauth-client-selections select` | [run_select](../../../branespace/app/cli/commands/common/oauth_clients.py#L200) |
| `connections oauth-client-selections show` | [run_selection_show](../../../branespace/app/cli/commands/common/oauth_clients.py#L187) |
| `connections onboard` | [run_connections_onboard](../../../branespace/app/cli/commands/common/administration.py#L815) |
| `connections update` | [run_connections_update](../../../branespace/app/cli/commands/common/administration.py#L852) |

### construction

Workflows: P10.

| Command path | Registered handler |
| --- | --- |
| `construction apply` | [run_construction_apply](../../../branespace/app/cli/commands/agentic/construction.py#L91) |

### conversations

Workflows: P07, P08, P10, P15.

| Command path | Registered handler |
| --- | --- |
| `conversations append-capability-result-message` | [run_conversations_append_capability_result_message](../../../branespace/app/cli/commands/agentic/conversations.py#L157) |
| `conversations append-text-message` | [run_conversations_append_text_message](../../../branespace/app/cli/commands/agentic/conversations.py#L139) |
| `conversations causality capability-request` | [run_conversations_causality_capability_request](../../../branespace/app/cli/commands/agentic/conversations.py#L400) |
| `conversations causality model-request` | [run_conversations_causality_model_request](../../../branespace/app/cli/commands/agentic/conversations.py#L386) |
| `conversations context preview` | [run_conversations_context_preview](../../../branespace/app/cli/commands/agentic/conversations.py#L94) |
| `conversations context-model-turn` | [run_conversations_context_model_turn](../../../branespace/app/cli/commands/agentic/conversations.py#L216) |
| `conversations create-text-message` | [run_conversations_create_text_message](../../../branespace/app/cli/commands/agentic/conversations.py#L122) |
| `conversations inspect` | [run_conversations_inspect](../../../branespace/app/cli/commands/agentic/conversations.py#L299) |
| `conversations list` | [run_conversations_list](../../../branespace/app/cli/commands/agentic/conversations.py#L282) |
| `conversations main ensure` | [run_conversations_main_ensure](../../../branespace/app/cli/commands/agentic/conversations.py#L40) |
| `conversations main inspect` | [run_conversations_main_inspect](../../../branespace/app/cli/commands/agentic/conversations.py#L55) |
| `conversations main window` | [run_conversations_main_window](../../../branespace/app/cli/commands/agentic/conversations.py#L61) |
| `conversations messages inspect` | [run_conversations_message_inspect](../../../branespace/app/cli/commands/agentic/conversations.py#L313) |
| `conversations model-turn` | [run_conversations_model_turn](../../../branespace/app/cli/commands/agentic/conversations.py#L194) |
| `conversations provenance capability-invocation` | [run_conversations_provenance_capability_invocation](../../../branespace/app/cli/commands/agentic/conversations.py#L372) |
| `conversations provenance capability-result-message` | [run_conversations_provenance_capability_result_message](../../../branespace/app/cli/commands/agentic/conversations.py#L356) |
| `conversations provenance invocation` | [run_conversations_provenance_invocation](../../../branespace/app/cli/commands/agentic/conversations.py#L342) |
| `conversations provenance message` | [run_conversations_provenance_message](../../../branespace/app/cli/commands/agentic/conversations.py#L328) |
| `conversations record-model-capability-request` | [run_conversations_record_model_capability_request](../../../branespace/app/cli/commands/agentic/conversations.py#L176) |
| `conversations turn-step inspect` | [run_conversations_turn_step_inspect](../../../branespace/app/cli/commands/agentic/conversations.py#L414) |
| `conversations window` | [run_conversations_window](../../../branespace/app/cli/commands/agentic/conversations.py#L253) |

### dev

Workflows: P01, P08, P23.

| Command path | Registered handler |
| --- | --- |
| `dev` | [run_dev](../../../branespace/app/cli/main/node.py#L244) |

### doctor

Workflows: P04, P05.

| Command path | Registered handler |
| --- | --- |
| `doctor` | [run_doctor](../../../branespace/app/cli/main/__init__.py#L804) |

### identity

Workflows: P01, M01, M02, I05.

| Command path | Registered handler |
| --- | --- |
| `identity activate` | [run_identity](../../../branespace/app/cli/commands/common/identity.py#L36) |
| `identity inspect` | [run_identity](../../../branespace/app/cli/commands/common/identity.py#L36) |
| `identity provision` | [run_identity](../../../branespace/app/cli/commands/common/identity.py#L36) |
| `identity revoke` | [run_identity](../../../branespace/app/cli/commands/common/identity.py#L36) |

### init

Workflows: P01, P02.

| Command path | Registered handler |
| --- | --- |
| `init` | [run_init](../../../branespace/app/cli/main/node.py#L178) |

### managed

Workflows: M02, M04, M05, I05.

| Command path | Registered handler |
| --- | --- |
| `managed inspect` | [run_managed_context](../../../branespace/app/cli/commands/common/managed_contexts.py#L69) |
| `managed join` | [run_managed_context](../../../branespace/app/cli/commands/common/managed_contexts.py#L69) |
| `managed leave` | [run_managed_context](../../../branespace/app/cli/commands/common/managed_contexts.py#L69) |
| `managed node inspect` | [run_managed_node](../../../branespace/app/cli/commands/common/managed_nodes.py#L29) |
| `managed node prepare` | [run_managed_node](../../../branespace/app/cli/commands/common/managed_nodes.py#L29) |
| `managed node prove` | [run_managed_node](../../../branespace/app/cli/commands/common/managed_nodes.py#L29) |
| `managed rejoin` | [run_managed_context](../../../branespace/app/cli/commands/common/managed_contexts.py#L69) |

### managed-service

Workflows: M01, M02, M04, M06, M07, M12.

| Command path | Registered handler |
| --- | --- |
| `managed-service backup create` | [run_backup](../../../branespace/app/cli/commands/managed_service/restore.py#L74) |
| `managed-service cleanup` | [run_managed_service_command](../../../branespace/app/cli/commands/common/managed_service.py#L50) |
| `managed-service drain` | [run_managed_service_command](../../../branespace/app/cli/commands/common/managed_service.py#L50) |
| `managed-service identity activate` | [run_managed_service_identity](../../../branespace/app/cli/commands/common/identity.py#L90) |
| `managed-service identity inspect` | [run_managed_service_identity](../../../branespace/app/cli/commands/common/identity.py#L90) |
| `managed-service identity provision` | [run_managed_service_identity](../../../branespace/app/cli/commands/common/identity.py#L90) |
| `managed-service identity revoke` | [run_managed_service_identity](../../../branespace/app/cli/commands/common/identity.py#L90) |
| `managed-service init` | [run_managed_storage_command](../../../branespace/app/cli/commands/common/managed_storage.py#L30) |
| `managed-service inspect` | [run_managed_service_command](../../../branespace/app/cli/commands/common/managed_service.py#L50) |
| `managed-service maintain` | [run_managed_storage_command](../../../branespace/app/cli/commands/common/managed_storage.py#L30) |
| `managed-service model-authority grant` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service model-authority inspect` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service model-authority revoke` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service node enroll` | [run_managed_service_node](../../../branespace/app/cli/commands/common/managed_service_nodes.py#L49) |
| `managed-service node inspect` | [run_managed_service_node](../../../branespace/app/cli/commands/common/managed_service_nodes.py#L49) |
| `managed-service node revoke` | [run_managed_service_node](../../../branespace/app/cli/commands/common/managed_service_nodes.py#L49) |
| `managed-service plugin activate` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service plugin disable` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service plugin enable` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service plugin install` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service plugin list` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service preset create` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service preset delete` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service preset list` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service preset replace` | [run_setup](../../../branespace/app/cli/commands/managed_service/setup.py#L53) |
| `managed-service restore apply` | [run_restore](../../../branespace/app/cli/commands/managed_service/restore.py#L104) |
| `managed-service restore inspect` | [run_restore](../../../branespace/app/cli/commands/managed_service/restore.py#L104) |
| `managed-service restore prepare` | [run_restore](../../../branespace/app/cli/commands/managed_service/restore.py#L104) |
| `managed-service restore reconcile` | [run_restore](../../../branespace/app/cli/commands/managed_service/restore.py#L104) |
| `managed-service resume` | [run_managed_service_command](../../../branespace/app/cli/commands/common/managed_service.py#L50) |
| `managed-service serve` | [run_managed_service_command](../../../branespace/app/cli/commands/common/managed_service.py#L50) |

### memory

Workflows: P17.

| Command path | Registered handler |
| --- | --- |
| `memory revectorize cancel` | [run_memory_revectorize_cancel](../../../branespace/app/cli/commands/agentic/memory.py#L164) |
| `memory revectorize start` | [run_memory_revectorize_start](../../../branespace/app/cli/commands/agentic/memory.py#L125) |
| `memory revectorize status` | [run_memory_revectorize_status](../../../branespace/app/cli/commands/agentic/memory.py#L190) |

### model-embedding

Workflows: P06, P18, P24.

| Command path | Registered handler |
| --- | --- |
| `model-embedding authority grant` | [run_model_embedding_authority_grant](../../../branespace/app/cli/commands/agentic/agents.py#L901) |
| `model-embedding authority revoke` | [run_model_embedding_authority_revoke](../../../branespace/app/cli/commands/agentic/agents.py#L905) |
| `model-embedding presets clear-default` | [run_model_embedding_presets_clear_default](../../../branespace/app/cli/commands/agentic/model_embedding_presets.py#L190) |
| `model-embedding presets create` | [run_model_embedding_presets_create](../../../branespace/app/cli/commands/agentic/model_embedding_presets.py#L126) |
| `model-embedding presets delete` | [run_model_embedding_presets_delete](../../../branespace/app/cli/commands/agentic/model_embedding_presets.py#L158) |
| `model-embedding presets list` | [run_model_embedding_presets_list](../../../branespace/app/cli/commands/agentic/model_embedding_presets.py#L99) |
| `model-embedding presets replace` | [run_model_embedding_presets_replace](../../../branespace/app/cli/commands/agentic/model_embedding_presets.py#L141) |
| `model-embedding presets set-default` | [run_model_embedding_presets_set_default](../../../branespace/app/cli/commands/agentic/model_embedding_presets.py#L174) |
| `model-embedding presets show` | [run_model_embedding_presets_show](../../../branespace/app/cli/commands/agentic/model_embedding_presets.py#L113) |

### model-inference

Workflows: P08, P24.

| Command path | Registered handler |
| --- | --- |
| `model-inference authority grant` | [run_model_inference_authority_grant](../../../branespace/app/cli/commands/agentic/agents.py#L863) |
| `model-inference authority revoke` | [run_model_inference_authority_revoke](../../../branespace/app/cli/commands/agentic/agents.py#L882) |
| `model-inference invoke` | [run_model_inference_invoke](../../../branespace/app/cli/commands/agentic/agents.py#L844) |

### model-provider-account-catalog

Workflows: P08, P23, L03.

| Command path | Registered handler |
| --- | --- |
| `model-provider-account-catalog list` | [run_model_provider_account_catalog_list](../../../branespace/app/cli/commands/agentic/agents.py#L840) |

### model-provider-options

Workflows: P08.

| Command path | Registered handler |
| --- | --- |
| `model-provider-options list` | [run_model_provider_options_list](../../../branespace/app/cli/commands/agentic/agents.py#L836) |

### onboarding

Workflows: P05, P08, P23.

| Command path | Registered handler |
| --- | --- |
| `onboarding apply` | [run_onboarding_apply](../../../branespace/app/cli/commands/common/onboarding.py#L180) |
| `onboarding plan` | [run_onboarding_plan](../../../branespace/app/cli/commands/common/onboarding.py#L171) |
| `onboarding prepare-provider` | [run_onboarding_prepare_provider](../../../branespace/app/cli/commands/common/onboarding.py#L217) |
| `onboarding status` | [run_onboarding_status](../../../branespace/app/cli/commands/common/onboarding.py#L136) |

### permission-decisions

Workflows: P24.

| Command path | Registered handler |
| --- | --- |
| `permission-decisions inspect` | [run_permission_decisions_inspect](../../../branespace/app/cli/commands/agentic/capabilities.py#L597) |

### permission-grants

Workflows: P24.

| Command path | Registered handler |
| --- | --- |
| `permission-grants audit` | [run_permission_grants_audit](../../../branespace/app/cli/commands/agentic/capabilities.py#L536) |
| `permission-grants grant` | [run_permission_grants_grant](../../../branespace/app/cli/commands/agentic/capabilities.py#L553) |
| `permission-grants list` | [run_permission_grants_list](../../../branespace/app/cli/commands/agentic/capabilities.py#L520) |
| `permission-grants revoke` | [run_permission_grants_revoke](../../../branespace/app/cli/commands/agentic/capabilities.py#L575) |

### permission-prompts

Workflows: P24.

| Command path | Registered handler |
| --- | --- |
| `permission-prompts inspect-system-gate` | [run_permission_prompts_inspect_system_gate](../../../branespace/app/cli/commands/agentic/capabilities.py#L613) |
| `permission-prompts recover-system-gate` | [run_permission_prompts_recover_system_gate](../../../branespace/app/cli/commands/agentic/capabilities.py#L623) |

### plugin-registries

Workflows: P05.

| Command path | Registered handler |
| --- | --- |
| `plugin-registries add` | [run_plugin_registries_add](../../../branespace/app/cli/commands/common/plugin_registries.py#L171) |
| `plugin-registries catalog` | [run_plugin_registries_catalog](../../../branespace/app/cli/commands/common/plugin_registries.py#L242) |
| `plugin-registries delete` | [run_plugin_registries_delete](../../../branespace/app/cli/commands/common/plugin_registries.py#L221) |
| `plugin-registries inspect` | [run_plugin_registries_inspect](../../../branespace/app/cli/commands/common/plugin_registries.py#L146) |
| `plugin-registries list` | [run_plugin_registries_list](../../../branespace/app/cli/commands/common/plugin_registries.py#L134) |
| `plugin-registries probe` | [run_plugin_registries_probe](../../../branespace/app/cli/commands/common/plugin_registries.py#L158) |
| `plugin-registries replace` | [run_plugin_registries_replace](../../../branespace/app/cli/commands/common/plugin_registries.py#L197) |

### plugin-settings

Workflows: P05.

| Command path | Registered handler |
| --- | --- |
| `plugin-settings list` | [run_plugin_settings_list](../../../branespace/app/cli/commands/common/administration.py#L679) |
| `plugin-settings read` | [run_plugin_settings_read](../../../branespace/app/cli/commands/common/administration.py#L689) |
| `plugin-settings replace` | [run_plugin_settings_replace](../../../branespace/app/cli/commands/common/administration.py#L702) |
| `plugin-settings schemas` | [run_plugin_settings_schemas](../../../branespace/app/cli/commands/common/administration.py#L721) |

### plugins

Workflows: P05.

| Command path | Registered handler |
| --- | --- |
| `plugins activate` | [run_plugins_activate](../../../branespace/app/cli/commands/common/administration.py#L617) |
| `plugins disable` | [run_plugins_disable](../../../branespace/app/cli/commands/common/administration.py#L650) |
| `plugins enable` | [run_plugins_enable](../../../branespace/app/cli/commands/common/administration.py#L632) |
| `plugins install` | [run_plugins_install](../../../branespace/app/cli/commands/common/administration.py#L590) |
| `plugins list` | [run_plugins_list](../../../branespace/app/cli/commands/common/administration.py#L530) |
| `plugins preflight` | [run_plugins_preflight](../../../branespace/app/cli/commands/common/administration.py#L580) |

### secrets

Workflows: P14.

| Command path | Registered handler |
| --- | --- |
| `secrets delete` | [run_secrets_delete](../../../branespace/app/cli/commands/common/administration.py#L771) |
| `secrets store` | [run_secrets_store](../../../branespace/app/cli/commands/common/administration.py#L729) |
| `secrets update` | [run_secrets_update](../../../branespace/app/cli/commands/common/administration.py#L750) |

### serve

Workflows: P01, P08, P23.

| Command path | Registered handler |
| --- | --- |
| `serve` | [run_serve](../../../branespace/app/cli/main/__init__.py#L811) |

### shell

Workflows: P01, P04, P24.

| Command path | Registered handler |
| --- | --- |
| `shell launch` | [run_web_shell_launch](../../../branespace/app/cli/commands/common/web_shell.py#L120) |
| `shell open` | [run_web_shell_open](../../../branespace/app/cli/commands/common/web_shell.py#L185) |
| `shell pair` | [run_web_shell_pair](../../../branespace/app/cli/commands/common/web_shell.py#L195) |
| `shell shutdown` | [run_web_shell_shutdown](../../../branespace/app/cli/commands/common/web_shell.py#L228) |
| `shell status` | [run_web_shell_status](../../../branespace/app/cli/commands/common/web_shell.py#L213) |

### spatial

Workflows: P18.

| Command path | Registered handler |
| --- | --- |
| `spatial neighborhood` | [run_spatial_neighborhood](../../../branespace/app/cli/commands/common/spatial.py#L63) |

### storage-maintain

Workflows: P04.

| Command path | Registered handler |
| --- | --- |
| `storage-maintain` | [run_storage_maintain](../../../branespace/app/cli/main/node.py#L199) |

### storage-provider

Workflows: P03.

| Command path | Registered handler |
| --- | --- |
| `storage-provider admit` | [run_storage_provider](../../../branespace/app/cli/main/node.py#L214) |
| `storage-provider host` | [run_storage_provider](../../../branespace/app/cli/main/node.py#L214) |
| `storage-provider inspect` | [run_storage_provider](../../../branespace/app/cli/main/node.py#L214) |
| `storage-provider list` | [run_storage_provider](../../../branespace/app/cli/main/node.py#L214) |

## Native callback outside the ASGI tables

The external-browser OIDC flow has one loopback HTTP callback implementation:
[NativeManagedLogin.CallbackHandler.do_GET](../../../branespace/app/runtime/managed/login.py#L64). It is registered for the configured redirect path, with exact Host/path,
state consumption, bounded request handling and closed-attempt checks. It is
covered by M02/I05, not a generic Core HTTP route. It was inspected as source;
this inventory did not start a login or callback listener.

## Background and offloaded-operation candidates

Static discovery records **130 call/entrypoint sites in 44 files**.
These include repeated `to_thread` calls, pools, liveness monitors and awaited
operations, so they are **not** that many independent workers. The table preserves
the candidate set for the remaining owner/custody audit. It does not equate a
thread with durable work or treat a helper thread as an architecture boundary.

| Source owner | Launch/dispatch kind | Target |
| --- | --- | --- |
| [cli/sequential/sequential_agent_run_runtime.py: _SequentialRunLiveSigintControl.__init__](../../../branespace/app/cli/sequential/sequential_agent_run_runtime.py#L301) | `Thread` | `self._request_cancellation` |
| [runtime/agent_worker/process.py: _worker_main](../../../branespace/app/runtime/agent_worker/process.py#L131) | `Thread` | `_monitor_parent` |
| [runtime/agent_worker/process.py: module entrypoint](../../../branespace/app/runtime/agent_worker/process.py#L568) | `__main__` | `guarded module entrypoint` |
| [runtime/agent_worker/session.py: _launch_agent_run_sequential_worker](../../../branespace/app/runtime/agent_worker/session.py#L580) | `Popen` | `callback/runtime pool` |
| [runtime/computer/process.py: _BoundedSupervisorProcessAcquisition.__init__](../../../branespace/app/runtime/computer/process.py#L565) | `Thread` | `self._acquire` |
| [runtime/computer/worker.py: _ParentLivenessMonitor.__init__](../../../branespace/app/runtime/computer/worker.py#L534) | `Thread` | `self._monitor` |
| [runtime/computer/worker.py: module entrypoint](../../../branespace/app/runtime/computer/worker.py#L913) | `__main__` | `guarded module entrypoint` |
| [runtime/managed/client.py: _owned_node_authorization](../../../branespace/app/runtime/managed/client.py#L92) | `create_task` | `asyncio.to_thread` |
| [runtime/managed/client.py: _owned_node_authorization](../../../branespace/app/runtime/managed/client.py#L92) | `to_thread` | `resolve` |
| [runtime/managed/client.py: ManagedMetadataClient._request](../../../branespace/app/runtime/managed/client.py#L780) | `create_task` | `asyncio.to_thread` |
| [runtime/managed/client.py: ManagedMetadataClient._request](../../../branespace/app/runtime/managed/client.py#L780) | `to_thread` | `exchange` |
| [runtime/managed/issuer_transport.py: BoundedHttpsTransport.handle_request](../../../branespace/app/runtime/managed/issuer_transport.py#L80) | `Popen` | `callback/runtime pool` |
| [runtime/managed/issuer_worker.py: module entrypoint](../../../branespace/app/runtime/managed/issuer_worker.py#L107) | `__main__` | `guarded module entrypoint` |
| [runtime/managed/login.py: NativeManagedLogin.__enter__](../../../branespace/app/runtime/managed/login.py#L141) | `Thread` | `self._server.serve_forever` |
| [runtime/oauth/metadata_http.py: OAuthPublicDnsResolver.resolve](../../../branespace/app/runtime/oauth/metadata_http.py#L147) | `Thread` | `resolve` |
| [runtime/storage_setup/operations.py: StorageSetupOwner.dispatch](../../../branespace/app/runtime/storage_setup/operations.py#L141) | `Thread` | `self._run` |
| [runtime/web_shell/core_child.py: _start_core_control_server](../../../branespace/app/runtime/web_shell/core_child.py#L175) | `Thread` | `serve` |
| [runtime/web_shell/processes.py: _BoundedTail.__init__](../../../branespace/app/runtime/web_shell/processes.py#L79) | `Thread` | `self._drain` |
| [runtime/web_shell/processes.py: _popen](../../../branespace/app/runtime/web_shell/processes.py#L127) | `Popen` | `callback/runtime pool` |
| [runtime/web_shell/protocol.py: start_parent_death_watcher](../../../branespace/app/runtime/web_shell/protocol.py#L215) | `Thread` | `watch` |
| [runtime/web_shell/supervisor.py: WebShellSession.__init__](../../../branespace/app/runtime/web_shell/supervisor.py#L174) | `Thread` | `self._serve_control` |
| [runtime/web_shell/supervisor.py: module entrypoint](../../../branespace/app/runtime/web_shell/supervisor.py#L939) | `__main__` | `guarded module entrypoint` |
| [server/application/lifespan.py: AppServerLifespan.__init__](../../../branespace/app/server/application/lifespan.py#L154) | `ThreadPoolExecutor` | `callback/runtime pool` |
| [server/application/lifespan.py: AppServerLifespan.start](../../../branespace/app/server/application/lifespan.py#L214) | `to_thread` | `self._runtime_ready_reconciliation` |
| [server/application/lifespan.py: AppServerLifespan.start](../../../branespace/app/server/application/lifespan.py#L216) | `to_thread` | `self._relevance_maintenance_worker.start` |
| [server/application/lifespan.py: AppServerLifespan.start](../../../branespace/app/server/application/lifespan.py#L222) | `to_thread` | `self._channel_hosts.start` |
| [server/application/lifespan.py: AppServerLifespan.start](../../../branespace/app/server/application/lifespan.py#L224) | `to_thread` | `self._scheduler.start` |
| [server/application/lifespan.py: AppServerLifespan._stop_to_settlement](../../../branespace/app/server/application/lifespan.py#L380) | `to_thread` | `self._oauth_setup_close` |
| [server/application/lifespan.py: AppServerLifespan._stop_to_settlement](../../../branespace/app/server/application/lifespan.py#L387) | `to_thread` | `self._function_tool_runs_close` |
| [server/application/lifespan.py: _run_sync_to_settlement.invoke](../../../branespace/app/server/application/lifespan.py#L566) | `to_thread` | `operation` |
| [server/application/lifespan.py: _run_sync_to_settlement.invoke](../../../branespace/app/server/application/lifespan.py#L568) | `run_in_executor` | `executor` |
| [server/application/lifespan.py: _run_sync_to_settlement](../../../branespace/app/server/application/lifespan.py#L570) | `create_task` | `invoke` |
| [server/application/lifespan.py: _run_async_to_settlement](../../../branespace/app/server/application/lifespan.py#L579) | `create_task` | `operation` |
| [server/application/storage_setup.py: create_storage_setup_app.lifespan](../../../branespace/app/server/application/storage_setup.py#L62) | `to_thread` | `owner.close` |
| [server/application/storage_setup.py: run_storage_setup_server.serve](../../../branespace/app/server/application/storage_setup.py#L135) | `create_task` | `server.serve` |
| [server/features/agents/agent_runs/sequential_composition.py: AppSequentialAgentRunsHttpEndpoint.composition_options](../../../branespace/app/server/features/agents/agent_runs/sequential_composition.py#L174) | `to_thread` | `query_sequential_run_composition_options` |
| [server/features/agents/agent_runs/sequential_composition.py: AppSequentialAgentRunsHttpEndpoint.prepare_challenge](../../../branespace/app/server/features/agents/agent_runs/sequential_composition.py#L205) | `to_thread` | `self._challenge_custody.prepare` |
| [server/features/agents/agent_runs/sequential_composition.py: AppSequentialAgentRunsHttpEndpoint.prepare_response_construction_challenge](../../../branespace/app/server/features/agents/agent_runs/sequential_composition.py#L247) | `to_thread` | `self._challenge_custody.prepare_response_construction` |
| [server/features/agents/agent_runs/sequential_composition.py: AppSequentialAgentRunsHttpEndpoint.inspect](../../../branespace/app/server/features/agents/agent_runs/sequential_composition.py#L741) | `to_thread` | `self._inspect_sync` |
| [server/features/agents/agent_runs/sequential_execution_lanes.py: SequentialHttpServerExecutionLanes.__init__](../../../branespace/app/server/features/agents/agent_runs/sequential_execution_lanes.py#L57) | `ThreadPoolExecutor` | `callback/runtime pool` |
| [server/features/agents/agent_runs/sequential_execution_lanes.py: _lane](../../../branespace/app/server/features/agents/agent_runs/sequential_execution_lanes.py#L223) | `ThreadPoolExecutor` | `callback/runtime pool` |
| [server/features/agents/agent_sessions/pending_inputs.py: AppPendingInputEndpoint.__init__](../../../branespace/app/server/features/agents/agent_sessions/pending_inputs.py#L30) | `ThreadPoolExecutor` | `callback/runtime pool` |
| [server/features/agents/agent_sessions/pending_inputs.py: AppPendingInputEndpoint.start](../../../branespace/app/server/features/agents/agent_sessions/pending_inputs.py#L38) | `Thread` | `self._run` |
| [server/features/agents/agent_sessions/routing.py: AppRoutingSessionEndpoint.submit](../../../branespace/app/server/features/agents/agent_sessions/routing.py#L191) | `Thread` | `self._serve` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker.start](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L162) | `to_thread` | `self._service.reconcile_pending_content_deletions` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker.start](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L163) | `to_thread` | `self._service.reconcile_interrupted_turns` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker.start](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L167) | `to_thread` | `post_recovery_reconciliation` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker.start](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L169) | `to_thread` | `self.pending_input_owner.start` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker.start](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L170) | `create_task` | `self._run_consumers` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker.stop](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L178) | `to_thread` | `self.pending_input_owner.close` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._run](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L215) | `to_thread` | `self._service.claim_next_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L258) | `to_thread` | `self._service.read_submitted_request_blocks` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L273) | `to_thread` | `self._service.settle_requested_cancellation` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L328) | `to_thread` | `self._command.invoke` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L375) | `to_thread` | `self._service.complete_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_sequential_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L445) | `to_thread` | `AgentSessionOperationWorkspace.prepare` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_sequential_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L464) | `to_thread` | `self._service.read_bounded_conversation_history` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_sequential_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L487) | `to_thread` | `runner.invoke` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_sequential_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L522) | `to_thread` | `workspace.collect_output_drafts` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_sequential_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L538) | `to_thread` | `self._service.complete_sequential_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._execute_sequential_claim](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L602) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._terminalize_model_publication_failure](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L630) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._terminalize_sequential_completion_uncertain](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L671) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._terminalize_sequential_artifact_output_failure](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L702) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._terminalize_sequential_publication_failure](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L726) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._terminalize_known_failure](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L753) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._terminalize_uncertain_failure](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L775) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/agent_sessions/worker.py: AgentSessionWorker._terminalize_failure_from_projection](../../../branespace/app/server/features/agents/agent_sessions/worker.py#L800) | `to_thread` | `self._service.fail_turn` |
| [server/features/agents/scheduling/endpoint.py: AppSchedulerEndpoint.__init__](../../../branespace/app/server/features/agents/scheduling/endpoint.py#L27) | `ThreadPoolExecutor` | `callback/runtime pool` |
| [server/features/agents/scheduling/endpoint.py: AppSchedulerEndpoint.start](../../../branespace/app/server/features/agents/scheduling/endpoint.py#L68) | `Thread` | `self._run` |
| [server/features/computer_executions/composition.py: _run_sync_to_settlement](../../../branespace/app/server/features/computer_executions/composition.py#L186) | `create_task` | `asyncio.to_thread` |
| [server/features/computer_executions/composition.py: _run_sync_to_settlement](../../../branespace/app/server/features/computer_executions/composition.py#L187) | `to_thread` | `operation` |
| [server/features/governance/local_access/contexts.py: AppManagedContextEndpoint.list_contexts](../../../branespace/app/server/features/governance/local_access/contexts.py#L55) | `to_thread` | `inspect_managed_contexts` |
| [server/features/governance/local_access/contexts.py: AppManagedContextEndpoint.leave](../../../branespace/app/server/features/governance/local_access/contexts.py#L82) | `to_thread` | `leave_managed_context` |
| [server/features/governance/local_access/conversations.py: AppManagedConversationEndpoint.inspect_operation](../../../branespace/app/server/features/governance/local_access/conversations.py#L143) | `to_thread` | `inspect_managed_operation` |
| [server/features/governance/local_access/conversations.py: AppManagedConversationEndpoint.send](../../../branespace/app/server/features/governance/local_access/conversations.py#L193) | `create_task` | `self._send_owned` |
| [server/features/governance/local_access/conversations.py: AppManagedConversationEndpoint._send_owned](../../../branespace/app/server/features/governance/local_access/conversations.py#L233) | `to_thread` | `read_active_local_node_binding` |
| [server/features/governance/local_access/conversations.py: AppManagedConversationEndpoint._send_owned](../../../branespace/app/server/features/governance/local_access/conversations.py#L244) | `to_thread` | `sender` |
| [server/features/governance/local_access/queue.py: AppManagedQueueEndpoint._client](../../../branespace/app/server/features/governance/local_access/queue.py#L95) | `to_thread` | `read_active_local_node_binding` |
| [server/features/governance/local_access/queue.py: AppManagedQueueEndpoint.query](../../../branespace/app/server/features/governance/local_access/queue.py#L116) | `to_thread` | `inspect_managed_operation` |
| [server/features/governance/local_access/queue.py: AppManagedQueueEndpoint._start](../../../branespace/app/server/features/governance/local_access/queue.py#L237) | `create_task` | `self._run` |
| [server/features/governance/local_access/queue.py: AppManagedQueueEndpoint._step](../../../branespace/app/server/features/governance/local_access/queue.py#L291) | `to_thread` | `read_active_local_node_binding` |
| [server/features/governance/local_access/queue.py: AppManagedQueueEndpoint._step](../../../branespace/app/server/features/governance/local_access/queue.py#L309) | `to_thread` | `prepare_managed_input` |
| [server/features/governance/local_access/queue.py: AppManagedQueueEndpoint._step](../../../branespace/app/server/features/governance/local_access/queue.py#L332) | `to_thread` | `prepared.finish` |
| [server/features/governance/local_access/queue.py: AppManagedQueueEndpoint._step](../../../branespace/app/server/features/governance/local_access/queue.py#L360) | `to_thread` | `prepared.observe_unknown` |
| [server/features/memory/composition.py: _run_sync_to_settlement](../../../branespace/app/server/features/memory/composition.py#L203) | `create_task` | `asyncio.to_thread` |
| [server/features/memory/composition.py: _run_sync_to_settlement](../../../branespace/app/server/features/memory/composition.py#L204) | `to_thread` | `operation` |
| [services/agents/runs/sequential/http/challenge/lane.py: _SequentialHttpChallengeLane.__init__](../../../branespace/app/services/agents/runs/sequential/http/challenge/lane.py#L161) | `Thread` | `self._run` |
| [services/agents/sequential_presets/function_tool_grant_reviews.py: FunctionToolGrantReviews._call](../../../branespace/app/services/agents/sequential_presets/function_tool_grant_reviews.py#L119) | `Thread` | `self._serve` |
| [services/agents/sessions/runtime/function_tool_web.py: FunctionToolWebTurn.submit](../../../branespace/app/services/agents/sessions/runtime/function_tool_web.py#L315) | `Thread` | `self._serve` |
| [services/governance/connections/network/policy.py: CatalogNetworkPolicy._resolve](../../../branespace/app/services/governance/connections/network/policy.py#L86) | `Thread` | `resolve` |
| [services/governance/identity/context_join.py: ManagedContextJoin.start](../../../branespace/app/services/governance/identity/context_join.py#L128) | `to_thread` | `prepare_managed_context` |
| [services/governance/identity/context_join.py: ManagedContextJoin.start](../../../branespace/app/services/governance/identity/context_join.py#L142) | `create_task` | `self._authenticate` |
| [services/governance/identity/context_join.py: ManagedContextJoin.start](../../../branespace/app/services/governance/identity/context_join.py#L145) | `create_task` | `self.cancel` |
| [services/governance/identity/context_join.py: ManagedContextJoin._authenticate](../../../branespace/app/services/governance/identity/context_join.py#L171) | `to_thread` | `login.open_browser` |
| [services/governance/identity/context_join.py: ManagedContextJoin._authenticate](../../../branespace/app/services/governance/identity/context_join.py#L172) | `to_thread` | `login.wait` |
| [services/governance/identity/context_join.py: ManagedContextJoin._authenticate](../../../branespace/app/services/governance/identity/context_join.py#L183) | `to_thread` | `attempt.login.close` |
| [services/governance/identity/context_join.py: ManagedContextJoin.complete](../../../branespace/app/services/governance/identity/context_join.py#L197) | `create_task` | `self._complete` |
| [services/governance/identity/context_join.py: ManagedContextJoin._complete](../../../branespace/app/services/governance/identity/context_join.py#L218) | `to_thread` | `complete_managed_context` |
| [services/governance/identity/context_join.py: ManagedContextJoin.cancel](../../../branespace/app/services/governance/identity/context_join.py#L258) | `create_task` | `self._settle_cancel` |
| [services/governance/identity/context_join.py: ManagedContextJoin.close](../../../branespace/app/services/governance/identity/context_join.py#L271) | `create_task` | `self._close` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions.start](../../../branespace/app/services/governance/identity/human_sessions.py#L188) | `to_thread` | `self._capture` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions.start](../../../branespace/app/services/governance/identity/human_sessions.py#L195) | `create_task` | `self._authenticate` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions.start](../../../branespace/app/services/governance/identity/human_sessions.py#L198) | `create_task` | `self.cancel` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions._authenticate](../../../branespace/app/services/governance/identity/human_sessions.py#L221) | `to_thread` | `login.open_browser` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions._authenticate](../../../branespace/app/services/governance/identity/human_sessions.py#L222) | `to_thread` | `login.wait` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions._authenticate](../../../branespace/app/services/governance/identity/human_sessions.py#L236) | `to_thread` | `attempt.login.close` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions.complete](../../../branespace/app/services/governance/identity/human_sessions.py#L253) | `create_task` | `self._complete` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions._settle_cancel](../../../branespace/app/services/governance/identity/human_sessions.py#L304) | `create_task` | `self._settle_attempt` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions.sign_out](../../../branespace/app/services/governance/identity/human_sessions.py#L328) | `create_task` | `self._sign_out` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions._validate](../../../branespace/app/services/governance/identity/human_sessions.py#L349) | `to_thread` | `self._read` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions._validate](../../../branespace/app/services/governance/identity/human_sessions.py#L357) | `to_thread` | `self._read` |
| [services/governance/identity/human_sessions.py: ManagedHumanSessions.close](../../../branespace/app/services/governance/identity/human_sessions.py#L526) | `create_task` | `self._close` |
| [services/governance/managed_access/node_enrollment.py: _exchange](../../../branespace/app/services/governance/managed_access/node_enrollment.py#L165) | `create_task` | `asyncio.to_thread` |
| [services/governance/managed_access/node_enrollment.py: _exchange](../../../branespace/app/services/governance/managed_access/node_enrollment.py#L165) | `to_thread` | `exchange` |
| [services/governance/remote_channels/supervisor.py: ChannelHostSupervisor.start_route](../../../branespace/app/services/governance/remote_channels/supervisor.py#L113) | `Thread` | `self._run` |
| [services/governance/remote_channels/worker.py: ChannelConversationHost._start_listener](../../../branespace/app/services/governance/remote_channels/worker.py#L115) | `Thread` | `listen` |
| [services/governance/remote_channels/worker.py: ChannelConversationHost.handle](../../../branespace/app/services/governance/remote_channels/worker.py#L142) | `Thread` | `self._run_message` |
| [services/memory/revectorizations/execution/wake_worker.py: MemoryRevectorizationWakeWorker.start](../../../branespace/app/services/memory/revectorizations/execution/wake_worker.py#L138) | `create_task` | `asyncio.to_thread` |
| [services/memory/revectorizations/execution/wake_worker.py: MemoryRevectorizationWakeWorker.start](../../../branespace/app/services/memory/revectorizations/execution/wake_worker.py#L139) | `to_thread` | `self._driver.discover_startup_job_ids` |
| [services/memory/revectorizations/execution/wake_worker.py: MemoryRevectorizationWakeWorker.start](../../../branespace/app/services/memory/revectorizations/execution/wake_worker.py#L173) | `create_task` | `self._consume_wakeups` |
| [services/memory/revectorizations/execution/wake_worker.py: MemoryRevectorizationWakeWorker.stop](../../../branespace/app/services/memory/revectorizations/execution/wake_worker.py#L233) | `create_task` | `self._stop_consumer` |
| [services/memory/revectorizations/execution/wake_worker.py: _run_driver_wake](../../../branespace/app/services/memory/revectorizations/execution/wake_worker.py#L315) | `create_task` | `asyncio.to_thread` |
| [services/memory/revectorizations/execution/wake_worker.py: _run_driver_wake](../../../branespace/app/services/memory/revectorizations/execution/wake_worker.py#L316) | `to_thread` | `driver.wake_job` |
| [services/relevance/maintenance/worker.py: RelevanceHostProjectionMaintenanceWorker.start](../../../branespace/app/services/relevance/maintenance/worker.py#L88) | `Thread` | `self._run` |
| [services/relevance/query/coordinator.py: _invoke_pending_lanes](../../../branespace/app/services/relevance/query/coordinator.py#L623) | `ThreadPoolExecutor` | `callback/runtime pool` |
| [services/relevance/query/invocations.py: RelevanceProviderInvocationLane.invoke](../../../branespace/app/services/relevance/query/invocations.py#L200) | `Thread` | `run` |
| [services/relevance/query/settlement_recovery.py: QuerySettlementRecovery.start](../../../branespace/app/services/relevance/query/settlement_recovery.py#L252) | `Thread` | `self._run` |
| [services/relevance/runtime/authority_local_readiness.py: RelevanceAuthorityLocalReadinessLane.invoke](../../../branespace/app/services/relevance/runtime/authority_local_readiness.py#L359) | `Thread` | `run` |
| [services/relevance/spatial_neighborhoods/provider_invocation.py: SpatialProviderInvocationLane.invoke](../../../branespace/app/services/relevance/spatial_neighborhoods/provider_invocation.py#L88) | `Thread` | `run` |

Additional named recovery seams inspected: `AppServerLifespan.start/stop`,
`AgentSessionWorker.start`, `AppPendingInputEndpoint.start`,
`AppSchedulerEndpoint.start/tick/stop`, native setup shutdown and managed namespace
reconciliation. These connect registration to retained ownership; their complete
per-operation evidence mapping remains in G01's remaining obligations.

## Reproduction and review limits

On 2026-10-12, fresh inert registration records **578 entrypoints**: 222 CLI,
316 local HTTP, 31 managed HTTP and 9 setup routes. Every registered entry is in
the tables above with its current source location. The two additions since the
previous 576-entry inventory are local and managed attachment-recipient previews.
Their trace is:

- Local `managed_queue/routes.py` requires current Shell authority and Origin,
  parses the closed recipient request, then calls the supplied
  `managed_queue_endpoint`. Its local owner requires the signed-in managed context
  and uses the existing bounded HTTPS client; it does not access the service DB.
- Managed `managed_access/queue_routes.py` calls `ManagedInputApplication.recipient`.
  Its existing `_execute` path admits the exact contract, verifies issuer proof,
  store/history, active membership and private conversation before reading the
  current preset and recipient through the supplied storage session. The response
  contains the public recipient scope/digest, not artifact bytes or credentials,
  and grants no execution authority.
- The native cases `test_recipient_preview_is_private_and_confirmation_is_exact`
  and `test_changed_runtime_recipient_refuses_promotion_before_material_release`
  in `tests/integration/agents/pending_inputs/test_managed_queue_execution.py`
  cover the private preview and later exact-recipient enforcement. Their existing
  SQLite/PostgreSQL and real-ID/browser evidence is linked from M08. They were
  inspected, not rerun for this documentation update.

The discovery, current registration JSON, exact table comparison, source-link
validation and scoped diff are retained under the directory named by
`/private/tmp/current-branespace-entrypoint-closeout-stage`. No ASGI lifespan,
handler, database, vault or server was started. This refresh closes the stale
registration inventory, not the wider per-operation/background audit in G01.

The managed file-transfer client adds three protected local routes, taking the
then-current count to 576 entries (315 local HTTP). Fresh inert registration, decorator
comparison and source-link checks are retained under the directory named by
`/private/tmp/current-branespace-managed-material-client-stage`. These routes
reuse the existing awaited native transport owner; no background worker was added.

The 2026-10-11 private artifact addition refreshes registration and source links
to 573 entrypoints, including 30 managed method/path pairs. Its inert discovery
and verification are retained under the directory named by
`/private/tmp/current-branespace-managed-artifacts-stage`. The prior background
scan is unchanged; no new independent background owner was added.

Original registration artifacts and the read-only discovery/render scripts are retained at
`/private/tmp/branespace-consumer-audit-txwjk_ko`. They import the CLI parser and ASGI
factories, enumerate handler-bearing parsers and `APIRoute` method/path pairs,
record source locations, and scan application ASTs for concurrency/entrypoint
candidates. Only inert dependencies are supplied; no lifespan or handler runs.
The full baseline covers 6,255 non-ignored tracked/untracked files by SHA-256.

The adversarial review checked partial handlers, separate managed/setup factories,
optional routes, imported service helpers, the native callback, process launches,
framework-generated routes, explicitly rejecting routes and the distinction
between discovery and behavior. An independent AST scan of route decorators,
including `api_route`, matches all 320 registered HTTP handlers. It does not
establish that their service implementations are enabled or correct.
No endpoint is counted as working because it is registered; no local evidence
confers managed exposure. Validate exact identities, source links, workflow IDs,
counts and scope after editing this inventory. Product suites and release
qualification are not evidence for this documentation-only audit.
