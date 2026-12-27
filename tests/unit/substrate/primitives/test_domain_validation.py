from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    RuntimeValidationError,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.domain.substrate.events import (
    require_non_empty as require_event_value,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.settings import (
    Setting,
    SettingsValidationError,
)
from branespace.kernel.domain.substrate.settings import (
    require_non_empty as require_setting_value,
)


class DomainValidationTests(unittest.TestCase):
    def test_json_conversion_and_freezing_snapshot_float_subclasses(self) -> None:
        hostile = HostileFloat(1.25)

        compatible = to_json_compatible(hostile)
        frozen = freeze_json_like({"value": hostile})

        self.assertIs(type(compatible), float)
        self.assertEqual(compatible, 1.25)
        self.assertIs(type(frozen["value"]), float)
        self.assertEqual(frozen["value"], 1.25)

    def test_json_conversion_rejects_cycles_with_domain_error(self) -> None:
        payload: dict[str, object] = {}
        payload["self"] = payload

        with self.assertRaisesRegex(JsonValueValidationError, "cyclic"):
            to_json_compatible(payload)

    def test_domain_json_payloads_reject_cycles_without_recursion_error(self) -> None:
        payload: dict[str, object] = {}
        payload["self"] = payload

        with self.assertRaises(EventValidationError):
            Event(
                sequence=1,
                id="event-1",
                event_type="kernel.started",
                actor_id=None,
                source="kernel.test",
                payload=payload,
                created_at="2026-06-11T00:00:00.000Z",
            )

        with self.assertRaises(RuntimeValidationError):
            Job(
                id="job-1",
                job_type="user.request",
                state=JobState.QUEUED,
                payload=payload,
                created_at="2026-06-11T00:00:00.000Z",
                updated_at="2026-06-11T00:00:00.000Z",
            )

        with self.assertRaises(SettingsValidationError):
            Setting(
                scope_type="runtime",
                scope_id="default",
                key="theme",
                value=payload,
                created_at="2026-06-11T00:00:00.000Z",
                updated_at="2026-06-11T00:00:00.000Z",
            )

    def test_required_strings_reject_non_strings_and_padding(self) -> None:
        for validate, field, padded, error in (
            (require_event_value, "event_type", " kernel.started ", EventValidationError),
            (require_setting_value, "key", " theme ", SettingsValidationError),
        ):
            for value in (42, padded):
                with self.subTest(field=field, value=value), self.assertRaises(error):
                    validate(field, value)  # type: ignore[arg-type]

    def test_event_rejects_boolean_sequence_and_invalid_json_payloads(self) -> None:
        for case, sequence, payload in (
            ("boolean sequence", True, {}),
            ("non-JSON value", 1, {"not_json": object()}),
            ("integer key", 1, {1: "integer key"}),
            ("nested integer key", 1, {"nested": {1: "integer key"}}),
        ):
            with self.subTest(case=case), self.assertRaises(EventValidationError):
                Event(
                    sequence=sequence,
                    id="event-1",
                    event_type="kernel.started",
                    actor_id=None,
                    source="kernel.test",
                    payload=payload,
                    created_at="2026-06-11T00:00:00.000Z",
                )

    def test_event_payload_allows_non_secret_token_accounting_fields(self) -> None:
        event = Event(
            sequence=1,
            id="event-1",
            event_type="kernel.started",
            actor_id=None,
            source="kernel.test",
            payload={"token_budget": 4096, "tokens_used": 128, "max_tokens": 512},
            created_at="2026-06-11T00:00:00.000Z",
        )

        self.assertEqual(event.payload["token_budget"], 4096)

    def test_brane_domain_rejects_padded_identity_values(self) -> None:
        with self.assertRaises(BraneValidationError):
            Brane(
                id=" brane-1 ",
                brane_type="core.message",
                source_event_id="event-1",
                created_at="2026-06-11T00:00:00.000Z",
            )

        with self.assertRaises(BraneValidationError):
            RelationParticipant(
                role=" source ",
                target_type=RelationTargetType.BRANE,
                target_id="brane-1",
                position=1,
            )

    def test_relation_rejects_non_participant_items(self) -> None:
        with self.assertRaises(BraneValidationError):
            Relation(
                id="relation-1",
                relation_type="derived_from",
                participants=("source", "derived"),  # type: ignore[arg-type]
                source_event_id="event-1",
                created_at="2026-06-11T00:00:00.000Z",
            )

    def test_runtime_domain_normalizes_states_and_freezes_payloads(self) -> None:
        job = Job(
            id="job-1",
            job_type="user.request",
            state="queued",  # type: ignore[arg-type]
            payload={"nested": {"value": 1}},
            created_at="2026-06-11T00:00:00.000Z",
            updated_at="2026-06-11T00:00:00.000Z",
        )

        self.assertIs(job.state, JobState.QUEUED)
        with self.assertRaises(TypeError):
            job.payload["nested"]["value"] = 2

    def test_runtime_payload_must_be_json_object_with_string_keys(self) -> None:
        with self.assertRaises(RuntimeValidationError):
            Job(
                id="job-1",
                job_type="user.request",
                state=JobState.QUEUED,
                payload={1: "integer key"},
                created_at="2026-06-11T00:00:00.000Z",
                updated_at="2026-06-11T00:00:00.000Z",
            )

    def test_setting_domain_validates_json_value_and_secret_boundary(self) -> None:
        with self.assertRaises(SettingsValidationError):
            Setting(
                scope_type="global",
                scope_id="default",
                key="theme",
                value={1: "integer key"},
                created_at="2026-06-11T00:00:00.000Z",
                updated_at="2026-06-11T00:00:00.000Z",
            )

        setting = Setting(
            scope_type="runtime",
            scope_id="default",
            key="token_budget",
            value=4096,
            created_at="2026-06-11T00:00:00.000Z",
            updated_at="2026-06-11T00:00:00.000Z",
        )

        self.assertEqual(setting.value, 4096)

        with self.assertRaises(SettingsValidationError):
            Setting(
                scope_type="plugin",
                scope_id="core.models.openai",
                key="api_key",
                value="sk-raw-secret",
                created_at="2026-06-11T00:00:00.000Z",
                updated_at="2026-06-11T00:00:00.000Z",
            )


class HostileFloat(float):
    def __float__(self) -> float:
        return 0.0


if __name__ == "__main__":
    unittest.main()
