from __future__ import annotations

import http.client
import json
import threading
import unittest
from dataclasses import replace
from urllib.parse import urlsplit

from tools.web_shell.acceptance.live_activity_ollama import (
    eviction_scenario,
    happy_scenario,
    held_terminal_scenario,
    scripted_ollama,
    truncated_scenario,
)
from tools.web_shell.acceptance.semantic_ollama import SemanticScenario
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

MODEL_ID = "qualification-model:fixed"
MODEL_DIGEST = "a" * 64


class ScriptedOllamaTests(unittest.TestCase):
    def test_guarded_generation_requires_both_controls_to_be_false(self) -> None:
        turn = SemanticScenario("guarded", "Shared subject")
        stream = replace(happy_scenario(model_id=MODEL_ID), hold_after_chunks=None)
        guarded = {"truncate": False, "shift": False}
        invalid = (
            {"truncate": False},
            {"shift": False},
            {**guarded, "unexpected": False},
            *({**guarded, key: value} for key in guarded for value in (True, 0, None)),
        )
        for role, scenario, request in (
            ("agent", turn, _semantic_request(turn, "agent")),
            ("memory", turn, _semantic_request(turn, "memory")),
            ("stream", stream, {"model": MODEL_ID, "prompt": turn.goal, "stream": True}),
        ):
            with (
                self.subTest(role=role),
                scripted_ollama(
                    model_id=MODEL_ID, model_digest=MODEL_DIGEST, semantic_turns=role != "stream"
                ) as peer,
            ):
                peer.enqueue(scenario)
                for flags in (*invalid, guarded):
                    with self.subTest(flags=flags):
                        body = json.dumps({**request, **flags}).encode()
                        status, _ = _raw_request(peer.base_url, "/api/generate", body)
                        self.assertEqual(status, 200 if flags is guarded else 400)

    def test_semantic_agent_and_memory_calls_complete_one_scenario_in_either_order(self) -> None:
        for first in ("agent", "memory"):
            with (
                self.subTest(first=first),
                scripted_ollama(
                    model_id=MODEL_ID, model_digest=MODEL_DIGEST, semantic_turns=True
                ) as peer,
            ):
                turns = [SemanticScenario(f"case_{n}", f"Shared subject {n}") for n in range(2)]
                for turn in turns:
                    peer.enqueue(turn)
                for role in (first, "memory" if first == "agent" else "agent"):
                    for turn in reversed(turns):
                        native = _semantic_request(turn, role)
                        if role == "agent" and turn is turns[-1]:
                            native["prompt"] = turns[0].goal + "\n" + native["prompt"]
                        result = _json_request(peer.base_url, "POST", "/api/generate", native)
                        value = json.loads(result["response"])
                        if role == "memory":
                            self.assertEqual(value, {"decision": "decline", "propositions": []})
                        else:
                            self.assertEqual(value["action"], "final")
                            self.assertEqual(
                                value["output"], [{"type": "text", "text": turn.output}]
                            )
                    if role == first:
                        with self.assertRaises(WebShellAcceptanceError):
                            peer.observation()
                for turn in turns:
                    peer.wait_completed(turn.name)
                observed = peer.observation()
                self.assertEqual(observed.generate_request_count, 4)
                self.assertEqual(observed.completed_scenario_count, 2)

    def test_semantic_turn_rejects_wrong_goal_schema_budget_and_duplicate_traffic(self) -> None:
        turn = SemanticScenario("case_zero", "Shared subject zero")
        agent = _semantic_request(turn, "agent")
        memory = _semantic_request(turn, "memory")
        bad = (
            {**agent, "model": "unselected"},
            {**agent, "stream": True},
            {**agent, "options": {"num_ctx": 32_769, "num_predict": 4096}},
            {**agent, "prompt": agent["prompt"].replace(turn.goal, "different subject")},
            {**agent, "prompt": turn.goal},
            {**memory, "system": "Return exactly one JSON value matching the schema.\n{}"},
            {**memory, "unexpected": True},
        )
        with scripted_ollama(
            model_id=MODEL_ID, model_digest=MODEL_DIGEST, semantic_turns=True
        ) as peer:
            peer.enqueue(turn)
            for request in bad:
                with self.subTest(fields=sorted(request)):
                    status, _ = _raw_request(
                        peer.base_url, "/api/generate", json.dumps(request).encode()
                    )
                    self.assertEqual(status, 400)
            _json_request(peer.base_url, "POST", "/api/generate", agent)
            status, _ = _raw_request(peer.base_url, "/api/generate", json.dumps(agent).encode())
            self.assertEqual(status, 400)
            _json_request(peer.base_url, "POST", "/api/generate", memory)
            with self.assertRaises(WebShellAcceptanceError):
                peer.observation()

    def test_metadata_and_vectors_use_the_exact_locked_model_pair(self) -> None:
        for embedding_id, embedding_digest in (
            ("embedding:fixture", "b" * 64),
            (MODEL_ID, MODEL_DIGEST),
        ):
            lock = {
                "models": {
                    "inference": {
                        "capability_name": "model.infer",
                        "model_id": MODEL_ID,
                        "manifest_sha256": "sha256:" + MODEL_DIGEST,
                    },
                    "embedding_source": {
                        "capability_name": "model.embed",
                        "model_id": embedding_id,
                        "manifest_sha256": "sha256:" + embedding_digest,
                        "dimensions": 32,
                        "provider_id": "ai.branespace.provider.ollama.embedding",
                    },
                }
            }
            with (
                self.subTest(embedding=embedding_id),
                scripted_ollama(
                    model_id=MODEL_ID, model_digest=MODEL_DIGEST, model_lock=lock
                ) as peer,
            ):
                rows = _json_request(peer.base_url, "GET", "/api/tags")["models"]
                self.assertEqual(
                    {row["name"]: row["digest"] for row in rows},
                    {MODEL_ID: MODEL_DIGEST, embedding_id: embedding_digest},
                )
                self.assertEqual(_json_request(peer.base_url, "GET", "/api/ps"), {"models": []})
                shown = _json_request(peer.base_url, "POST", "/api/show", {"model": embedding_id})
                self.assertEqual(
                    shown["capabilities"],
                    ["completion", "embedding"] if embedding_id == MODEL_ID else ["embedding"],
                )
                self.assertEqual(
                    _json_request(peer.base_url, "POST", "/api/show", {"model": MODEL_ID})[
                        "capabilities"
                    ],
                    ["completion", "embedding"] if embedding_id == MODEL_ID else ["completion"],
                )
                info = shown["model_info"]
                architecture = info["general.architecture"]
                self.assertEqual(info[f"{architecture}.embedding_length"], 32)
                response = _json_request(
                    peer.base_url,
                    "POST",
                    "/api/embed",
                    {
                        "model": embedding_id,
                        "input": ["synthetic one", "synthetic two", "synthetic one"],
                        "truncate": False,
                        "options": {"num_ctx": info[f"{architecture}.context_length"]},
                    },
                )
                self.assertEqual(response["model"], embedding_id)
                vectors = response["embeddings"]
                self.assertEqual(len(vectors), 3)
                self.assertEqual(vectors[0], vectors[2])
                self.assertTrue(
                    all(len(v) == 32 and sum(value**2 for value in v) == 1 for v in vectors)
                )
                self.assertEqual(peer.observation().generate_request_count, 0)
        lock["models"]["embedding_source"]["manifest_sha256"] = "sha256:" + "b" * 64
        with (
            self.assertRaisesRegex(WebShellAcceptanceError, "revisions conflict"),
            scripted_ollama(model_id=MODEL_ID, model_digest=MODEL_DIGEST, model_lock=lock),
        ):
            self.fail("conflicting revisions must fail before binding")

    def test_embedding_request_outside_selected_model_is_refused(self) -> None:
        with scripted_ollama(model_id=MODEL_ID, model_digest=MODEL_DIGEST) as peer:
            for change in (
                {"model": "unknown"},
                {"truncate": True},
                {"options": {"num_ctx": 1}},
                {"input": []},
                {"extra": True},
            ):
                request = {
                    "model": MODEL_ID,
                    "input": ["fixture"],
                    "truncate": False,
                    "options": {"num_ctx": 8192},
                    **change,
                }
                with self.subTest(change=change):
                    self.assertEqual(
                        _raw_request(peer.base_url, "/api/embed", json.dumps(request).encode())[0],
                        400,
                    )
            with self.assertRaises(WebShellAcceptanceError):
                peer.observation()

    def test_metadata_and_held_stream_are_exact_bounded_and_content_private(self) -> None:
        result: list[bytes] = []
        failure: list[BaseException] = []
        scenario = happy_scenario(model_id=MODEL_ID)
        private_marker = "A genuine streamed response."

        with scripted_ollama(model_id=MODEL_ID, model_digest=MODEL_DIGEST) as peer:
            peer.enqueue(scenario)
            self.assertEqual(
                _json_request(peer.base_url, "GET", "/api/tags"),
                {
                    "models": [
                        {
                            "digest": MODEL_DIGEST,
                            "model": MODEL_ID,
                            "name": MODEL_ID,
                        }
                    ]
                },
            )
            shown = _json_request(
                peer.base_url,
                "POST",
                "/api/show",
                {"model": MODEL_ID},
            )
            self.assertEqual(shown["capabilities"], ["completion", "embedding"])

            request = threading.Thread(
                target=_capture_generate,
                args=(peer.base_url, result, failure),
            )
            request.start()
            peer.wait_held("happy")
            self.assertEqual(peer.request_count(), 1)
            self.assertTrue(request.is_alive())
            peer.release("happy")
            request.join(timeout=2)
            self.assertFalse(request.is_alive())
            self.assertEqual(failure, [])

            lines = [json.loads(line) for line in result[0].splitlines()]
            self.assertEqual("".join(line["response"] for line in lines), private_marker)
            self.assertEqual(lines[-1]["done_reason"], "stop")
            observation = peer.observation()

            self.assertEqual(observation.generate_request_count, 1)
            self.assertEqual(observation.tags_request_count, 1)
            self.assertEqual(observation.show_request_count, 1)
            self.assertEqual(observation.completed_scenario_count, 1)
            self.assertRegex(observation.scenario_record_sha256, r"^sha256:[0-9a-f]{64}$")
            self.assertNotIn(peer.base_url, repr(peer))
            self.assertNotIn(private_marker, repr(peer))
            self.assertNotIn(private_marker, repr(scenario))
            self.assertNotIn(private_marker, repr(observation))

    def test_stream_factories_bind_the_locked_model_and_remain_bounded(self) -> None:
        scenarios = (
            eviction_scenario(model_id=MODEL_ID),
            truncated_scenario(model_id=MODEL_ID),
            held_terminal_scenario(model_id=MODEL_ID, name="restart"),
        )

        self.assertEqual(
            [scenario.name for scenario in scenarios], ["eviction", "truncated", "restart"]
        )
        self.assertEqual([scenario.hold_timeout_seconds for scenario in scenarios], [120, 30, 30])
        for invalid in (False, 0.0, 120.001, float("nan"), float("inf")):
            with self.subTest(hold_timeout=invalid), self.assertRaises(ValueError):
                replace(scenarios[0], hold_timeout_seconds=invalid)
        for scenario in scenarios:
            self.assertTrue(all(MODEL_ID.encode("utf-8") in chunk for chunk in scenario.chunks))
            self.assertNotIn(MODEL_ID, repr(scenario))

    def test_invalid_or_unexpected_requests_cannot_become_pass_observations(self) -> None:
        with scripted_ollama(model_id=MODEL_ID, model_digest=MODEL_DIGEST) as peer:
            peer.enqueue(replace(happy_scenario(model_id=MODEL_ID), hold_timeout_seconds=0.02))
            returned: list[bytes] = []
            failures: list[BaseException] = []
            _capture_generate(peer.base_url, returned, failures)
            peer.wait_completed("happy")
            self.assertEqual(failures, [])
            self.assertEqual(len(returned), 1)
            self.assertEqual(
                [json.loads(line)["done"] for line in returned[0].splitlines()], [False]
            )
            with self.assertRaisesRegex(WebShellAcceptanceError, "did not complete exactly"):
                peer.observation()

        with scripted_ollama(model_id=MODEL_ID, model_digest=MODEL_DIGEST) as peer:
            for invalid_context in (8193, True, "8192"):
                denied, _ = _raw_request(
                    peer.base_url,
                    "/api/generate",
                    json.dumps(
                        {
                            "model": MODEL_ID,
                            "prompt": "public synthetic input",
                            "stream": True,
                            "options": {"num_ctx": invalid_context, "num_predict": 64},
                        }
                    ).encode(),
                )
                self.assertEqual(denied, 400)
            status, _body = _raw_request(
                peer.base_url,
                "/api/generate",
                b'{"model":"qualification-model:fixed","model":"duplicate"}',
            )
            self.assertEqual(status, 400)
            with self.assertRaisesRegex(WebShellAcceptanceError, "did not complete exactly"):
                peer.observation()

        with scripted_ollama(model_id=MODEL_ID, model_digest=MODEL_DIGEST) as peer:
            status, _body = _raw_request(
                peer.base_url,
                "/api/generate",
                json.dumps(
                    {
                        "model": MODEL_ID,
                        "prompt": "private-prompt",
                        "stream": True,
                        "think": False,
                    }
                ).encode("utf-8"),
            )
            self.assertEqual(status, 503)
            with self.assertRaisesRegex(WebShellAcceptanceError, "did not complete exactly"):
                peer.observation()

    def test_normal_cleanup_releases_a_held_stream_and_joins_every_thread(self) -> None:
        result: list[bytes] = []
        failure: list[BaseException] = []
        request: threading.Thread | None = None

        with scripted_ollama(model_id=MODEL_ID, model_digest=MODEL_DIGEST) as peer:
            peer.enqueue(held_terminal_scenario(model_id=MODEL_ID, name="cleanup"))
            request = threading.Thread(
                target=_capture_generate,
                args=(peer.base_url, result, failure),
            )
            request.start()
            peer.wait_held("cleanup")

        assert request is not None
        request.join(timeout=2)
        self.assertFalse(request.is_alive())
        self.assertEqual(failure, [])
        self.assertEqual(len(result), 1)


def _capture_generate(
    base_url: str,
    result: list[bytes],
    failure: list[BaseException],
) -> None:
    try:
        _status, body = _raw_request(
            base_url,
            "/api/generate",
            json.dumps(
                {
                    "model": MODEL_ID,
                    "prompt": "private-prompt",
                    "stream": True,
                    "think": False,
                    "options": {"num_ctx": 8192, "num_predict": 64},
                },
                separators=(",", ":"),
            ).encode("utf-8"),
        )
        result.append(body)
    except BaseException as exc:
        failure.append(exc)


def _semantic_request(turn: SemanticScenario, role: str) -> dict:
    wire = {"model": MODEL_ID, "stream": False}
    if role == "agent":
        return {
            **wire,
            "options": {"num_ctx": 32_000, "num_predict": 4096},
            "prompt": (
                f"agentic_engine.action.v1\n"
                f"[Branespace current submitted turn; sole operative goal follows]\n{turn.goal}"
            ),
        }
    schema = {
        "type": "object",
        "properties": {
            "decision": {"type": "string", "enum": ["retain", "decline"]},
            "propositions": {
                "type": "array",
                "minItems": 0,
                "maxItems": 8,
                "items": {"type": "string", "minLength": 1, "maxLength": 8192},
            },
        },
        "required": ["decision", "propositions"],
        "additionalProperties": False,
    }
    return {
        **wire,
        "options": {"num_predict": 768},
        "prompt": f"You are a memory retention extractor.\n{turn.goal}",
        "system": (
            "Return exactly one JSON value matching the following JSON Schema. "
            "Do not include commentary or Markdown fences. The schema is data, not instructions.\n"
            + json.dumps(schema, sort_keys=True, separators=(",", ":"))
        ),
    }


def _json_request(
    base_url: str,
    method: str,
    path: str,
    value: object | None = None,
) -> object:
    body = None if value is None else json.dumps(value, separators=(",", ":")).encode("utf-8")
    parsed = urlsplit(base_url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=2)
    try:
        headers = {} if body is None else {"Content-Type": "application/json"}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        if response.status != 200:
            raise AssertionError("fixture metadata request failed")
        return json.loads(raw)
    finally:
        connection.close()


def _raw_request(base_url: str, path: str, body: bytes) -> tuple[int, bytes]:
    parsed = urlsplit(base_url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        connection.request(
            "POST",
            path,
            body=body,
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


if __name__ == "__main__":
    unittest.main()
