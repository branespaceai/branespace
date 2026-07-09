# Host-Mediated Delegated Model Inference Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the ADR-113 runtime boundary that lets a context-aware composite `model.infer` provider invoke only the host-bound downstream `model.infer` provider through the ordinary model inference path.

**Architecture:** Keep `ProviderInvocationContext` generic by adding a narrow host-supplied callable slot and a provider-visible `invoke_bound_model_inference(payload)` method with no provider id, capability name, registry, or handler parameters. Build the model-specific delegated invocation callable only inside `branespace/app/services/model_inference/commands.py`, pass it through the existing provider invocation app-service path, and invoke the downstream provider with `caller_plugin_id` set to the delegator plugin id. Prove the boundary with deterministic fixture plugins, call logs, trace metadata, architecture tests, and no SQL schema change.

**Tech Stack:** Python, unittest, SQLite-backed existing app services, existing plugin runtime loader, existing capability invocation and trace substrate, existing model invocation facts, ruff.

---

## File Structure

Expected modified files:

```text
branespace/app/services/runtime_connection_context/queries.py
branespace/app/services/capability_invocations/queries.py
branespace/app/services/model_inference/commands.py

tests/test_runtime_connection_context.py
tests/test_model_inference_invocation.py
tests/test_architecture.py
```

Do not modify:

```text
branespace/kernel/
branespace/data_layer/
branespace/surfaces/
plugins/
shell/
```

Do not add:

```text
SQL migrations
new tables
generic context.invoke_capability API
provider id argument on context.invoke_bound_model_inference
provider handler references in provider-visible context
active capability registry access in provider-visible context
model-output tool-call parsing
streaming or cancellation behavior
agentic engine active composite provider registration
```

## Invariants

Every implementation task must preserve these invariants:

```text
runtime_connection_context remains model-agnostic
ProviderInvocationContext exposes data and narrow host operations only
the primary provider cannot choose a downstream provider id at call time
delegated model admission uses caller_plugin_id = delegator_plugin_id
downstream invocation uses the ordinary model.infer path
child traces and model facts remain content-free and secret-free
no delegated call reinvokes providers for trace recovery
```

## Task 1: Add The Narrow Provider Context Method

**Files:**
- Modify: `branespace/app/services/runtime_connection_context/queries.py`
- Test: `tests/test_runtime_connection_context.py`

- [ ] **Step 1: Write failing unavailable-method test**

Add this test method to `RuntimeConnectionContextTests` in `tests/test_runtime_connection_context.py` after `test_provider_context_defaults_to_no_operation_binding_context`:

```python
    def test_provider_context_rejects_bound_model_inference_when_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = ProviderInvocationContext(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
            )

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.invoke_bound_model_inference({"schema_version": 1})

        self.assertEqual(str(error.exception), "bound model inference unavailable")
        self.assertIsNone(error.exception.__cause__)
```

- [ ] **Step 2: Write failing callback and no-route-argument test**

Add this test method to `RuntimeConnectionContextTests` after the unavailable-method test:

```python
    def test_provider_context_invokes_bound_model_inference_callback(
        self,
    ) -> None:
        calls: list[dict[str, object]] = []
        payload = {"schema_version": 1, "input": []}

        def invoke_bound(payload_value: object) -> dict[str, object]:
            assert isinstance(payload_value, dict)
            calls.append(payload_value)
            return {"state": "recorded"}

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = ProviderInvocationContext(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=invoke_bound,
            )

            result = context.invoke_bound_model_inference(payload)

            with self.assertRaises(TypeError):
                context.invoke_bound_model_inference(
                    payload,
                    provider_id="ai.branespace.fixture.other",
                )

        self.assertEqual(result, {"state": "recorded"})
        self.assertEqual(calls, [payload])
```

- [ ] **Step 3: Run tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_runtime_connection_context.RuntimeConnectionContextTests.test_provider_context_rejects_bound_model_inference_when_unavailable \
  tests.test_runtime_connection_context.RuntimeConnectionContextTests.test_provider_context_invokes_bound_model_inference_callback \
  -v
```

Expected: FAIL because `ProviderInvocationContext` has no `invoke_bound_model_inference` method and no `bound_model_inference_invoker` constructor parameter.

- [ ] **Step 4: Implement the minimal context API**

In `branespace/app/services/runtime_connection_context/queries.py`, update the `ProviderInvocationContext` slot list:

```python
class ProviderInvocationContext:
    __slots__ = (
        "_bound_model_inference_invoker",
        "_operation_binding_context",
        "_require_default_connection_by_type",
    )
```

Update the constructor signature:

```python
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        selected_provider_plugin_id: str,
        vault: SecretVault,
        secret_value_recorder: Callable[[str], None] | None = None,
        operation_binding_context: Any | None = None,
        bound_model_inference_invoker: Callable[[Any], Any] | None = None,
    ) -> None:
```

Assign the invoker after `_require_default_connection_by_type`:

```python
        self._operation_binding_context = require_immutable_operation_binding_context(
            operation_binding_context
        )
        self._require_default_connection_by_type = require_default_connection_by_type
        self._bound_model_inference_invoker = bound_model_inference_invoker
```

Add the provider-visible method below `require_default_connection`:

```python
    def invoke_bound_model_inference(self, payload: Any) -> Any:
        invoker = self._bound_model_inference_invoker
        if invoker is None:
            raise RuntimeConnectionResolutionError(
                "bound model inference unavailable"
            ) from None
        return invoker(payload)
```

Do not import `model_inference`, `capability_invocations`, `capability_invocation_traces`, plugin runtime, SQLite, or permission services into this file.

- [ ] **Step 5: Run tests to verify they pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_runtime_connection_context -v
```

Expected: PASS.

- [ ] **Step 6: Commit**

Run:

```bash
git add branespace/app/services/runtime_connection_context/queries.py tests/test_runtime_connection_context.py
git commit -m "Add bound model inference context method"
```

## Task 2: Thread The Host Invoker Through Provider Execution

**Files:**
- Modify: `branespace/app/services/capability_invocations/queries.py`
- Modify: `branespace/app/services/model_inference/commands.py`
- Test: `tests/test_model_inference_invocation.py`

- [ ] **Step 1: Extend deterministic provider fixtures for delegation**

In `tests/test_model_inference_invocation.py`, update `grant_model_infer`:

```python
def grant_model_infer(
    app_home: Path,
    *,
    caller_plugin_id: str = MODEL_CALLER_PLUGIN_ID,
) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
```

Update `write_model_provider_fixture` signature:

```python
def write_model_provider_fixture(
    source_root: Path,
    *,
    plugin_dir_name: str = "model_provider",
    plugin_id: str = MODEL_PROVIDER_PLUGIN_ID,
    provider_id: str = MODEL_PROVIDER_ID,
    call_log_path: Path,
    invalid_response: bool = False,
    context_aware_binding_context: bool = False,
    delegate_to_bound_model: bool = False,
    delegate_with_provider_override: bool = False,
    handlerless: bool = False,
    requires_model_infer: bool = False,
) -> Path:
```

Update the manifest call inside `write_model_provider_fixture`:

```python
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=([MODEL_INFER_CAPABILITY_NAME] if requires_model_infer else []),
    )
```

Add these response branches after the existing `context_aware_binding_context` branch:

```python
    if delegate_to_bound_model:
        response_lines = (
            "    child = context.invoke_bound_model_inference(request.payload)",
            "    child_result = child.invocation_result",
            "    if child_result.response_envelope is None:",
            "        output_text = (",
            "            f'delegated: state={child_result.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    else:",
            "        downstream_text = child_result.response_envelope.data['output'][0]['text']",
            "        output_text = (",
            "            f'delegated: {downstream_text}; '",
            "            f'state={child_result.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_with_provider_override:
        response_lines = (
            "    context.invoke_bound_model_inference(",
            "        request.payload,",
            "        provider_id='ai.branespace.fixture.unbound_provider',",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'unexpected'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
```

Update the handler signature selection:

```python
        uses_context = (
            context_aware_binding_context
            or delegate_to_bound_model
            or delegate_with_provider_override
        )
        handler_signature = "request, context" if uses_context else "request"
```

- [ ] **Step 2: Write failing happy-path delegated invocation test**

Add this method to `ModelInferenceInvocationTests` after the existing downstream binding context test:

```python
    def test_context_aware_provider_invokes_bound_downstream_model_inference(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegated hello"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            (
                "delegated: deterministic: delegated hello; "
                "state=succeeded; trace=recorded"
            ),
        )
        self.assertEqual(primary_call_log_path.read_text(encoding="utf-8"), "called\n")
        self.assertEqual(downstream_call_log_path.read_text(encoding="utf-8"), "called\n")
        self.assertEqual(traced.trace_state, "recorded")
        self.assertEqual(
            [(trace.caller_plugin_id, trace.selected_provider_id) for trace in traces[-2:]],
            [
                (MODEL_PROVIDER_PLUGIN_ID, DOWNSTREAM_MODEL_PROVIDER_ID),
                (MODEL_CALLER_PLUGIN_ID, MODEL_PROVIDER_ID),
            ],
        )
        for trace in traces[-2:]:
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)
```

- [ ] **Step 3: Run the test to verify it fails**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_model_inference_invocation.ModelInferenceInvocationTests.test_context_aware_provider_invokes_bound_downstream_model_inference \
  -v
```

Expected: FAIL because no bound model inference invoker is supplied to `ProviderInvocationContext`.

- [ ] **Step 4: Pass a host invoker through generic provider execution**

In `branespace/app/services/capability_invocations/queries.py`, add `Callable` to the import:

```python
from collections.abc import Callable, Iterable, Mapping, Sequence
```

Update `_invoke_untyped_prepared_capability_provider`:

```python
def _invoke_untyped_prepared_capability_provider(
    prepared: PreparedCapabilityProviderInvocation,
    *,
    revalidate: bool = True,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
) -> CapabilityProviderInvocationResult:
```

Pass the invoker into `invoke_provider_handler`:

```python
    return invoke_provider_handler(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
        plugin_source_roots=prepared.plugin_source_roots,
        vault=prepared.vault,
        operation_binding_context=prepared.operation_binding_context,
        bound_model_inference_invoker=bound_model_inference_invoker,
    )
```

Update `invoke_provider_handler`:

```python
def invoke_provider_handler(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handler_ref: ProviderHandlerReference,
    plugin_source_roots: tuple[Path, ...],
    vault: SecretVault | None,
    operation_binding_context: Any | None = None,
    bound_model_inference_invoker: Callable[[Any], Any] | None = None,
) -> CapabilityProviderInvocationResult:
```

Pass it into `ProviderInvocationContext`:

```python
            context = ProviderInvocationContext(
                app_home=preparation.app_home,
                plugin_source_roots=plugin_source_roots,
                selected_provider_plugin_id=request_envelope.selected_provider_plugin_id,
                vault=vault if vault is not None else default_secret_vault_registry(),
                secret_value_recorder=record_revealed_secret,
                operation_binding_context=operation_binding_context,
                bound_model_inference_invoker=bound_model_inference_invoker,
            )
```

- [ ] **Step 5: Build the model-specific bound invoker**

In `branespace/app/services/model_inference/commands.py`, add this helper near `invoke_prepared_model_inference_provider`:

```python
def bound_model_inference_invoker_from_prepared(
    prepared: PreparedCapabilityProviderInvocation,
):
    binding_context = prepared.operation_binding_context
    if not isinstance(binding_context, ModelInferenceProviderBindingContext):
        return None
    if not binding_context.downstream_required or binding_context.downstream is None:
        return None
    request_envelope = prepared.request_envelope
    if not isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return None

    primary = binding_context.primary
    downstream = binding_context.downstream
    if downstream.provider_id == primary.provider_id:
        return None

    def invoke_bound_model_inference(payload: Any) -> CapabilityProviderTracedInvocationResult:
        return invoke_model_inference_with_trace(
            home=prepared.preparation.app_home,
            caller_plugin_id=primary.provider_plugin_id,
            command_origin=request_envelope.command_origin,
            payload=payload,
            provider_id=downstream.provider_id,
            downstream_provider_id=None,
            downstream_requirement_declarations=(),
            plugin_source_roots=prepared.plugin_source_roots,
            vault=prepared.vault,
        )

    return invoke_bound_model_inference
```

Update the provider execution call in `invoke_prepared_model_inference_provider`:

```python
    result = _invoke_untyped_prepared_capability_provider(
        prepared,
        revalidate=False,
        bound_model_inference_invoker=bound_model_inference_invoker_from_prepared(
            prepared
        ),
    )
```

Do not pass `downstream_requirement_declarations` into the child invocation. This intentionally makes delegated calls primary-only, so nested delegation is unavailable unless a separate plan changes cycle-control policy.

- [ ] **Step 6: Run the happy-path test**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_model_inference_invocation.ModelInferenceInvocationTests.test_context_aware_provider_invokes_bound_downstream_model_inference \
  -v
```

Expected: PASS.

- [ ] **Step 7: Commit**

Run:

```bash
git add \
  branespace/app/services/capability_invocations/queries.py \
  branespace/app/services/model_inference/commands.py \
  tests/test_model_inference_invocation.py
git commit -m "Add host-mediated delegated model inference"
```

## Task 3: Prove Fail-Closed Delegation Boundaries

**Files:**
- Modify: `tests/test_model_inference_invocation.py`
- Modify: implementation files only if these tests expose a bug

- [ ] **Step 1: Add no-downstream-binding boundary test**

Add this method to `ModelInferenceInvocationTests`:

```python
    def test_bound_model_delegation_requires_downstream_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("no downstream"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(primary_call_log_path.read_text(encoding="utf-8"), "called\n")
        self.assertFalse(downstream_call_log_path.exists())
```

- [ ] **Step 2: Add arbitrary-provider-override boundary test**

Add this method to `ModelInferenceInvocationTests`:

```python
    def test_bound_model_delegation_rejects_provider_override_argument(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_with_provider_override=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("override denied"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(primary_call_log_path.read_text(encoding="utf-8"), "called\n")
        self.assertFalse(downstream_call_log_path.exists())
```

- [ ] **Step 3: Add delegator-authority boundary test**

Add this method to `ModelInferenceInvocationTests`:

```python
    def test_bound_model_delegation_checks_delegator_model_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegator lacks grant"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated: state=admission_denied; trace=recorded",
        )
        self.assertEqual(primary_call_log_path.read_text(encoding="utf-8"), "called\n")
        self.assertFalse(downstream_call_log_path.exists())
        self.assertEqual(traces[-2].caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(traces[-2].selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertEqual(traces[-2].invocation_state, "admission_denied")
```

- [ ] **Step 4: Add nested-delegation rejection boundary test**

Add this method to `ModelInferenceInvocationTests`:

```python
    def test_bound_model_delegation_rejects_nested_delegation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            grant_model_infer(
                app_home,
                caller_plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
            )

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("nested denied"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated: state=provider_failed; trace=recorded",
        )
        self.assertEqual(primary_call_log_path.read_text(encoding="utf-8"), "called\n")
        self.assertEqual(downstream_call_log_path.read_text(encoding="utf-8"), "called\n")
```

- [ ] **Step 5: Run fail-closed tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_model_inference_invocation.ModelInferenceInvocationTests.test_bound_model_delegation_requires_downstream_binding \
  tests.test_model_inference_invocation.ModelInferenceInvocationTests.test_bound_model_delegation_rejects_provider_override_argument \
  tests.test_model_inference_invocation.ModelInferenceInvocationTests.test_bound_model_delegation_checks_delegator_model_authority \
  tests.test_model_inference_invocation.ModelInferenceInvocationTests.test_bound_model_delegation_rejects_nested_delegation \
  -v
```

Expected: PASS after Task 2. If any test fails, change only the smallest app-service code needed to satisfy the failed assertion.

- [ ] **Step 6: Commit**

Run:

```bash
git add branespace/app/services tests/test_model_inference_invocation.py
git commit -m "Harden delegated model inference boundaries"
```

## Task 4: Add Architecture Guardrails

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Write architecture tests for ADR-113**

Add these tests near the existing ADR-112 architecture tests:

```python
    def test_adr_113_bound_model_context_api_stays_model_agnostic(self) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "runtime_connection_context" / "queries.py"
        )
        source = service_path.read_text(encoding="utf-8")
        forbidden_symbols = (
            "ModelInference",
            "model_inference",
            "invoke_capability_provider",
            "invoke_model_inference",
            "invoke_prepared_model_inference_provider",
            "CapabilityProviderTracedInvocationResult",
            "load_plugin_runtime_providers",
            "ActiveCapabilityRegistry",
            "provider_handlers",
            "ProviderHandlerReference",
            "SQLiteEventStore",
            "append_event",
            "trace_capability",
            "database_path",
            "connect_database",
        )

        self.assertIn("invoke_bound_model_inference", source)
        self.assertNotIn("invoke_capability(", source)
        self.assertEqual(text_symbol_references(service_path, forbidden_symbols), ())

    def test_adr_113_delegated_model_invocation_stays_in_model_app_service(
        self,
    ) -> None:
        allowed_paths = {
            Path("app") / "services" / "model_inference" / "commands.py",
        }
        forbidden_symbols = (
            "bound_model_inference_invoker_from_prepared",
            "downstream_provider_id=None",
            "caller_plugin_id=primary.provider_plugin_id",
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureTests.test_adr_113_bound_model_context_api_stays_model_agnostic \
  tests.test_architecture.ArchitectureTests.test_adr_113_delegated_model_invocation_stays_in_model_app_service \
  -v
```

Expected: PASS after Tasks 1 and 2. If a test fails, keep the fix in app-service wiring; do not move model-specific code into runtime context.

- [ ] **Step 3: Commit**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Add delegated model inference architecture guardrails"
```

## Task 5: Verification Sweep And Agentic Engine Handoff

**Files:**
- Review: `docs/adr/ADR-113-host-mediated-delegated-model-inference-invocation-boundary.md`
- Review: changed source and test files from Tasks 1 through 4

- [ ] **Step 1: Run targeted verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_runtime_connection_context \
  tests.test_model_inference_invocation \
  tests.test_model_inference_downstream_binding \
  tests.test_model_inference_downstream_binding_inspection \
  tests.test_architecture \
  -v
```

Expected: PASS.

- [ ] **Step 2: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Expected: PASS.

- [ ] **Step 3: Run lint or syntax fallback**

Run:

```bash
.venv/bin/ruff check .
```

Expected: PASS. If `ruff` is unavailable in the environment, run:

```bash
.venv/bin/python -m compileall branespace tests
```

Expected: PASS.

- [ ] **Step 4: Inspect the final diff**

Run:

```bash
git diff --check
git diff --stat HEAD
git diff HEAD -- \
  branespace/app/services/runtime_connection_context/queries.py \
  branespace/app/services/capability_invocations/queries.py \
  branespace/app/services/model_inference/commands.py \
  tests/test_runtime_connection_context.py \
  tests/test_model_inference_invocation.py \
  tests/test_architecture.py
```

Expected: no whitespace errors; diff contains only the ADR-113 runtime boundary.

- [ ] **Step 5: Send this message to the agentic engine plugin implementation thread**

Use this exact technical handoff only after all verification commands pass:

```text
ADR-113 runtime boundary is implemented in branespace-core. A context-aware composite model.infer provider can call context.invoke_bound_model_inference(payload), and the host will invoke only the operation-bound model.infer.downstream_provider through the ordinary traced model inference path. The method accepts no provider id or capability name. Downstream admission uses caller_plugin_id = the delegator provider plugin id, so the agentic engine plugin must declare it requires model.infer and must receive normal model.infer authority grants before delegating. Nested delegation is unavailable in this first runtime slice because child invocations are prepared primary-only. Please keep the agentic engine composite provider inactive until your fixture proves it can use this context method without direct branespace app-service imports or provider selection metadata.
```

- [ ] **Step 6: Final commit if Tasks 1 through 4 were squashed or verification changed files**

If Task 5 changes no files, skip this commit. If it changes files, run:

```bash
git add branespace tests docs
git commit -m "Verify delegated model inference runtime boundary"
```

## Self-Review

Spec coverage:

```text
bound context method: Task 1
no arbitrary provider id: Tasks 1 and 3
ordinary model.infer path: Task 2
delegator authority subject: Tasks 2 and 3
no ambient registry or handler access: Tasks 1 and 4
self-recursive binding rejection: existing ADR-112 tests remain in suite
nested delegation rejection: Task 3
distinct parent and child attempts: Task 2 trace assertions
metadata-only trace and model facts: Task 2 trace assertions plus existing ADR-035 and ADR-080 suites
legacy one-argument handlers cannot delegate: Task 1 API requires context and Task 2 only passes invoker to context-aware handlers
agentic engine activation remains blocked: File Structure and Task 5 handoff
```

Placeholder scan:

```text
No placeholder tokens are intentionally present.
No code step relies on a provider-specific SDK, network access, new migration, HTTP surface, Web Shell surface, or active agentic engine provider.
```

Type consistency:

```text
ProviderInvocationContext.invoke_bound_model_inference(payload: Any) -> Any
bound_model_inference_invoker: Callable[[Any], Any] | None
bound_model_inference_invoker_from_prepared(...) returns Callable[[Any], CapabilityProviderTracedInvocationResult] | None by inference
child invocation returns existing CapabilityProviderTracedInvocationResult
fixture provider reads child.invocation_result and child.trace_state
```
