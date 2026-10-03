from __future__ import annotations

import unittest

from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_SCHEMA_VERSION,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_INVOCATION_TERMINAL_STATES,
    ModelInvocationValidationError,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)


class ModelInvocationEventDomainTests(unittest.TestCase):
    def test_event_constants_are_stable(self) -> None:
        self.assertEqual(MODEL_INVOCATION_EVENT_SOURCE, "kernel.model.invocation")
        self.assertEqual(MODEL_INVOCATION_SCHEMA_VERSION, 1)
        self.assertEqual(MODEL_INVOCATION_STARTED_EVENT_TYPE, "kernel.model.invocation.started")
        self.assertEqual(MODEL_INVOCATION_COMPLETED_EVENT_TYPE, "kernel.model.invocation.completed")
        self.assertEqual(MODEL_INVOCATION_FAILED_EVENT_TYPE, "kernel.model.invocation.failed")
        self.assertEqual(
            MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            "kernel.model.invocation.response_invalid",
        )
        self.assertEqual(
            MODEL_INVOCATION_TERMINAL_STATES,
            frozenset(("completed", "failed", "response_invalid")),
        )

    def test_started_payload_round_trips_and_is_metadata_only(self) -> None:
        payload = started_payload()

        parsed = parse_model_invocation_started_payload(payload)

        self.assertEqual(parsed, payload)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["capability_name"], "model.infer")
        self.assertEqual(payload["request_schema_id"], "model.infer.request.v1")
        self.assertEqual(payload["response_schema_id"], "model.infer.response.v1")
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])

    def test_terminal_payload_round_trips_and_is_metadata_only(self) -> None:
        payload = terminal_payload("completed")

        parsed = parse_model_invocation_terminal_payload(payload)

        self.assertEqual(parsed, payload)
        self.assertEqual(payload["terminal_state"], "completed")
        self.assertEqual(payload["usage_summary"], {})
        self.assertEqual(payload["provider_trace_summary"], {})
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])

    def test_contextual_request_schema_round_trips_without_persisting_content(self) -> None:
        request_schema_id = "model.infer.request.contextual.v1"
        started = model_invocation_started_payload(
            **{**started_kwargs(), "request_schema_id": request_schema_id}
        )
        terminal = model_invocation_terminal_payload(
            **{
                **terminal_kwargs("completed"),
                "request_schema_id": request_schema_id,
            }
        )

        self.assertEqual(parse_model_invocation_started_payload(started), started)
        self.assertEqual(parse_model_invocation_terminal_payload(terminal), terminal)
        self.assertEqual(started["request_schema_id"], request_schema_id)
        self.assertEqual(terminal["request_schema_id"], request_schema_id)
        self.assertFalse(started["payload_persisted"])
        self.assertFalse(terminal["response_data_persisted"])

    def test_terminal_payload_rejects_unsupported_state(self) -> None:
        with self.assertRaises(ModelInvocationValidationError):
            terminal_payload("timed_out")

    def test_function_tool_metadata_requires_exact_request_response_and_scope_pair(self) -> None:
        pairs = (
            ("model.infer.request.tools.v1", "model.infer.tools.authority_scope.v1"),
            (
                "model.infer.request.contextual_tools.v1",
                "model.infer.contextual_tools.authority_scope.v1",
            ),
            (
                "model.infer.request.contextual_tools.v2",
                "model.infer.contextual_tools.authority_scope.v2",
            ),
            (
                "model.infer.request.contextual_tools.v3",
                "model.infer.contextual_tools.authority_scope.v3",
            ),
        )
        for request, scope in pairs:
            selected = {
                "request_schema_id": request,
                "response_schema_id": "model.infer.response.tools.v1",
                "authority_scope_schema_id": scope,
            }
            for builder, parser, base in (
                (
                    model_invocation_started_payload,
                    parse_model_invocation_started_payload,
                    started_kwargs(),
                ),
                (
                    model_invocation_terminal_payload,
                    parse_model_invocation_terminal_payload,
                    terminal_kwargs("completed"),
                ),
            ):
                with self.subTest(request=request, builder=builder.__name__):
                    payload = builder(**(base | selected))
                    self.assertEqual(parser(payload), payload)
                    self.assertEqual(set(payload), set(builder(**base)))
                    self.assertIs(payload["payload_persisted"], False)
                    self.assertIs(payload["response_data_persisted"], False)
                    for rejected in (
                        selected | {"response_schema_id": "model.infer.response.v1"},
                        selected | {"authority_scope_schema_id": "model.infer.authority_scope.v1"},
                        *(
                            selected | {"authority_scope_schema_id": other}
                            for _, other in pairs
                            if other != scope
                        ),
                        selected | {"request_schema_id": "model.infer.request.v1"},
                    ):
                        with self.assertRaises(ModelInvocationValidationError):
                            builder(**(base | rejected))

    def test_unified_model_event_requires_v4_scope_and_v2_response(self) -> None:
        selected = {
            "request_schema_id": "model.infer.request.contextual_tools.v4",
            "response_schema_id": "model.infer.response.tools.v2",
            "authority_scope_schema_id": "model.infer.contextual_tools.authority_scope.v4",
        }
        for builder, parser, base in (
            (
                model_invocation_started_payload,
                parse_model_invocation_started_payload,
                started_kwargs(),
            ),
            (
                model_invocation_terminal_payload,
                parse_model_invocation_terminal_payload,
                terminal_kwargs("completed"),
            ),
        ):
            with self.subTest(builder=builder.__name__):
                payload = builder(**(base | selected))
                self.assertEqual(parser(payload), payload)
                self.assertEqual(set(payload), set(builder(**base)))
                for changed in (
                    {"response_schema_id": "model.infer.response.tools.v1"},
                    {
                        "authority_scope_schema_id": "model.infer.contextual_tools.authority_scope.v3"
                    },
                    {"request_schema_id": "model.infer.request.contextual_tools.v3"},
                    {"request_schema_id": "model.infer.request.contextual_tools.v5"},
                ):
                    with self.assertRaises(ModelInvocationValidationError):
                        builder(**(base | selected | changed))

    def test_allows_colon_model_ids_and_sha256_authority_digest(self) -> None:
        payload = model_invocation_started_payload(
            **{**started_kwargs(), "selected_model_id": "qwen3:8b"}
        )

        self.assertEqual(payload["selected_model_id"], "qwen3:8b")
        self.assertEqual(payload["authority_scope_digest"], "sha256:" + ("a" * 64))

    def test_rejects_invalid_authority_scope_digest(self) -> None:
        for digest in (
            "sha256:" + ("A" * 64),
            "sha256:" + ("a" * 63),
            "md5:" + ("a" * 32),
        ):
            with (
                self.subTest(digest=digest),
                self.assertRaises(ModelInvocationValidationError),
            ):
                model_invocation_started_payload(
                    **{**started_kwargs(), "authority_scope_digest": digest}
                )

    def test_builders_reject_wrong_capability_and_schema_contracts(self) -> None:
        for override in (
            {"capability_name": "model.embed"},
            {"request_schema_id": "model.infer.request.v2"},
            {"response_schema_id": "model.infer.response.v2"},
        ):
            with (
                self.subTest(builder="started", override=override),
                self.assertRaises(ModelInvocationValidationError),
            ):
                model_invocation_started_payload(**{**started_kwargs(), **override})
            with (
                self.subTest(builder="terminal", override=override),
                self.assertRaises(ModelInvocationValidationError),
            ):
                model_invocation_terminal_payload(**{**terminal_kwargs("completed"), **override})

    def test_builders_reject_secret_shaped_allowed_string_fields(self) -> None:
        for value in (
            "sk-live-not-for-ledger",
            "os:conn_0123456789abcdef0123456789abcdef.api_key",
            "env:OPENAI_API_KEY",
            "dotenv:BRANESPACE_DOTENV_SECRET",
            "os:shared.openai",
            "local:openai-api-key",
        ):
            with (
                self.subTest(builder="started", value=value),
                self.assertRaises(ModelInvocationValidationError),
            ):
                model_invocation_started_payload(
                    **{**started_kwargs(), "selected_provider_id": value}
                )
            with (
                self.subTest(builder="terminal", value=value),
                self.assertRaises(ModelInvocationValidationError),
            ):
                model_invocation_terminal_payload(
                    **{**terminal_kwargs("completed"), "provider_error_reason": value}
                )

    def test_terminal_payload_rejects_free_form_reason_and_error_text(self) -> None:
        for field_name in (
            "terminal_reason",
            "provider_error_type",
            "provider_error_reason",
            "response_error",
        ):
            for value in (
                "raw provider response: hello user",
                "prompt was hello",
                "secret output text",
            ):
                with (
                    self.subTest(field_name=field_name, value=value),
                    self.assertRaises(ModelInvocationValidationError),
                ):
                    model_invocation_terminal_payload(
                        **{**terminal_kwargs("failed"), field_name: value}
                    )

    def test_terminal_provider_failure_code_builder_is_closed_and_legacy_parser_normalizes(
        self,
    ) -> None:
        canonical = dict(
            model_invocation_terminal_payload(
                **{
                    **terminal_kwargs("failed"),
                    "terminal_reason": "model_provider_failed",
                    "provider_error_type": "provider_error",
                    "provider_error_reason": "provider_failed",
                }
            )
        )
        legacy = dict(canonical)
        legacy["provider_error_reason"] = "model_provider_failed"

        parsed = parse_model_invocation_terminal_payload(legacy)

        self.assertEqual(parsed["provider_error_reason"], "provider_failed")
        self.assertEqual(legacy["provider_error_reason"], "model_provider_failed")

        class StringSubclass(str):
            pass

        for invalid in (
            "model_provider_failed",
            "provider handler raised an exception.",
            "custom_failure",
            StringSubclass("timeout"),
            503,
        ):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(ModelInvocationValidationError),
            ):
                model_invocation_terminal_payload(
                    **{
                        **terminal_kwargs("failed"),
                        "provider_error_reason": invalid,
                    }
                )

    def test_parsers_reject_unknown_content_or_secret_reference_fields(self) -> None:
        for extra in (
            {"prompt": "hello"},
            {"input": [{"type": "text", "text": "hello"}]},
            {"output": [{"type": "text", "text": "hello"}]},
            {"secret_ref": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
        ):
            with (
                self.subTest(parser="started", extra=extra),
                self.assertRaises(ModelInvocationValidationError),
            ):
                parse_model_invocation_started_payload(started_payload() | extra)
            with (
                self.subTest(parser="terminal", extra=extra),
                self.assertRaises(ModelInvocationValidationError),
            ):
                parse_model_invocation_terminal_payload(terminal_payload("completed") | extra)

    def test_parsers_reject_persistence_flags(self) -> None:
        with self.assertRaises(ModelInvocationValidationError):
            parse_model_invocation_started_payload(started_payload() | {"payload_persisted": True})
        with self.assertRaises(ModelInvocationValidationError):
            parse_model_invocation_started_payload(
                started_payload() | {"response_data_persisted": True}
            )
        with self.assertRaises(ModelInvocationValidationError):
            parse_model_invocation_terminal_payload(
                terminal_payload("completed") | {"payload_persisted": True}
            )
        with self.assertRaises(ModelInvocationValidationError):
            parse_model_invocation_terminal_payload(
                terminal_payload("completed") | {"response_data_persisted": True}
            )

    def test_parsers_reject_non_mapping_inputs_with_domain_error(self) -> None:
        for parser in (
            parse_model_invocation_started_payload,
            parse_model_invocation_terminal_payload,
        ):
            with (
                self.subTest(parser=parser.__name__, payload=123),
                self.assertRaises(ModelInvocationValidationError),
            ):
                parser(123)

    def test_builders_reject_persistence_flags_and_non_empty_summaries(self) -> None:
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_started_payload(**{**started_kwargs(), "payload_persisted": True})
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_terminal_payload(
                **{**terminal_kwargs("completed"), "response_data_persisted": True}
            )
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_terminal_payload(
                **{**terminal_kwargs("completed"), "usage_summary": {"tokens": 1}}
            )
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_terminal_payload(
                **{
                    **terminal_kwargs("completed"),
                    "provider_trace_summary": {"provider_request_id": "req-1"},
                }
            )


def started_kwargs() -> dict[str, object]:
    return {
        "invocation_id": "11111111-1111-4111-8111-111111111111",
        "command_name": "capability.invoke",
        "command_origin": "local_cli",
        "caller_plugin_id": "ai.branespace.test.caller",
        "capability_name": "model.infer",
        "selected_provider_id": "ai.branespace.test.provider.default",
        "selected_provider_plugin_id": "ai.branespace.test.provider",
        "selected_model_id": "deterministic.echo",
        "request_schema_id": "model.infer.request.v1",
        "response_schema_id": "model.infer.response.v1",
        "provider_class": "deterministic_test",
        "data_egress_class": "none",
        "connection_type_id": None,
        "authority_scope_schema_id": "model.infer.authority_scope.v1",
        "authority_scope_digest": "sha256:" + ("a" * 64),
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def terminal_kwargs(terminal_state: str) -> dict[str, object]:
    return {
        "invocation_id": "11111111-1111-4111-8111-111111111111",
        "caller_plugin_id": "ai.branespace.test.caller",
        "capability_name": "model.infer",
        "selected_provider_id": "ai.branespace.test.provider.default",
        "selected_provider_plugin_id": "ai.branespace.test.provider",
        "selected_model_id": "deterministic.echo",
        "request_schema_id": "model.infer.request.v1",
        "response_schema_id": "model.infer.response.v1",
        "provider_class": "deterministic_test",
        "data_egress_class": "none",
        "connection_type_id": None,
        "authority_scope_schema_id": "model.infer.authority_scope.v1",
        "authority_scope_digest": "sha256:" + ("a" * 64),
        "terminal_state": terminal_state,
        "terminal_reason": terminal_state,
        "provider_error_type": None,
        "provider_error_reason": None,
        "response_error": None,
        "usage_summary": {},
        "provider_trace_summary": {},
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def started_payload() -> dict[str, object]:
    return dict(model_invocation_started_payload(**started_kwargs()))


def terminal_payload(terminal_state: str) -> dict[str, object]:
    return dict(model_invocation_terminal_payload(**terminal_kwargs(terminal_state)))
