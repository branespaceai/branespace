# Local HTTP Capability Invocation Command Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-041 by adding exactly one guarded local HTTP command, `POST /api/v1/capability-invocations`, that invokes a capability provider once per scoped idempotency key.

**Architecture:** Keep provider execution in `app/services/capability_invocations`, idempotency persistence access in `app/services/command_idempotency`, local HTTP command orchestration in a new app-service package, and FastAPI code as a thin surface adapter. The route verifies host-issued authority from headers before body parsing, then delegates to a transport-neutral command protocol.

**Tech Stack:** Python, FastAPI, Pydantic, SQLite, unittest, ruff.

---

## File Map

- Modify `branespace/app/services/capability_invocation_preflights/queries.py`
  - Admit `LOCAL_HTTP_COMMAND_ORIGIN` for `kernel.capability_invocations.invoke`.
- Modify `branespace/app/services/capability_invocations/dtos.py`
  - Add `PreparedCapabilityProviderInvocation`.
- Modify `branespace/app/services/capability_invocations/queries.py`
  - Split preparation from provider handler execution while keeping `invoke_capability_provider` as the existing public convenience function.
- Modify `branespace/app/services/capability_invocations/__init__.py`
  - Export the prepared invocation helpers.
- Modify `branespace/app/services/capability_invocation_traces/commands.py`
  - Add a trace-only helper that accepts an already invoked result.
- Modify `branespace/app/services/capability_invocation_traces/__init__.py`
  - Export the trace-only helper.
- Modify `branespace/app/services/command_idempotency/commands.py`
  - Add app-service wrappers for complete and fail updates.
- Modify `branespace/app/services/command_idempotency/__init__.py`
  - Export the complete and fail wrappers.
- Create `branespace/app/services/local_http_capability_invocations/__init__.py`
  - Export the local HTTP command service API.
- Create `branespace/app/services/local_http_capability_invocations/dtos.py`
  - Define transport-neutral result DTOs.
- Create `branespace/app/services/local_http_capability_invocations/commands.py`
  - Orchestrate authority-scope input, command admission, preparation, idempotency reserve, provider invocation, trace, and idempotency finalize.
- Create `branespace/app/server/capability_invocations.py`
  - Adapt app-service DTOs into HTTP contract projections.
- Create `branespace/surfaces/http/contracts/capability_invocations.py`
  - Define framework-neutral command protocol and projections.
- Modify `branespace/surfaces/http/contracts/services.py`
  - Add `capability_invocation_command`.
- Create `branespace/surfaces/http/schemas/capability_invocations.py`
  - Define the strict request and bounded response schemas.
- Create `branespace/surfaces/http/routes/capability_invocations.py`
  - Add the only mutating HTTP route.
- Modify `branespace/surfaces/http/application/asgi.py`
  - Include the new route.
- Modify `branespace/app/server/main.py`
  - Wire the command adapter into `HttpServices`.
- Modify `tests/test_command_policy.py`
  - Lock that local HTTP is admitted only for the capability invocation command descriptor.
- Modify `tests/test_capability_invocation_preflight.py`
  - Replace old `local.http` denial assertions with a distinct unsupported origin and add local HTTP admission coverage.
- Modify `tests/test_capability_invocations.py`
  - Cover prepared invocation split without changing existing behavior.
- Modify `tests/test_capability_invocation_traces.py`
  - Cover trace-only helper reuse.
- Modify `tests/test_command_idempotency_sqlite.py`
  - Cover app-service complete and fail wrappers.
- Create `tests/test_local_http_capability_invocations.py`
  - Cover orchestration without FastAPI.
- Create `tests/test_http_capability_invocations.py`
  - Cover route behavior, authority, schema, idempotency, traces, and response bounding.
- Modify `tests/test_http_command_authority.py`
  - Update the server-composition assertion now that one POST route is allowed.
- Modify `tests/test_architecture.py`
  - Replace the blanket mutating-route ban with a single-route allowlist and add route thinness checks.

## Task 1: Admit Local HTTP And Split Prepared Invocation

**Files:**
- Modify: `branespace/app/services/capability_invocation_preflights/queries.py`
- Modify: `branespace/app/services/capability_invocations/dtos.py`
- Modify: `branespace/app/services/capability_invocations/queries.py`
- Modify: `branespace/app/services/capability_invocations/__init__.py`
- Modify: `tests/test_command_policy.py`
- Modify: `tests/test_capability_invocation_preflight.py`
- Modify: `tests/test_capability_invocations.py`

- [ ] **Step 1: Write failing command-admission tests**

In `tests/test_command_policy.py`, import `LOCAL_HTTP_COMMAND_ORIGIN` with the existing `LOCAL_CLI_COMMAND_ORIGIN` import and add:

```python
    def test_capability_invocation_policy_allows_local_http_only_for_that_command(
        self,
    ) -> None:
        from branespace.app.services.capability_invocation_preflights.queries import (
            CAPABILITY_INVOCATION_COMMAND_POLICY,
        )

        allowed = CAPABILITY_INVOCATION_COMMAND_POLICY.decide(
            CommandRequest(
                command_name="kernel.capability_invocations.invoke",
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )
        denied = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        ).decide(
            CommandRequest(
                command_name="kernel.plugins.install",
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )

        self.assertTrue(allowed.allowed)
        self.assertEqual(allowed.origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertFalse(denied.allowed)
```

In `tests/test_capability_invocation_preflight.py`, change the current `local.http` denial tests to use `"remote.http"`, then add:

```python
    def test_local_http_origin_is_admitted_without_creating_missing_database(
        self,
    ) -> None:
        from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_capability_invocation_preflight(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.command_allowed)
            self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertEqual(result.preflight_state, "unavailable")
            self.assertEqual(result.database_error, "database missing")
            self.assertFalse(database_path(app_home).exists())
```

- [ ] **Step 2: Run the focused admission tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_command_policy.CommandPolicyTests.test_capability_invocation_policy_allows_local_http_only_for_that_command \
  tests.test_capability_invocation_preflight.CapabilityInvocationPreflightTests.test_local_http_origin_is_admitted_without_creating_missing_database
```

Expected: FAIL because `local.http` is not yet in the invocation command descriptor.

- [ ] **Step 3: Admit `local.http` for the existing capability invocation command**

In `branespace/app/services/capability_invocation_preflights/queries.py`, import `LOCAL_HTTP_COMMAND_ORIGIN` and update only this descriptor:

```python
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
)

CAPABILITY_INVOCATION_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=CAPABILITY_INVOCATION_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)
```

- [ ] **Step 4: Run the focused admission tests and verify they pass**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_command_policy.CommandPolicyTests.test_capability_invocation_policy_allows_local_http_only_for_that_command \
  tests.test_capability_invocation_preflight.CapabilityInvocationPreflightTests.test_local_http_origin_is_admitted_without_creating_missing_database
```

Expected: OK.

- [ ] **Step 5: Write failing prepared-invocation split tests**

In `tests/test_capability_invocations.py`, import the new helpers:

```python
from branespace.app.services.capability_invocations import (
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
```

Add:

```python
    def test_prepared_invocation_does_not_call_provider_until_invoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            prepared = prepare_capability_provider_invocation(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"nested": {"items": [1]}},
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(prepared.preparation.preparation_state, "ready")
            self.assertIsNotNone(prepared.request_envelope)
            self.assertIsNone(prepared.response_envelope)

            invoked = invoke_prepared_capability_provider(prepared)

        self.assertEqual(invoked.invocation_state, "succeeded")
        self.assertIsNotNone(invoked.response_envelope)
        self.assertEqual(invoked.response_envelope.data["nested_items"], [1])
```

- [ ] **Step 6: Run the prepared-invocation test and verify it fails**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocations.CapabilityProviderInvocationTests.test_prepared_invocation_does_not_call_provider_until_invoked
```

Expected: FAIL because the helpers do not exist.

- [ ] **Step 7: Add the prepared invocation DTO**

In `branespace/app/services/capability_invocations/dtos.py`, add:

```python
@dataclass(frozen=True)
class PreparedCapabilityProviderInvocation:
    preparation: Any
    request_envelope: Any | None
    response_envelope: None
    plugin_source_roots: tuple[Path, ...]
```

- [ ] **Step 8: Split preparation from provider execution**

In `branespace/app/services/capability_invocations/queries.py`, add:

```python
def prepare_capability_provider_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> PreparedCapabilityProviderInvocation:
    source_roots = tuple(plugin_source_roots)
    preparation = prepare_capability_invocation_envelope(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=source_roots,
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=None,
        plugin_source_roots=source_roots,
    )


def invoke_prepared_capability_provider(
    prepared: PreparedCapabilityProviderInvocation,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    if preparation.preparation_state != "ready":
        return result_from_preparation(preparation=preparation)

    request_envelope = prepared.request_envelope
    if not isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return handler_missing_result(preparation=preparation)

    runtime = load_plugin_runtime_providers(
        home=preparation.app_home,
        plugin_source_roots=prepared.plugin_source_roots,
    )
    handler_ref = selected_provider_handler(
        runtime.provider_handlers,
        request_envelope=request_envelope,
    )
    if handler_ref is None:
        return handler_missing_result(preparation=preparation)

    return invoke_provider_handler(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=handler_ref,
    )
```

Move the existing provider `try/except` body into:

```python
def invoke_provider_handler(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handler_ref: ProviderHandlerReference,
) -> CapabilityProviderInvocationResult:
    try:
        provider_return = handler_ref.handler(request_envelope)
    except Exception as exc:
        return CapabilityProviderInvocationResult(
            app_home=preparation.app_home,
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            command_allowed=preparation.command_allowed,
            command_reason=preparation.command_reason,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            invocation_state="provider_failed",
            invocation_reason=PROVIDER_FAILED_REASON,
            preparation=preparation,
            request_envelope=request_envelope,
            response_envelope=None,
            provider_error_type=type(exc).__name__,
            provider_error_reason=PROVIDER_FAILED_REASON,
            response_error=None,
        )
    return result_from_provider_return(
        preparation=preparation,
        request_envelope=request_envelope,
        provider_return=provider_return,
    )
```

Move the existing response-envelope validation branch into `result_from_provider_return` without changing result states or leakage behavior. Then rewrite `invoke_capability_provider` as:

```python
def invoke_capability_provider(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityProviderInvocationResult:
    return invoke_prepared_capability_provider(
        prepare_capability_provider_invocation(
            home=home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            command_origin=command_origin,
            payload=payload,
            provider_id=provider_id,
            plugin_source_roots=plugin_source_roots,
        )
    )
```

- [ ] **Step 9: Export the prepared invocation helpers**

In `branespace/app/services/capability_invocations/__init__.py`, export:

```python
from branespace.app.services.capability_invocations.dtos import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.capability_invocations.queries import (
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
```

and include both new names in `__all__`.

- [ ] **Step 10: Run focused invocation tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocations
```

Expected: OK.

- [ ] **Step 11: Commit Task 1**

Run:

```bash
git add \
  branespace/app/services/capability_invocation_preflights/queries.py \
  branespace/app/services/capability_invocations/dtos.py \
  branespace/app/services/capability_invocations/queries.py \
  branespace/app/services/capability_invocations/__init__.py \
  tests/test_command_policy.py \
  tests/test_capability_invocation_preflight.py \
  tests/test_capability_invocations.py
git commit -m "Admit local HTTP capability invocation preparation"
```

## Task 2: Add Idempotency Finalizers And Trace-Only Helper

**Files:**
- Modify: `branespace/app/services/command_idempotency/commands.py`
- Modify: `branespace/app/services/command_idempotency/__init__.py`
- Modify: `branespace/app/services/capability_invocation_traces/commands.py`
- Modify: `branespace/app/services/capability_invocation_traces/__init__.py`
- Modify: `tests/test_command_idempotency_sqlite.py`
- Modify: `tests/test_capability_invocation_traces.py`

- [ ] **Step 1: Write failing app-service finalizer tests**

In `tests/test_command_idempotency_sqlite.py`, import:

```python
from branespace.app.services.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
```

Add tests that reserve through the app service, then complete/fail through the app service:

```python
    def test_app_service_complete_updates_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            scope = command_scope()
            reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            completed = complete_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                trace_event_id="event-1",
                trace_event_sequence=7,
                now=LATER,
            )

        self.assertEqual(completed.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(completed.selected_provider_id, "provider.selected")
        self.assertEqual(completed.trace_event_sequence, 7)

    def test_app_service_fail_updates_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            scope = command_scope()
            reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            failed = fail_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                trace_event_id=None,
                trace_event_sequence=None,
                failure_category="provider_invocation",
                failure_reason="provider_failed",
                now=LATER,
            )

        self.assertEqual(failed.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(failed.failure_category, "provider_invocation")
        self.assertEqual(failed.failure_reason, "provider_failed")
```

- [ ] **Step 2: Run finalizer tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_command_idempotency_sqlite.CommandIdempotencySQLiteIntegrationTests.test_app_service_complete_updates_existing_record \
  tests.test_command_idempotency_sqlite.CommandIdempotencySQLiteIntegrationTests.test_app_service_fail_updates_existing_record
```

Expected: FAIL because the wrappers do not exist.

- [ ] **Step 3: Implement complete and fail app-service wrappers**

In `branespace/app/services/command_idempotency/commands.py`, factor the database access into a helper:

```python
def _with_registry(
    *,
    home: Path | None,
    operation: str,
    callback: Callable[[SQLiteCommandIdempotencyRegistry], T],
) -> T:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise CommandIdempotencyCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        with closing(connect_existing_database(db_path)) as connection:
            return callback(SQLiteCommandIdempotencyRegistry(connection))
    except DATABASE_OPERATION_ERRORS as exc:
        raise CommandIdempotencyCommandError(
            f"Command idempotency {operation} failed: {exc}"
        ) from exc
```

Use it from `reserve_command_idempotency`, then add:

```python
def complete_command_idempotency(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    trace_event_id: str | None,
    trace_event_sequence: int | None,
    now: str,
) -> CommandIdempotencyRecord:
    return _with_registry(
        home=home,
        operation="completion",
        callback=lambda registry: registry.complete(
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            now=now,
        ),
    )


def fail_command_idempotency(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    trace_event_id: str | None,
    trace_event_sequence: int | None,
    failure_category: str,
    failure_reason: str,
    now: str,
) -> CommandIdempotencyRecord:
    return _with_registry(
        home=home,
        operation="failure",
        callback=lambda registry: registry.fail(
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            failure_category=failure_category,
            failure_reason=failure_reason,
            now=now,
        ),
    )
```

Do not pass payloads, responses, tokens, handler names, source paths, or tracebacks.

- [ ] **Step 4: Export finalizer wrappers**

In `branespace/app/services/command_idempotency/__init__.py`, export:

```python
from branespace.app.services.command_idempotency.commands import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
```

- [ ] **Step 5: Run command idempotency tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_command_idempotency_sqlite
```

Expected: OK.

- [ ] **Step 6: Write failing trace-only helper test**

In `tests/test_capability_invocation_traces.py`, import `trace_capability_provider_invocation_result` and add:

```python
    def test_trace_existing_invocation_result_records_trace_without_reinvoking_provider(
        self,
    ) -> None:
        from branespace.app.services.capability_invocations import invoke_capability_provider
        from tests.test_capability_admission_inspection import (
            CALLER_PLUGIN_ID,
            CAPABILITY_NAME,
            PROVIDER_PLUGIN_ID,
            install_enable_activate_plugin,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            invocation_result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            before_event_count = len(event_types(app_home))

            traced = trace_capability_provider_invocation_result(invocation_result)

        self.assertEqual(traced.trace_state, TRACE_RECORDED_STATE)
        self.assertEqual(len(event_types(app_home)), before_event_count + 1)
        self.assertIs(traced.invocation_result, invocation_result)
```

- [ ] **Step 7: Implement trace-only helper**

In `branespace/app/services/capability_invocation_traces/commands.py`, add:

```python
def trace_capability_provider_invocation_result(
    invocation_result: CapabilityProviderInvocationResult,
) -> CapabilityProviderTracedInvocationResult:
    if not is_trace_eligible(invocation_result):
        return CapabilityProviderTracedInvocationResult(
            invocation_result=invocation_result,
            trace_state=TRACE_SKIPPED_STATE,
            trace_reason=TRACE_SKIPPED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )
    try:
        trace_event = record_trace_event(invocation_result)
    except Exception:
        return CapabilityProviderTracedInvocationResult(
            invocation_result=invocation_result,
            trace_state=TRACE_FAILED_STATE,
            trace_reason=TRACE_FAILED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )
    return CapabilityProviderTracedInvocationResult(
        invocation_result=invocation_result,
        trace_state=TRACE_RECORDED_STATE,
        trace_reason=TRACE_RECORDED_REASON,
        trace_event_id=trace_event.id,
        trace_event_sequence=trace_event.sequence,
    )
```

Rewrite `invoke_capability_provider_with_trace` to call this helper after `invoke_capability_provider`.

- [ ] **Step 8: Export trace-only helper**

In `branespace/app/services/capability_invocation_traces/__init__.py`, export `trace_capability_provider_invocation_result`.

- [ ] **Step 9: Run focused trace tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces
```

Expected: OK.

- [ ] **Step 10: Commit Task 2**

Run:

```bash
git add \
  branespace/app/services/command_idempotency/commands.py \
  branespace/app/services/command_idempotency/__init__.py \
  branespace/app/services/capability_invocation_traces/commands.py \
  branespace/app/services/capability_invocation_traces/__init__.py \
  tests/test_command_idempotency_sqlite.py \
  tests/test_capability_invocation_traces.py
git commit -m "Add invocation trace and idempotency finalizers"
```

## Task 3: Add Local HTTP Invocation Command App Service

**Files:**
- Create: `branespace/app/services/local_http_capability_invocations/__init__.py`
- Create: `branespace/app/services/local_http_capability_invocations/dtos.py`
- Create: `branespace/app/services/local_http_capability_invocations/commands.py`
- Create: `tests/test_local_http_capability_invocations.py`

- [ ] **Step 1: Write failing orchestration tests**

Create `tests/test_local_http_capability_invocations.py` with these concrete tests:

- `test_ready_first_attempt_invokes_once_traces_and_completes_idempotency`: activate the repo-local provider and caller probes, invoke with `payload={"client": "http"}`, assert `result_state == "completed"`, `idempotency_state == "reserved"`, `invocation_state == "succeeded"`, one trace event exists with `command_origin == "local.http"`, one idempotency row exists with state `completed`, and `response_envelope.data["probe"] == "system.provider_probe"`.
- `test_duplicate_completed_returns_metadata_without_response_replay`: call the service twice with the same `idempotency_key` and payload, assert the second result has `result_state == "duplicate_completed"`, `response_envelope is None`, and the trace event count remains one.
- `test_same_key_different_payload_conflicts_without_reinvoking`: call once with `{"value": 1}` and again with `{"value": 2}`, assert the second result has `result_state == "idempotency_conflict"`, `response_envelope is None`, one idempotency row, and one trace event.
- `test_invalid_payload_and_unavailable_preflight_do_not_reserve_idempotency`: call once with a non-object payload and once against a missing database home, assert both return unreserved diagnostic states and no `command_idempotency` row is created.
- `test_provider_failure_fails_idempotency_without_exception_message_leakage`: use the failing provider fixture, assert `result_state == "failed"`, `invocation_state == "provider_failed"`, `idempotency_record_state == "failed"`, `idempotency_failure_category == "provider_invocation"`, `idempotency_failure_reason == "provider_failed"`, and `"secret-token-123"` is absent from `repr(result)`.

Use existing helpers from `tests.test_capability_admission_inspection` and `tests.test_capability_invocations`. Use `connect_database(database_path(app_home))` to count `command_idempotency` rows and `SQLiteEventStore` to inspect trace events. Use `authority_scope=f"app_home:{app_home}"`, `idempotency_key="request-1"`, and this deterministic clock:

```python
from datetime import UTC, datetime


NOW = datetime(2026, 6, 24, 10, 0, 0, tzinfo=UTC)
NOW_TEXT = "2026-06-24T10:00:00Z"
EXPIRES_AT_TEXT = "2026-06-25T10:00:00Z"


def fixed_clock() -> datetime:
    return NOW
```

- [ ] **Step 2: Run app-service command tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_capability_invocations
```

Expected: FAIL because the service package does not exist.

- [ ] **Step 3: Define DTOs**

In `branespace/app/services/local_http_capability_invocations/dtos.py`, define:

```python
@dataclass(frozen=True)
class CapabilityInvocationEnvelopeMetadata:
    invocation_id: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_capability_name: str
    selected_risk_class: str


@dataclass(frozen=True)
class CapabilityInvocationResponseData:
    invocation_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class LocalHttpCapabilityInvocationResult:
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    invocation_state: str | None
    invocation_reason: str | None
    request_envelope: CapabilityInvocationEnvelopeMetadata | None
    response_envelope: CapabilityInvocationResponseData | None
    trace_state: str | None
    trace_reason: str | None
    trace_event_id: str | None
    trace_event_sequence: int | None
```

The DTO intentionally omits authority tokens, authority scope, raw request payload, event payloads, grant rows, handler names, module names, source paths, locals, and tracebacks.

- [ ] **Step 4: Implement command workflow**

In `branespace/app/services/local_http_capability_invocations/commands.py`, implement:

```python
IDEMPOTENCY_TTL = timedelta(hours=24)


def invoke_capability_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    caller_plugin_id: str,
    capability_name: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpCapabilityInvocationResult:
    prepared = prepare_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
    )
    preparation = prepared.preparation
    if preparation.preparation_state != "ready":
        return result_from_unreserved_preparation(preparation)

    request = prepared.request_envelope
    scope = CommandIdempotencyScope(
        command_name=preparation.command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
    )
    request_digest = command_idempotency_request_digest(
        scope=scope,
        payload=request.payload,
    )
    now, expires_at = idempotency_timestamps(clock)
    reservation = reserve_command_idempotency(
        home=preparation.app_home,
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        selected_provider_id=request.selected_provider_id,
        invocation_id=request.invocation_id,
        now=now,
        expires_at=expires_at,
    )
    return result_from_reservation(
        home=preparation.app_home,
        scope=scope,
        idempotency_key=idempotency_key,
        prepared=prepared,
        reservation=reservation,
        now=now,
    )
```

Implement `result_from_reservation` with these exact branches:

- `RESERVED`: call `invoke_prepared_capability_provider(prepared)` exactly once, call `trace_capability_provider_invocation_result(invocation_result)`, then call `complete_command_idempotency` if `invocation_state == "succeeded"`; otherwise call `fail_command_idempotency` with `failure_category="provider_invocation"` and `failure_reason=invocation_state`.
- `DUPLICATE_IN_PROGRESS`: return `result_state="duplicate_in_progress"` with no response envelope.
- `DUPLICATE_COMPLETED`: return `result_state="duplicate_completed"` with no response envelope.
- `DUPLICATE_FAILED`: return `result_state="duplicate_failed"` with no response envelope.
- `CONFLICT`: return `result_state="idempotency_conflict"` with no provider invocation.

Use this timestamp helper:

```python
def utc_now() -> datetime:
    return datetime.now(UTC)


def idempotency_timestamps(clock: Callable[[], datetime]) -> tuple[str, str]:
    now = clock()
    expires_at = now + IDEMPOTENCY_TTL
    return timestamp_string(now), timestamp_string(expires_at)


def timestamp_string(value: datetime) -> str:
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")
```

- [ ] **Step 5: Export app-service command**

In `branespace/app/services/local_http_capability_invocations/__init__.py`, export:

```python
from branespace.app.services.local_http_capability_invocations.commands import (
    invoke_capability_from_local_http,
)
from branespace.app.services.local_http_capability_invocations.dtos import (
    CapabilityInvocationEnvelopeMetadata,
    CapabilityInvocationResponseData,
    LocalHttpCapabilityInvocationResult,
)
```

- [ ] **Step 6: Run app-service command tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_capability_invocations
```

Expected: OK.

- [ ] **Step 7: Commit Task 3**

Run:

```bash
git add \
  branespace/app/services/local_http_capability_invocations \
  tests/test_local_http_capability_invocations.py
git commit -m "Add local HTTP capability invocation command service"
```

## Task 4: Add HTTP Contracts, Schemas, Route, And Server Wiring

**Files:**
- Create: `branespace/app/server/capability_invocations.py`
- Create: `branespace/surfaces/http/contracts/capability_invocations.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Create: `branespace/surfaces/http/schemas/capability_invocations.py`
- Create: `branespace/surfaces/http/routes/capability_invocations.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Modify: `branespace/app/server/main.py`
- Create: `tests/test_http_capability_invocations.py`

- [ ] **Step 1: Write failing HTTP route tests**

Create `tests/test_http_capability_invocations.py` with these tests:

- `test_post_requires_authority_before_body_validation`: send `data="not-json"` with no `Authorization` header and no `Idempotency-Key`, assert `401`, no home/database is created, and the response body does not echo `"not-json"`.
- `test_post_rejects_body_spoofed_command_origin_and_idempotency_fields`: send valid authority and idempotency headers with a JSON body containing `command_origin` and `idempotency_key`, assert `422`, no provider response, and no idempotency row.
- `test_post_ready_first_attempt_invokes_and_returns_response_envelope`: activate repo-local provider and caller probes, send valid headers and body, assert `200`, `command_origin == "local.http"`, `result_state == "completed"`, `response_envelope.data["probe"] == "system.provider_probe"`, and no request payload appears in the response body.
- `test_post_duplicate_completed_returns_metadata_without_response_envelope`: repeat the same request with the same key, assert second status `200`, `result_state == "duplicate_completed"`, `response_envelope is None`, and one trace event.
- `test_post_same_key_different_payload_returns_conflict`: reuse the key with a changed payload, assert `409`, `result_state == "idempotency_conflict"`, and no second trace event.
- `test_post_missing_database_does_not_create_home_or_database`: call against an uninitialized home, assert `200`, `invocation_state == "unavailable"`, and `database_path(app_home).exists()` is false.
- `test_post_provider_failure_returns_bounded_diagnostics`: use the failing provider fixture, assert `200`, `invocation_state == "provider_failed"`, no `response_envelope`, and `"secret-token-123"` absent from the response text.
- `test_post_service_missing_returns_503`: construct `create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))` using the `StaticStatusService` pattern from `tests/test_http_status.py`, omit the command service, send valid headers, and assert `503`.

Use:

```python
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "request-1"}
```

Create apps through:

```python
create_server_app(
    app_home=app_home,
    plugin_source_roots=(plugin_source_root,),
    local_http_command_authority_token="local-secret",
)
```

- [ ] **Step 2: Run HTTP route tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocations
```

Expected: FAIL because route and schemas do not exist.

- [ ] **Step 3: Define HTTP command contract projections**

In `branespace/surfaces/http/contracts/capability_invocations.py`, define projection dataclasses matching the app-service result:

```python
@dataclass(frozen=True)
class CapabilityInvocationEnvelopeMetadataProjection:
    invocation_id: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_capability_name: str
    selected_risk_class: str


@dataclass(frozen=True)
class CapabilityInvocationResponseDataProjection:
    invocation_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class CapabilityInvocationCommandProjection:
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    invocation_state: str | None
    invocation_reason: str | None
    request_envelope: CapabilityInvocationEnvelopeMetadataProjection | None
    response_envelope: CapabilityInvocationResponseDataProjection | None
    trace_state: str | None
    trace_reason: str | None
    trace_event_id: str | None
    trace_event_sequence: int | None
```

Add protocol:

```python
class CapabilityInvocationCommand(Protocol):
    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None,
        payload: Mapping[str, Any],
    ) -> CapabilityInvocationCommandProjection:
        raise NotImplementedError
```

- [ ] **Step 4: Add app/server projection adapter**

In `branespace/app/server/capability_invocations.py`, define `AppCapabilityInvocationCommand`:

```python
class AppCapabilityInvocationCommand:
    def __init__(self, *, app_home: Path, plugin_source_roots: Iterable[str | Path]) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(plugin_source_roots)

    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None,
        payload: Mapping[str, Any],
    ) -> CapabilityInvocationCommandProjection:
        return capability_invocation_command_projection_from_result(
            invoke_capability_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                provider_id=provider_id,
                payload=payload,
                plugin_source_roots=self._plugin_source_roots,
            )
        )
```

Add pure mapping functions from app-service DTOs to projection DTOs.

- [ ] **Step 5: Register the command protocol in `HttpServices`**

In `branespace/surfaces/http/contracts/services.py`, import the protocol and add:

```python
    capability_invocation_command: CapabilityInvocationCommand | None = None
```

- [ ] **Step 6: Define strict request and bounded response schemas**

In `branespace/surfaces/http/schemas/capability_invocations.py`, use `ConfigDict(extra="forbid")` for the request model:

```python
class CapabilityInvocationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caller_plugin_id: str
    capability_name: str
    provider_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
```

Add response models for request envelope metadata, response envelope data, and command diagnostics. Do not include `authority_scope`, request `payload`, raw event payloads, permission grants, handler names, module names, source paths, tracebacks, locals, or secrets.

- [ ] **Step 7: Implement the thin route with authority before body parsing**

In `branespace/surfaces/http/routes/capability_invocations.py`, add:

```python
@router.post(
    "/capability-invocations",
    response_model=CapabilityInvocationResponse,
)
async def post_capability_invocation(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    verifier = services.local_http_command_authority_verifier
    command = services.capability_invocation_command
    if verifier is None or command is None:
        raise HTTPException(status_code=503, detail="Capability invocation command service was not configured.")

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed or authority.authority_scope is None:
        raise HTTPException(status_code=401, detail="Local HTTP command authority rejected.")

    key = require_unpadded_header("Idempotency-Key", idempotency_key)
    body = await parse_json_body(request)
    command_request = parse_capability_invocation_request(body)
    projection = command.invoke(
        authority_scope=authority.authority_scope,
        idempotency_key=key,
        caller_plugin_id=command_request.caller_plugin_id,
        capability_name=command_request.capability_name,
        provider_id=command_request.provider_id,
        payload=command_request.payload,
    )
    return JSONResponse(
        status_code=status_code_for_projection(projection),
        content=CapabilityInvocationResponse.from_projection(projection).model_dump(mode="json"),
    )
```

Use helper functions in the route file:

```python
def status_code_for_projection(projection: CapabilityInvocationCommandProjection) -> int:
    if projection.result_state == "idempotency_conflict":
        return 409
    if projection.result_state == "duplicate_in_progress":
        return 202
    return 200
```

Return `400` for malformed JSON and `422` for schema/header validation. Keep route imports limited to FastAPI, Pydantic validation errors, HTTP contracts, schemas, and `get_http_services`.

- [ ] **Step 8: Include the route in ASGI composition**

In `branespace/surfaces/http/application/asgi.py`, import and include:

```python
from branespace.surfaces.http.routes.capability_invocations import (
    router as capability_invocations_router,
)

app.include_router(capability_invocations_router)
```

- [ ] **Step 9: Wire server composition**

In `branespace/app/server/main.py`, import `AppCapabilityInvocationCommand` and add to `HttpServices`:

```python
capability_invocation_command=AppCapabilityInvocationCommand(
    app_home=app_home,
    plugin_source_roots=source_roots,
),
```

- [ ] **Step 10: Run HTTP route tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocations
```

Expected: OK.

- [ ] **Step 11: Commit Task 4**

Run:

```bash
git add \
  branespace/app/server/capability_invocations.py \
  branespace/surfaces/http/contracts/capability_invocations.py \
  branespace/surfaces/http/contracts/services.py \
  branespace/surfaces/http/schemas/capability_invocations.py \
  branespace/surfaces/http/routes/capability_invocations.py \
  branespace/surfaces/http/application/asgi.py \
  branespace/app/server/main.py \
  tests/test_http_capability_invocations.py
git commit -m "Expose local HTTP capability invocation command"
```

## Task 5: Update Architecture Guards And Existing HTTP Authority Expectations

**Files:**
- Modify: `tests/test_architecture.py`
- Modify: `tests/test_http_command_authority.py`

- [ ] **Step 1: Update the mutating-route guard**

Replace `test_http_surface_remains_read_only_until_command_policy_exists` with:

```python
    def test_http_surface_allows_only_capability_invocation_mutating_route(self) -> None:
        allowed = {
            ("routes/capability_invocations.py", "@router.post"),
        }
        offenders = []
        for path in (PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py"):
            relative = str(path.relative_to(PACKAGE_ROOT / "surfaces" / "http"))
            text = path.read_text(encoding="utf-8")
            for decorator in ("@router.post", "@router.put", "@router.patch", "@router.delete"):
                if decorator in text and (relative, decorator) not in allowed:
                    offenders.append(f"{relative} uses {decorator}")

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Add route thinness guard**

In `tests/test_architecture.py`, add:

```python
    def test_capability_invocation_http_route_remains_thin(self) -> None:
        route_path = PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocations.py"
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
            "branespace.kernel.services.commands",
            "branespace.app.services.plugin_runtime",
        )
        offenders = []
        for imported_name in imported_module_names(route_path):
            if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                offenders.append(f"{route_path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])
```

- [ ] **Step 3: Update HTTP authority server-composition test**

In `tests/test_http_command_authority.py`, update the final route-method assertions:

```python
        route_methods_by_path = {
            getattr(route, "path", ""): getattr(route, "methods", set())
            for route in app.routes
        }
        self.assertIn("POST", route_methods_by_path["/api/v1/capability-invocations"])
        for path, methods in route_methods_by_path.items():
            if path == "/api/v1/capability-invocations":
                continue
            self.assertNotIn("POST", methods)
            self.assertNotIn("PUT", methods)
            self.assertNotIn("PATCH", methods)
            self.assertNotIn("DELETE", methods)
```

- [ ] **Step 4: Run architecture and authority tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture tests.test_http_command_authority
```

Expected: OK.

- [ ] **Step 5: Commit Task 5**

Run:

```bash
git add tests/test_architecture.py tests/test_http_command_authority.py
git commit -m "Constrain local HTTP invocation route architecture"
```

## Task 6: Full Verification

**Files:**
- Verify all changed files.

- [ ] **Step 1: Run focused capability invocation suites**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocation_preflight \
  tests.test_capability_invocations \
  tests.test_capability_invocation_traces \
  tests.test_command_idempotency_sqlite \
  tests.test_local_http_capability_invocations \
  tests.test_http_capability_invocations \
  tests.test_http_command_authority \
  tests.test_architecture
```

Expected: OK.

- [ ] **Step 2: Run full unittest suite**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: OK.

- [ ] **Step 3: Run ruff lint**

Run:

```bash
.venv/bin/python -m ruff check .
```

Expected: no lint errors.

- [ ] **Step 4: Run ruff format check**

Run:

```bash
.venv/bin/python -m ruff format --check .
```

Expected: all files already formatted.

- [ ] **Step 5: Run diff whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 6: Confirm branch state after verification**

Run:

```bash
git status --short --branch
```

Expected: branch is clean. If verification forced code changes, repeat the focused command for the changed area, commit those concrete changed files, then run this status check again.

## Self-Review

- Spec coverage: The plan admits exactly one mutating route, verifies authority before body parsing, uses `Idempotency-Key`, keeps request body narrow, reserves idempotency before provider handler execution, returns duplicate metadata without response replay, records metadata-only traces with `local.http`, and updates architecture guards to allow only the ADR-041 route.
- Boundary coverage: HTTP routes stay under `surfaces/http`; SQLite access remains in `data_layer` and app-service wrappers; provider handler references remain in `app/services/capability_invocations`; app/server only wires adapters.
- Test coverage: The plan covers no-authority, invalid body, spoofed body fields, missing database, first attempt, duplicate in progress/completed/failed shape, conflict, provider failure, trace metadata, response bounding, and architecture constraints.
