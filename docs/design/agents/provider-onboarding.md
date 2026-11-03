# Provider onboarding R&D

This is an implementation and evidence note, not architecture authority. The
choices are the 2026-10-25 amendments to Accepted ADR-081, ADR-133 and ADR-146,
and the image clarifications coordinated with ADR-131/148.
This work remains in R&D mode; it is not release qualification.

## vLLM integration, 2026-10-26

The local vLLM adapter uses the existing model, contextual image, structured
result, embedding and account-catalog contracts. The coordinated ADR-081/133/146
amendment admits it to onboarding and the derived desktop starter inventory.
It connects to existing loopback servers; it does not install vLLM or models.
Inference and pooling have separate endpoints and optional scoped credentials.
Embedding identity requires explicit deployment revision and dimensions.

Effective serving capacity comes from `/v1/models` and `/tokenize`, with absent
facts left unknown for existing compaction policy. Native counting failures do
not silently become estimates. Image/schema accounting is explicitly estimated;
the exact admitted bytes remain unchanged for dispatch. Observed base-model
aliases may explain a response name but never replace the selected request model.
Function-tool compatibility and vLLM-Omni image generation are not advertised.

Focused evidence: 50 plugin tests, one fresh authenticated HTTP onboarding and
restart test, three Core status/starter tests, four architecture metadata tests,
32 UI interaction tests, TypeScript and Ruff checks passed. The fixtures exercise
real local HTTP/subprocess I/O with synthetic responses, not a GPU/Metal model.
The broader inference UI suite still has the two previously recorded URL-message
assertion failures. No release qualification or artifact rebuild was performed.

## Implemented image support

The owner requested image understanding and image generation across providers
that offer them. The existing `model.infer.contextual.v1` and `image.generate.v2`
contracts already own input custody and generated-image publication. No new
kernel media contract or provider-specific Core branch is needed. OpenAI,
Anthropic and Ollama already translated image inputs; Gemini, Azure, Bedrock,
Vertex and Cloudflare now translate them with the exact contextual trace.
Anthropic has no native raster-generation API, and the accepted local Ollama
inference API exposes no image-generation capability.

Generation is a distinct provider per plugin, with exact model/connection
authority, v2 options, one reviewed compatibility probe and normal Profile
selection. The existing account-catalog classification `adapter_supported`
can expose explicitly configured model/deployment targets without claiming
account confirmation. Native protocol variants stay plugin-owned. Registration
and discovery never generate images. Explicitly configured targets take priority
over incidental account entries when the existing bounded catalogue is full.

Native counters must receive complete image-bearing requests. Endpoints without
image counters use exposed per-image estimates with exact-model overrides;
encoded image length is not a text token count. Estimates are not model capacity
facts or tokenizer guarantees. No image is dropped or silently sent to another
provider. Existing local image codecs may convert generated output to the
requested PNG/JPEG/WebP format, within the v2 custody and size bounds.

Supported generation paths are Azure GPT-image deployments, Gemini image
generation (direct and Vertex), Bedrock Stability Core/Ultra/SD3 protocols,
and Cloudflare native prompt-to-image endpoints
returning binary images or base64 JSON. This does not claim every model or native
protocol supported by each cloud. DALL-E/SDXL-specific protocols, image editing,
audio, video and asynchronous generation jobs are outside this image slice.

Gemini and Vertex count complete image-bearing requests natively. Bedrock uses
CountTokens by default; connections for unsupported models/regions can explicitly
enable `use_image_token_estimates`. Azure, Cloudflare and Ollama use an exposed
`image_token_estimate` default of 4,096 and exact-model JSON overrides in
`image_token_estimates`. That default is not conservative for every model and is
not a guarantee of fit. Native count failures never silently downgrade to estimates.
Original image bytes remain in the immutable dispatch request.

Generated content must contain exactly one complete raster image. The existing
server Pillow dependency loads on demand and validates decoding, pixel/frame bounds and requested output
format. Provider URLs, partial images and additional candidates are rejected;
there is no automatic retry. Local conversion supports requested PNG/JPEG/WebP.

## Implemented behavior

Onboarding offers OpenAI, Anthropic, Google Gemini, Ollama, AWS Bedrock, Azure
OpenAI / Microsoft Foundry, Google Cloud Vertex AI and Cloudflare Workers AI.
The first provider screen explains how to find additional providers in the
Plugin Registry. Connection fields and secret requirements are projected from
inert plugin declarations in onboarding schema version 7. Credentials stay
separate from settings and reactive drafts are cleared before submission settles.
Cloud providers accept an explicitly entered exact model or deployment ID when a
bounded catalogue cannot enumerate it. Known incompatible choices remain invalid.

The four new adapters implement text/image inference, separate image generation,
and schema-validated text inference,
with exact scoped credentials, closed provider destinations and no automatic
retry. They do not advertise native tools or streaming. Unknown context capacity
stays unknown and uses the explicit per-model/fallback compaction configuration.
Core's actual model measurement consumer verifies the selected connection binding.
Image accounting follows the provider-specific measurement paths above; estimates
never claim a tokenizer or invented capacity.

Gemini adds a separate embedding provider for a cloud-only onboarding route and
removes the unsupported GenerateContent `store` field. Oversized embedding input
fails explicitly with truncation disabled; embedding chunking is not implemented.
Gemini native tools remain undeclared because their continuation signatures do not
fit the existing closed tool exchange.

Ollama setup is a separate explicit local-operator capability. Review names the
Core computer, official release URL/digest/size, per-user destination and selected
inference and embedding models. Approval binds the current activated release and
Core history. Generic Jobs and events commit operation identity before effects.
Only the newest unexpired review in canonical event order can start work.
Checking setup preserves an existing Ollama connection; choosing “Use these
models” explicitly selects the prepared local endpoint.

Refresh only reads status. Repeated approval cannot dispatch twice. Lost replies,
Core shutdown and cancellation after provider entry retain uncertainty; cancellation
never claims rollback. Repeated reviews preserve interrupted-operation acknowledgement.
Progress returns through authenticated HTTP and UIKit controls. Completion requires
the daemon and both model capabilities. The Windows installer launches its own app;
setup waits instead of racing it with another daemon. Native setup strips ambient
cloud credentials and preserves the configured local model directory. The ordinary
inference transport, plugin activation and checkbox changes cannot install anything.

## Source coordinates and activation

Core uses `codex/provider-onboarding`; the provider changes are merged into
the plugin repository's `main` branch:

- Core: `/Users/ivansivak/dev/projects/branespace`, based on
  `a7f9e3c59948c92ddced2638f239ef2fb2f91a8c`.
- Plugins: `/Users/ivansivak/dev/projects/branespace_plugins`, merge commit
  `51688d312830ae12f5f36acbbf0b07ca864a2565`, pushed on 26 October 2026. The
  provider commit is `f3801154aba30ff771bbf7295c52f62b8728bc9c`.

The isolated provider worktree remains available at
`/Users/ivansivak/dev/branespace-provider-onboarding-2026-10-25`. The provider
merge changes only the eight provider directories; Cutroom and Shumbark are
unchanged by that merge. Core source changes remain uncommitted.
Ollama is version 0.1.26, Gemini 0.1.3, OpenAI 0.1.44 (connection-label metadata),
and the four new adapters are 0.1.1. Ordinary installation/activation is required
to replace existing activated releases; editing source or restarting is insufficient.
No live instance was migrated or wiped and no runtime was installed on the host.

## Focused verification

Image follow-up, using Python 3.14 with `-B` and only synthetic provider I/O:

- `python -B -m unittest discover -s tests` in each provider: Azure 57,
  Bedrock 59, Cloudflare 58, Vertex 59, Gemini 78 passed. These include actual
  HTTP subprocess/loopback image input/output, requested-format conversion,
  no redirect/retry, invalid/partial/multiple results, and exact registration.
  Subsequent catalogue-priority and retired-protocol regressions were rerun with
  affected discovery/image checks: Gemini 19, Bedrock 27, Cloudflare 24, Vertex 22
  passed. Current Google retirement notices exclude Imagen; retired Amazon image
  protocols are also unavailable. Neither is advertised as usable or probed.
- After the final optional-codec correction, `python -B -m unittest test_images
  test_image_transport` passed Azure 17, Bedrock 21, Cloudflare 19, Gemini 17 and
  Vertex 16 tests. All five also registered in isolated Python processes with
  Pillow imports deliberately unavailable. Generation without a decoder fails
  before account access or a billable request. The final activated-plugin
  rehearsal passed again with the current Gemini and Stability paths; its log is
  `/private/tmp/provider-image-rehearsal-final.log`.
- Ollama: `python -B -m unittest tests.provider.test_token_usage
  tests.provider.test_registration tests.provider.test_inference_translation
  tests.provider.test_inference_runtime` — 37 run, 36 passed, one platform skip.
  This covers explicit model estimates, encoding-size invariance and intact
  image material for ordinary and tool-message measurement layouts.
- Core: `python -B -m unittest
  tests.integration.agents.function_tools.native_storage.test_image.SQLiteImageTests`
  — 8 passed, including durable image publication, private HTTP download,
  model-after-image, rollback and uncertain effects. The follow-up-model test
  fixture was reconciled with the existing history-handle and compaction contract;
  production Core behavior was unchanged.
- `tests.integration.onboarding.test_native_tool_checks.NativeToolCompatibilityHttpTests`
  — all 17 passed; the combined first run exposed the stale image fixture above.
- `python -B -m unittest tests.architecture.repository.test_accepted_runtime_contract_adrs
  tests.architecture.repository.test_project_metadata` — 44 passed.
- Web: `npm exec vitest run
  src/host/system/profiles/configuration/NativeToolFields.interaction.test.tsx`
  — 17 passed using Node 24.16.0.
- `/private/tmp/provider-image-rehearsal.py` creates a disposable SQLite home,
  installs and activates all five image providers, creates real scoped
  connections, discovers unverified configured targets through HTTP, performs
  exactly one synthetic compatibility check per target, prepares the bound native
  Profile role, and verifies supported status after reopening. Registration and
  discovery produce no generation calls; repeating the same operation cannot
  dispatch another call. This is actual plugin composition with outbound I/O
  substituted, not live account conformance.

Review found and corrected unsupported Cloudflare Flux size fields, Bedrock's
non-universal CountTokens assumption, malformed raster error handling, explicit
image targets disappearing at the account-catalogue bound, and stale documentation
for retired generation protocols. Current sources are
[Gemini Imagen retirement](https://ai.google.dev/gemini-api/docs/imagen),
[Vertex image endpoint retirement](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/image/generate-images),
[Nova Canvas lifecycle](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-canvas.html),
and [active Stability Core](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-stability-ai-stable-image-core-1-0.html).
The catalogue failure
is retained in `/private/tmp/image-catalog-priority-before.log`. Provider-suite logs
are `/private/tmp/provider-images-<provider>-final.log`. Structural checking reports
no violation in the six affected provider roots and exactly 60 catalogue entries;
80 unrelated legacy findings remain outside this change. Generated lint caches
were removed, with no policy exclusions added. Ruff checks all 120 affected
provider Python files; both worktrees pass `git diff --check`.

The earlier onboarding/setup verification follows; it remains distinct from
these image checks and from release qualification.

Commands used Core's `.venv/bin/python` (3.14), its Ruff, and Node 24.16.0.
Plugin tests used `PYTHONPATH=/Users/ivansivak/dev/projects/branespace:.:tests:tests/provider`
from the indicated plugin directory. Loopback transport tests received local
network permission; no paid provider request was made.

- Core: `.venv/bin/python -m unittest tests.integration.onboarding.test_http_onboarding
  tests.integration.onboarding.test_onboarding_status
  tests.architecture.repository.test_project_metadata
  tests.architecture.repository.test_accepted_runtime_contract_adrs
  tests.architecture.repository.test_import_and_core_boundaries
  tests.architecture.http.test_route_guard_patterns
  tests.architecture.http.test_surface_hygiene
  tests.architecture.application.test_app_service_package_layout` — 122 passed.
- Web, from `shell/web`: `npm exec vitest run
  src/host/onboarding/OnboardingProviders.interaction.test.tsx
  src/host/onboarding/OnboardingWizard.secrets.interaction.test.tsx
  src/bridge/onboarding/onboardingClient.test.ts` — 48 passed.
  `npm run typecheck` passed. Existing jsdom `scrollTo` notices remain non-failing.
- New cloud providers: `python -m unittest discover -s tests` — Azure, Bedrock,
  Cloudflare 39 each; Vertex 42. After the account-binding correction and added
  structured-result cases, `python -B -m unittest test_azure`, `test_bedrock`,
  `test_cloudflare` passed 10 each, and `test_vertex test_auth` passed 13.
  The earlier complete suites include 31 unchanged transport checks per adapter.
- Gemini: `python -m unittest discover -s tests` — 63 passed, including embeddings,
  structured results and real subprocess/loopback transport behavior.
- Ollama: `python -m unittest discover -s tests -t .` — 178 passed after packaging.
  After the final recovery and native-process changes, `python -m unittest
  tests.setup.test_host_flow tests.setup.test_workflow tests.setup.test_process
  tests.setup.test_installed_workflow` — 27 passed. This includes actual activated
  Ollama code through HTTP, policy, Jobs, review, simulated installation/pulls,
  completion and reopening. Actual POSIX child cancellation/parent death is covered.
- OpenAI metadata: `python -m unittest test_manifest_and_registration` — 2 passed.
- A disposable SQLite rehearsal installed, enabled, activated and mounted all eight
  exact provider source releases. All eight loaded successfully after final changes.
- Ruff check/format checks passed for changed Core Python and all six affected
  provider implementations/tests; `git diff --check` passed in both worktrees.

Useful local logs are `/private/tmp/provider-onboarding-core-final.log`,
`/private/tmp/provider-onboarding-web-final.log`, `/private/tmp/ollama-setup-final.log`
and `/private/tmp/provider-mount-rehearsal.log`. Before-fix evidence is retained in
`/private/tmp/ollama-review-order-before.log` and `/private/tmp/provider-context-before.log`.
These are disposable development logs, not canonical release evidence.

The broader architecture inventory checks exposed pre-existing stale entries:
managed artifact/queue routes, registry acquisition, storage setup routes, a
protocol-origin constant, native package-resource addressing and compaction modules.
Only their precise test inventories were reconciled; their production behavior and
authorization were unchanged. The onboarding ADR assertions were moved to the
runtime-contract test module to preserve the 1,000-line source limit.

## Structure and remaining verification

An additional adversarial review covered native protocols and image accounting,
connection and compatibility authority, guided setup lifecycle, and onboarding
consumers. It reproduced an Ollama presentation race: a late status inspection
could erase a newer review or cancellation response. Request generations now
reject stale responses and errors, and disposal during provider preparation
prevents a later setup-review dispatch. Four regressions failed before the fix;
the final setup/secret interaction file passed all 16 tests, and TypeScript passed.

The review also reproduced native-tool choices being truncated after combining
providers: a full first provider hid later providers' configured image targets.
Discovery now returns bounded pages with explicit Shell “Load more” controls.
Continuation binds the complete candidate snapshot, connection/release scopes,
and runtime/history identity. Catalogue or compatibility changes require a fresh
fetch; loading pages grants no authority and performs no image generation.
Saved selections remain guarded until their current choice is loaded.

`/private/tmp/provider-image-pagination-rehearsal.py` exercised five actually
installed, activated and mounted providers with 260 configured image choices.
All choices were reachable through HTTP pages of 256 and four, a compatibility
change rejected the old continuation, and exactly one synthetic image check per
selected provider succeeded. Repeating each operation did not dispatch again;
bound Profile preparation and supported status survived reopening. The log is
`/private/tmp/provider-image-pagination-rehearsal.log`.

Pagination verification passed 23 backend tests: the complete
`tests.integration.onboarding.test_native_tool_checks.NativeToolCompatibilityHttpTests`
suite, the selected-storage discovery DTO regression in
`tests.integration.governance.authority.test_selected_local_shell`, and a final
connectionless-provider regression. Bridge/UI checks passed 65 tests and the
affected Profile/client flows passed 90. The follow-up review caught and fixed
one paging edge case where a pending alternative could be replaced by the saved
unchecked choice; its regression verifies that only the intended model is checked.
TypeScript, scoped Ruff check/format and `git diff --check` passed.

The final architecture runs passed 44 runtime-contract/metadata checks and 67
route-guard, HTTP-hygiene, import-boundary and application-layout checks, using
`python -B -m unittest` with the corresponding modules named in the earlier
verification section. Structural checks passed all changed onboarding, native-tool,
bridge, contract, Profile configuration and integration-test scopes without new
exceptions. These fixes change presentation/discovery, not invocation authority.

The independent provider review passed 74 image tests across the five new image
adapters and 17 Ollama token-accounting/translation tests. The guided setup review
passed 27 lifecycle, host-flow, installed-workflow and process tests. The authority
review passed the existing 17 native compatibility integration tests. No live
provider invocation or native installation was performed. These are focused R&D
checks, not release qualification.

The skill checker passed the affected Core onboarding, runtime-setup, frontend and
test directories. Six provider implementation roots have no structural violations
under the recorded plugin metadata conventions. The catalogue root fits the
owner-approved 60-entry exception. The full catalogue still contains unrelated
legacy violations; the metadata-only touched OpenAI and Anthropic roots retain
their pre-existing mixed layouts, as does OpenAI's test root. No new waiver was added.
Reports are `/private/tmp/provider-onboarding-core-structure.json` and
`/private/tmp/provider-onboarding-plugin-structure.json`.

Live account entitlement, real model output quality and native macOS/Windows/Linux
installation remain unverified. The installer review, signature/digest checks and
portable platform logic are implemented, but simulated effects do not qualify an
OS distribution. Browser file rendering was tested through interaction tests, not
a native installer/browser acceptance session. Release bundles, compatibility locks,
dependent repins, registry publication and release qualification were not run.
