# Trusted Local OpenAI Smoke Path Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove the first production-shaped trusted local OpenAI inference path through the real source-only local caller, OpenAI provider runtime, connection/default/secret substrate, scoped authority, and metadata-only invocation facts.

**Architecture:** Keep product behavior unchanged except for one deterministic proof and one ADR. The automated path uses the real `ai.branespace.core.local_model_caller` manifest and `ai.branespace.provider.openai` runtime, while fake HTTP and an in-memory vault keep tests deterministic. OpenAI protocol mapping remains inside the provider plugin; the local caller remains source-only and has no Python runtime.

**Tech Stack:** Python 3.14, unittest, existing app-service plugin lifecycle/runtime loading, existing connection onboarding service, existing trusted local model authority/invocation commands, existing OpenAI provider direct HTTP runtime, ruff.

---

## Source Documents

Read before implementing:

- `docs/superpowers/specs/2026-07-04-trusted-local-openai-smoke-path-design.md`
- `docs/adr/ADR-081-official-model-provider-runtime-boundary.md`
- `docs/adr/ADR-082-trusted-local-model-invocation-boundary.md`
- `docs/adr/ADR-083-trusted-local-model-authority-command-boundary.md`
- `docs/adr/ADR-084-local-model-caller-plugin-boundary.md`
- `plugins/core.local_model_caller/plugin.json`
- `plugins/provider.openai/plugin.json`
- `plugins/provider.openai/openai_provider.py`

Official OpenAI reference to re-check before changing request/response mapping:

- `https://platform.openai.com/docs/api-reference/responses/create`

## Scope

Implement:

- ADR-085 documenting the trusted local OpenAI smoke path boundary.
- One deterministic automated smoke test using:
  - real source-only local caller manifest;
  - real OpenAI provider runtime;
  - connection onboarding with generated `os:` secret ref;
  - global default connection selection;
  - trusted local model authority grant command;
  - trusted local model invocation command/app service;
  - fake OpenAI HTTP response;
  - in-memory read/write test vault.
- One focused architecture guard that prevents the new smoke test from using the fixture caller runtime.

Do not implement:

- chat, conversation, message, assistant, memory, agent, or artifact behavior;
- model defaults, provider defaults, provider routing, or provider ranking;
- HTTP or Web Shell model invocation;
- real network tests;
- real API keys in tests;
- Anthropic, Gemini, Ollama, Brave, or Slack runtime behavior;
- streaming, tool calling, multimodal input, embeddings, search, or cost accounting;
- OpenAI SDK or third-party HTTP dependencies;
- a Python runtime entrypoint for `ai.branespace.core.local_model_caller`.

## File Structure

Create:

- `docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md`
  - Accepted decision record for the smoke path boundary and optional manual live recipe.

Modify:

- `tests/test_openai_provider_runtime.py`
  - Add one deterministic full-path smoke test.
  - Add a small in-memory read/write vault helper for onboarding plus runtime secret resolution.
  - Add a helper that activates the real local model caller from the repo source catalog.
- `tests/test_architecture.py`
  - Add one targeted guard that the new smoke test uses `LOCAL_MODEL_CALLER_PLUGIN_ID`, `onboard_connection`, `grant_model_inference_authority`, and `invoke_local_model_inference`, and does not use the fixture caller runtime.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/surfaces/http/**`
- `shell/web/**`
- `plugins/core.local_model_caller/**`
- `plugins/provider.openai/**`
- migrations
- `pyproject.toml`

## Constants

Use these exact ids:

```python
LOCAL_MODEL_CALLER_PLUGIN_ID = "ai.branespace.core.local_model_caller"
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
```

Use this deterministic model id in tests:

```python
SMOKE_TEST_MODEL_ID = "gpt-5.5"
```

This model id is a test string. It must not imply a model catalog, model default, or availability guarantee.

## Task 1: ADR-085 Boundary

**Files:**

- Create: `docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md`

- [ ] **Step 1: Verify ADR-085 is absent**

Run:

```bash
test ! -f docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md
```

Expected: exit code `0`.

- [ ] **Step 2: Add ADR-085**

Create `docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md`:

```markdown
# ADR-085: Trusted Local OpenAI Smoke Path Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as the provider-agnostic model inference
capability. ADR-073 accepted the text-only request and response contracts.
ADR-079 accepted exact provider/model scoped authority. ADR-080 accepted
metadata-only durable model invocation facts. ADR-081 accepted the first
official OpenAI provider runtime boundary. ADR-082 added the trusted local
model inference command. ADR-083 added trusted local authority grant and
revoke commands. ADR-084 added the source-only first-party local model caller
plugin:

```text
ai.branespace.core.local_model_caller
```

The intended first real local provider path now has the correct ingredients:

```text
activated source-only caller
-> activated OpenAI provider runtime
-> onboarded OpenAI connection and default
-> exact model authority grant
-> trusted local model inference invocation
-> OpenAI provider handler
-> durable metadata-only invocation facts
-> model.infer.response.v1
```

The next step is not another provider and not chat. The next step is a narrow
smoke-path proof that these already accepted boundaries fit together without
fixture caller shortcuts.

## Problem Statement

branespace needs a deterministic proof that the first production-shaped local
OpenAI inference path works through the real plugin, connection, secret,
authority, and event substrate.

The proof must use:

- the real `ai.branespace.core.local_model_caller` source-only manifest;
- the real `ai.branespace.provider.openai` runtime;
- connection onboarding and default selection;
- required `api_key` secret resolution through the provider invocation
  context;
- exact `model.infer.authority_scope.v1` authority over caller, provider, and
  model;
- the trusted local model inference command/app-service path;
- metadata-only durable model invocation facts.

The proof must not use a no-op fixture caller runtime for the primary smoke
path.

The automated test suite must not depend on real network access, real API
keys, or provider spend. A live OpenAI smoke run is useful, but it belongs in
manual documentation and must remain optional.

## Decision

Add a trusted local OpenAI smoke path boundary.

The required automated proof is:

```text
install/enable/activate ai.branespace.core.local_model_caller
install/enable/activate ai.branespace.provider.openai
onboard OpenAI connection with generated api_key secret ref
set that connection as the global default for the OpenAI connection type
grant exact model.infer authority for caller/provider/model
invoke trusted local model inference with explicit caller/provider/model
execute OpenAI provider handler through fake HTTP and fake vault
record started/completed model invocation events
return validated model.infer.response.v1 text output
```

The automated proof uses deterministic fakes for HTTP and vault access. It
must not make live OpenAI calls.

The optional manual live smoke recipe may use the same command path with a
real OpenAI API key, but it must be documented as manual, network-dependent,
and cost-bearing.

## Manual Live Smoke Recipe

The local operator sequence is:

```bash
branespace init

branespace plugins install ai.branespace.core.local_model_caller
branespace plugins enable ai.branespace.core.local_model_caller
branespace plugins activate ai.branespace.core.local_model_caller

branespace plugins install ai.branespace.provider.openai
branespace plugins enable ai.branespace.provider.openai
branespace plugins activate ai.branespace.provider.openai

printf '{"api_key":"sk-..."}' | branespace connections onboard \
  --connection-type-id ai.branespace.provider.openai.connection.account \
  --display-name "OpenAI default" \
  --settings-json '{}' \
  --secret-values-json-stdin \
  --set-default

branespace model-inference authority grant \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <openai-model-id>

branespace model-inference invoke \
  --caller-plugin-id ai.branespace.core.local_model_caller \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <openai-model-id> \
  --input-text "Reply with one short sentence."
```

`<openai-model-id>` must be supplied by the operator. This ADR does not define
a model catalog or default model.

The recipe requires an OpenAI API key, network access, and may incur provider
cost. Operators must not paste secrets into prompts, logs, or issue reports.

## Constraints

The smoke path preserves these constraints:

- caller plugin id remains explicit;
- provider id remains explicit;
- model id remains explicit;
- authority grant remains explicit;
- the only default used is the accepted global default connection per
  connection type;
- prompt text, model output text, raw provider JSON, and secret values are not
  persisted in durable model invocation facts;
- OpenAI protocol mapping remains inside `plugins/provider.openai`;
- `ai.branespace.core.local_model_caller` remains source-only and has no
  Python runtime entrypoint.

## Consequences

The project gains a real architecture stress test for the first model provider
path without broadening the product surface.

This boundary makes it easier to decide whether the next provider should be
Ollama, Anthropic, or Gemini, because the first path has to prove the generic
substrate before provider count increases.

This ADR does not add chat, assistant identity, model routing, HTTP model
invocation, Web Shell behavior, or artifact behavior.

## Acceptance Criteria

- A deterministic automated test proves the full local caller to OpenAI
  provider smoke path without a fixture caller runtime.
- The test uses fake HTTP and fake vault access.
- The test uses connection onboarding and default selection.
- The test uses the trusted local model authority command.
- The test uses the trusted local model invocation command/app-service path.
- Durable model invocation facts remain metadata-only.
- The local caller remains manifest-only.
- The manual live smoke recipe is documented as optional and cost-bearing.
```

- [ ] **Step 3: Run the ADR wording scan**

Run:

```bash
rg -n "T""BD|TO""DO|FIX""ME|Draft for review|proposed ADR-085|If ADR-085 is accepted|after approval|Next Step After Approval" docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md
```

Expected: exit code `1` and no output.

- [ ] **Step 4: Commit ADR-085**

Run:

```bash
git add docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md
git commit -m "Accept trusted local OpenAI smoke path boundary"
```

Expected: commit succeeds.

## Task 2: Deterministic OpenAI Smoke Test

**Files:**

- Modify: `tests/test_openai_provider_runtime.py`

- [ ] **Step 1: Add the smoke test with intentionally missing helpers**

Modify the imports at the top of `tests/test_openai_provider_runtime.py`:

```python
from branespace.app.services.connections import (
    create_connection,
    onboard_connection,
    set_global_default_connection,
)
from branespace.app.services.model_inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
    invoke_model_inference_with_trace,
)
from tests.test_local_model_caller_plugin import LOCAL_MODEL_CALLER_PLUGIN_ID
```

Add this test method inside `OpenAIProviderRuntimeTests`, immediately after
`test_openai_runtime_invokes_responses_api_and_returns_model_response`:

```python
    def test_local_model_caller_openai_smoke_path_uses_connections_authority_and_events(
        self,
    ) -> None:
        fake_http = RecordingOpenAIHTTP(
            {
                "id": "resp_smoke",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "OpenAI smoke response.",
                                "annotations": [],
                            }
                        ],
                    }
                ],
            }
        )
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = initialized_home(root)
                vault = RecordingReadWriteVault()
                activate_openai_plugin(app_home)
                activate_local_model_caller(app_home)

                onboarded = onboard_connection(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI smoke",
                    settings={},
                    secret_values={"api_key": "sk-test-openai-key"},
                    explicit_secret_refs={},
                    set_default=True,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                    vault=vault,
                )
                authority = grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OPENAI_PROVIDER_ID,
                    model_id="gpt-5.5",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OPENAI_PROVIDER_ID,
                    model_id="gpt-5.5",
                    input_text="Hello OpenAI smoke path",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        generated_ref = f"os:{onboarded.connection_id}.api_key"
        self.assertEqual(onboarded.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(onboarded.declaring_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(onboarded.secret_refs, {"api_key": generated_ref})
        self.assertTrue(onboarded.default_set)
        self.assertEqual(vault.store_calls, [("store", generated_ref, "sk-test-openai-key")])

        self.assertEqual(authority.status, "active")
        self.assertEqual(authority.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(authority.provider_id, OPENAI_PROVIDER_ID)
        self.assertEqual(authority.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(authority.model_id, "gpt-5.5")

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(result.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(result.requested_provider_id, OPENAI_PROVIDER_ID)
        self.assertEqual(result.selected_provider_id, OPENAI_PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(result.selected_model_id, "gpt-5.5")
        self.assertEqual(result.text_outputs, ("OpenAI smoke response.",))
        self.assertEqual(vault.read_refs, [generated_ref])

        self.assertEqual(len(fake_http.calls), 1)
        call = fake_http.calls[0]
        self.assertEqual(call["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(call["body"]["model"], "gpt-5.5")
        self.assertEqual(call["body"]["input"], "Hello OpenAI smoke path")
        self.assertNotIn("max_output_tokens", call["body"])
        assert_authorization_header_matches(
            self,
            header=call["headers"]["authorization"],
            secret_value="sk-test-openai-key",
        )

        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
        )
        for event in events:
            event_text = str(event.payload)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="Hello OpenAI smoke path",
                label="prompt text in smoke invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="OpenAI smoke response.",
                label="provider output in smoke invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="sk-test-openai-key",
                label="secret value in smoke invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden=generated_ref,
                label="secret ref in smoke invocation event",
            )
```

- [ ] **Step 2: Run the smoke test and verify the expected helper failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime.OpenAIProviderRuntimeTests.test_local_model_caller_openai_smoke_path_uses_connections_authority_and_events -v
```

Expected: FAIL with `NameError` for `RecordingReadWriteVault` or `activate_local_model_caller`.

- [ ] **Step 3: Add the test helpers**

Add this helper after `create_openai_connection_and_default`:

```python
def activate_local_model_caller(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
```

Add this class before `RecordingReadableVault`:

```python
class RecordingReadWriteVault:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self.store_calls: list[tuple[str, str, str]] = []
        self.update_calls: list[tuple[str, str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.store_calls.append(("store", ref, value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.update_calls.append(("update", ref, value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        ref = str(secret_ref)
        self._values.pop(ref, None)
        self.delete_calls.append(("delete", ref))
```

- [ ] **Step 4: Run the smoke test and verify it passes**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime.OpenAIProviderRuntimeTests.test_local_model_caller_openai_smoke_path_uses_connections_authority_and_events -v
```

Expected: PASS.

- [ ] **Step 5: Run the focused model/provider tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime tests.test_local_model_caller_plugin tests.test_model_inference_local_invocation tests.test_model_inference_authority_commands tests.test_connection_commands -q
```

Expected: all selected tests pass.

- [ ] **Step 6: Commit the deterministic smoke test**

Run:

```bash
git add tests/test_openai_provider_runtime.py
git commit -m "Prove trusted local OpenAI smoke path"
```

Expected: commit succeeds.

## Task 3: Architecture Guard And Final Verification

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add a targeted smoke-path guard**

Add this test method to `LocalModelCallerArchitectureTests` in
`tests/test_architecture.py`, after `test_model_commands_still_require_explicit_caller_id`:

```python
    def test_openai_smoke_path_uses_real_local_model_caller_not_fixture_runtime(
        self,
    ) -> None:
        source = (PROJECT_ROOT / "tests" / "test_openai_provider_runtime.py").read_text(
            encoding="utf-8"
        )
        smoke_start = source.index(
            "def test_local_model_caller_openai_smoke_path_uses_connections_authority_and_events"
        )
        smoke_end = source.index(
            "def test_openai_runtime_records_started_before_http_and_completed_after_success",
            smoke_start,
        )
        smoke_block = source[smoke_start:smoke_end]

        required_terms = (
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
            "activate_local_model_caller(app_home)",
            "onboard_connection(",
            "grant_model_inference_authority(",
            "invoke_local_model_inference(",
        )
        forbidden_terms = (
            "OPENAI_CALLER_PLUGIN_ID",
            "write_openai_caller_fixture",
            "activate_openai_caller_fixture",
            "invoke_model_inference_with_trace(",
        )

        self.assertEqual([term for term in required_terms if term not in smoke_block], [])
        self.assertEqual([term for term in forbidden_terms if term in smoke_block], [])
```

- [ ] **Step 2: Run the targeted architecture guard**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.LocalModelCallerArchitectureTests.test_openai_smoke_path_uses_real_local_model_caller_not_fixture_runtime -v
```

Expected: PASS.

- [ ] **Step 3: Run the related architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.LocalModelCallerArchitectureTests -v
```

Expected: PASS.

- [ ] **Step 4: Run the full test suite**

Run:

```bash
.venv/bin/python -m unittest -q
```

Expected: all tests pass.

- [ ] **Step 5: Run whitespace verification**

Run:

```bash
git diff --check
```

Expected: no output and exit code `0`.

- [ ] **Step 6: Inspect final working tree**

Run:

```bash
git status --short --branch
```

Expected: only `tests/test_architecture.py` is modified on the current branch.

- [ ] **Step 7: Commit the architecture guard**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard trusted local OpenAI smoke path"
```

Expected: commit succeeds.

- [ ] **Step 8: Run post-commit verification**

Run:

```bash
git status --short --branch
git log --oneline -5
git diff --check HEAD~3..HEAD
```

Expected:

- working tree is clean;
- the three newest commits are ADR-085, smoke test, and architecture guard;
- diff check reports no whitespace errors.

## Final Verification Checklist

Before reporting completion:

- `docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md` exists and is `Accepted`.
- The new OpenAI smoke test uses `LOCAL_MODEL_CALLER_PLUGIN_ID`.
- The new OpenAI smoke test does not call `write_openai_caller_fixture`.
- The new OpenAI smoke test does not call `activate_openai_caller_fixture`.
- The new OpenAI smoke test uses `onboard_connection`.
- The new OpenAI smoke test uses `grant_model_inference_authority`.
- The new OpenAI smoke test uses `invoke_local_model_inference`.
- The local caller plugin directory still contains only `plugin.json`.
- No OpenAI SDK dependency was added.
- No runtime network test was added.
- No prompt text, output text, secret ref, or secret value is asserted as durable event content.
- `.venv/bin/python -m unittest -q` passes.
- `git diff --check HEAD~3..HEAD` is clean.
