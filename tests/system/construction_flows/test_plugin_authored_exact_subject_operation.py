from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from branespace.app.services.construction_flows import (
    exact_subject_codec as exact_subject_codec_module,
)
from branespace.app.services.construction_flows import (
    exact_subject_evidence as exact_subject_evidence_module,
)
from branespace.app.services.construction_flows import (
    exact_subject_operation as exact_subject_operation_module,
)
from branespace.app.services.construction_flows.exact_subject_codec import (
    ExactConstructionSubjectCanonicalizationError,
    ExactConstructionSubjectCodec,
)
from branespace.app.services.construction_flows.exact_subject_operation import (
    EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID,
    construct_exact_subject,
)
from branespace.app.services.construction_flows.exact_subjects import (
    ExactConstructionSubjectDisposition,
    ExactConstructionSubjectRequest,
)
from branespace.app.services.extensions.runtime.loading import queries as plugin_runtime_queries
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionWithholdReason,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.extensions.construction_operator_runtime import (
    EXTERNAL_METADATA_PROVIDER_ID,
    FRONTEND_PLUGIN_ID,
    GEOMETRY_PROVIDER_ID,
    GEOMETRY_RESPONSE_SCHEMA_ID,
    METADATA_PROVIDER_ID,
    METADATA_RESPONSE_SCHEMA_ID,
    build_plugin_authored_construction_runtime,
    construction_operator_call_count,
)
from tests.support.substrate.home import durable_snapshot
from tests.system.construction_flows.plugin_authored_exact_subject_support import (
    _adversarial_handler_call_count,
    _after_next_decode,
    _drift_artifact_after_stage_admission,
    _drift_handler_after_stage_admission,
    _drift_handler_closure_after_stage_admission,
    _drift_runtime_generation_after_stage_admission,
    _drift_scope_registry_after_stage_admission,
    _drift_sidecar_after_operator_success,
    _drift_sidecar_after_stage_admission,
    _drift_source_manifest_after_stage_admission,
    _failing_metadata_handler,
    _geometry_contract,
    _geometry_request,
    _invalid_metadata_handler,
    _keyboard_interrupt_metadata_handler,
    _memory_error_metadata_handler,
    _metadata_contract,
    _metadata_request,
    _replace_runtime_artifact_snapshot_content,
    _replace_runtime_handler,
    _reset_adversarial_handler_calls,
    _system_exit_metadata_handler,
)


class PluginAuthoredExactSubjectOperationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        try:
            self.fixture = build_plugin_authored_construction_runtime(
                Path(self._temporary_directory.name)
            )
        except BaseException:
            self._temporary_directory.cleanup()
            raise

    def tearDown(self) -> None:
        try:
            asyncio.run(self.fixture.mounted_runtime.stop())
        finally:
            self._temporary_directory.cleanup()

    def test_explicit_repeated_metadata_operator_runs_at_both_ordinals(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        metadata_calls = construction_operator_call_count(
            self.fixture,
            METADATA_PROVIDER_ID,
        )
        geometry_calls = construction_operator_call_count(
            self.fixture,
            GEOMETRY_PROVIDER_ID,
        )
        external_calls = construction_operator_call_count(
            self.fixture,
            EXTERNAL_METADATA_PROVIDER_ID,
        )

        result = self._construct(
            _metadata_request(
                classification="internal",
                title="Quarterly plan",
                provider_ids=(METADATA_PROVIDER_ID, METADATA_PROVIDER_ID),
            )
        )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertIsNotNone(result.subject)
        subject = result.subject
        self.assertEqual(subject.subject_contract, _metadata_contract())
        self.assertEqual(subject.contract_schema_id, METADATA_RESPONSE_SCHEMA_ID)
        self.assertEqual(
            subject.to_payload()["payload"],
            {
                "schema_version": 1,
                "record": {
                    "classification": "shared",
                    "title": "Quarterly plan",
                },
            },
        )
        self.assertEqual(
            construction_operator_call_count(self.fixture, METADATA_PROVIDER_ID),
            metadata_calls + 2,
        )
        self.assertEqual(
            construction_operator_call_count(self.fixture, GEOMETRY_PROVIDER_ID),
            geometry_calls,
        )
        self.assertEqual(
            construction_operator_call_count(
                self.fixture,
                EXTERNAL_METADATA_PROVIDER_ID,
            ),
            external_calls,
        )
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_thirty_two_repeated_ordinals_share_one_admission_snapshot(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = construction_operator_call_count(
            self.fixture,
            METADATA_PROVIDER_ID,
        )
        original_retain = ExactConstructionSubjectCodec._retain_minted_snapshot

        with (
            patch.object(
                exact_subject_evidence_module,
                "_resolve_operator",
                wraps=exact_subject_evidence_module._resolve_operator,
            ) as resolve_operator,
            patch.object(
                exact_subject_evidence_module,
                "verify_plugin_runtime_artifact_stage",
                wraps=exact_subject_evidence_module.verify_plugin_runtime_artifact_stage,
            ) as verify_artifact,
            patch.object(
                exact_subject_evidence_module,
                "discover_source_plugins",
                wraps=exact_subject_evidence_module.discover_source_plugins,
            ) as discover,
            patch.object(
                exact_subject_evidence_module,
                "_seal_admitted_mounted_construction_route",
                wraps=exact_subject_evidence_module._seal_admitted_mounted_construction_route,
            ) as seal_mounted_route,
            patch.object(
                exact_subject_codec_module,
                "validate_capability_contract_instance",
                wraps=exact_subject_codec_module.validate_capability_contract_instance,
            ) as validate_instance,
            patch.object(
                ExactConstructionSubjectCodec,
                "_retain_minted_snapshot",
                autospec=True,
                side_effect=original_retain,
            ) as retain_snapshot,
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Thirty-two repeated construction ordinals",
                    provider_ids=(METADATA_PROVIDER_ID,) * 32,
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertEqual(
            construction_operator_call_count(self.fixture, METADATA_PROVIDER_ID),
            before_calls + 32,
        )
        # Deterministic work counts prove that all 32 ordinal commitments stay
        # distinct while their one exact provider/runtime generation is
        # discovered, verified, and sealed only at operation admission.
        self.assertEqual(resolve_operator.call_count, 1)
        self.assertEqual(verify_artifact.call_count, 1)
        self.assertEqual(discover.call_count, 1)
        self.assertEqual(seal_mounted_route.call_count, 1)
        self.assertEqual(validate_instance.call_count, 33)
        self.assertEqual(retain_snapshot.call_count, 33)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_distinct_providers_are_each_verified_once_at_admission(self) -> None:
        with (
            patch.object(
                exact_subject_evidence_module,
                "_resolve_operator",
                wraps=exact_subject_evidence_module._resolve_operator,
            ) as resolve_operator,
            patch.object(
                exact_subject_evidence_module,
                "verify_plugin_runtime_artifact_stage",
                wraps=exact_subject_evidence_module.verify_plugin_runtime_artifact_stage,
            ) as verify_artifact,
            patch.object(
                exact_subject_evidence_module,
                "_seal_admitted_mounted_construction_route",
                wraps=exact_subject_evidence_module._seal_admitted_mounted_construction_route,
            ) as seal_mounted_route,
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Two distinct admitted construction providers",
                    provider_ids=(METADATA_PROVIDER_ID, EXTERNAL_METADATA_PROVIDER_ID),
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertEqual(resolve_operator.call_count, 2)
        self.assertEqual(verify_artifact.call_count, 2)
        self.assertEqual(seal_mounted_route.call_count, 2)

    def test_immediate_reveal_revalidation_rejects_live_mounted_route_drift(self) -> None:
        cases = (
            ("runtime_sidecar", _drift_sidecar_after_stage_admission),
            ("runtime_generation", _drift_runtime_generation_after_stage_admission),
            ("runtime_handler", _drift_handler_after_stage_admission),
            ("runtime_handler_closure", _drift_handler_closure_after_stage_admission),
            ("runtime_scope_registry", _drift_scope_registry_after_stage_admission),
        )

        for label, drift in cases:
            with self.subTest(label=label):
                before_durable = durable_snapshot(self.fixture.app_home)
                before_calls = construction_operator_call_count(
                    self.fixture,
                    METADATA_PROVIDER_ID,
                )
                with drift(self.fixture) as triggered:
                    result = self._construct(
                        _metadata_request(
                            classification="internal",
                            title=f"Reject {label} drift before reveal",
                            provider_ids=(METADATA_PROVIDER_ID,),
                        )
                    )

                self.assertTrue(triggered())
                self.assertIs(
                    result.disposition,
                    ExactConstructionSubjectDisposition.WITHHELD,
                )
                self.assertIsNone(result.subject)
                self.assertIs(
                    result.withhold_reason,
                    ConstructionWithholdReason.OPERATOR_UNCERTAIN,
                )
                self.assertEqual(
                    construction_operator_call_count(self.fixture, METADATA_PROVIDER_ID),
                    before_calls,
                )
                self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_post_admission_filesystem_drift_is_pinned_then_rejected_next_operation(
        self,
    ) -> None:
        cases = (
            ("source_manifest", _drift_source_manifest_after_stage_admission),
            ("runtime_artifact", _drift_artifact_after_stage_admission),
        )

        for label, drift in cases:
            with self.subTest(label=label):
                before_durable = durable_snapshot(self.fixture.app_home)
                before_calls = construction_operator_call_count(
                    self.fixture,
                    METADATA_PROVIDER_ID,
                )
                with drift(self.fixture) as triggered:
                    pinned = self._construct(
                        _metadata_request(
                            classification="internal",
                            title=f"Pinned bytes survive {label} drift",
                            provider_ids=(METADATA_PROVIDER_ID,),
                        )
                    )
                    next_operation = self._construct(
                        _metadata_request(
                            classification="internal",
                            title=f"Next operation rejects {label} drift",
                            provider_ids=(METADATA_PROVIDER_ID,),
                        )
                    )

                self.assertTrue(triggered())
                self.assertIs(
                    pinned.disposition,
                    ExactConstructionSubjectDisposition.RELEASED,
                )
                self.assertIs(
                    next_operation.disposition,
                    ExactConstructionSubjectDisposition.INAPPLICABLE,
                )
                self.assertIsNone(next_operation.subject)
                self.assertEqual(
                    construction_operator_call_count(self.fixture, METADATA_PROVIDER_ID),
                    before_calls + 1,
                )
                self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_pre_release_revalidation_rejects_drift_after_operator_success(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = construction_operator_call_count(
            self.fixture,
            METADATA_PROVIDER_ID,
        )

        with _drift_sidecar_after_operator_success(self.fixture) as triggered:
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Never release after post-operator evidence drift",
                    provider_ids=(METADATA_PROVIDER_ID,),
                )
            )

        self.assertTrue(triggered())
        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(
            result.withhold_reason,
            ConstructionWithholdReason.GATE_IDENTITY_DRIFT,
        )
        self.assertEqual(
            construction_operator_call_count(self.fixture, METADATA_PROVIDER_ID),
            before_calls + 1,
        )
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_mounted_artifact_snapshot_bytes_must_match_verified_digest(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        with _replace_runtime_artifact_snapshot_content(self.fixture, METADATA_PROVIDER_ID):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Reject retained helper-byte mismatch",
                    provider_ids=(METADATA_PROVIDER_ID,),
                )
            )

        self.assertIs(
            result.disposition,
            ExactConstructionSubjectDisposition.INAPPLICABLE,
        )
        self.assertIsNone(result.subject)
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_external_plugin_joins_metadata_contract_and_order_is_observable(
        self,
    ) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        owner_then_external = self._construct(
            _metadata_request(
                classification="internal",
                title="Publication",
                provider_ids=(
                    METADATA_PROVIDER_ID,
                    EXTERNAL_METADATA_PROVIDER_ID,
                ),
            )
        )
        external_then_owner = self._construct(
            _metadata_request(
                classification="internal",
                title="Publication",
                provider_ids=(
                    EXTERNAL_METADATA_PROVIDER_ID,
                    METADATA_PROVIDER_ID,
                ),
            )
        )

        self.assertIs(
            owner_then_external.disposition,
            ExactConstructionSubjectDisposition.RELEASED,
        )
        self.assertIsNotNone(owner_then_external.subject)
        self.assertEqual(
            owner_then_external.subject.to_payload()["payload"],
            {
                "schema_version": 1,
                "record": {
                    "classification": "shared",
                    "title": "shared:Publication",
                },
            },
        )
        self.assertIs(
            external_then_owner.disposition,
            ExactConstructionSubjectDisposition.RELEASED,
        )
        self.assertIsNotNone(external_then_owner.subject)
        self.assertEqual(
            external_then_owner.subject.to_payload()["payload"],
            {
                "schema_version": 1,
                "record": {
                    "classification": "shared",
                    "title": "internal:Publication",
                },
            },
        )
        self.assertEqual(
            self._call_counts(),
            (before_calls[0] + 2, before_calls[1], before_calls[2] + 2),
        )
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_same_operation_constructs_integer_geometry_subject(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        metadata_calls = construction_operator_call_count(
            self.fixture,
            METADATA_PROVIDER_ID,
        )
        geometry_calls = construction_operator_call_count(
            self.fixture,
            GEOMETRY_PROVIDER_ID,
        )
        external_calls = construction_operator_call_count(
            self.fixture,
            EXTERNAL_METADATA_PROVIDER_ID,
        )

        result = self._construct(
            _geometry_request(
                vertices=((0, 0, 0), (10, 0, -2)),
                provider_ids=(GEOMETRY_PROVIDER_ID,),
            )
        )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertIsNotNone(result.subject)
        subject = result.subject
        self.assertEqual(subject.subject_contract, _geometry_contract())
        self.assertEqual(subject.contract_schema_id, GEOMETRY_RESPONSE_SCHEMA_ID)
        self.assertEqual(
            subject.to_payload()["payload"],
            {
                "schema_version": 1,
                "unit": "um",
                "vertices": [[0, 0, 0], [10_000, 0, -2_000]],
            },
        )
        self.assertEqual(
            construction_operator_call_count(self.fixture, METADATA_PROVIDER_ID),
            metadata_calls,
        )
        self.assertEqual(
            construction_operator_call_count(self.fixture, GEOMETRY_PROVIDER_ID),
            geometry_calls + 1,
        )
        self.assertEqual(
            construction_operator_call_count(
                self.fixture,
                EXTERNAL_METADATA_PROVIDER_ID,
            ),
            external_calls,
        )
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_zero_stage_still_gates_and_releases_fresh_response_role(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        result = self._construct(
            _metadata_request(
                classification="internal",
                title="Unchanged candidate",
                provider_ids=(),
            )
        )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertIsNotNone(result.subject)
        subject = result.subject
        self.assertEqual(subject.subject_contract, _metadata_contract())
        self.assertEqual(subject.contract_schema_id, METADATA_RESPONSE_SCHEMA_ID)
        self.assertEqual(
            subject.to_payload()["payload"],
            {
                "schema_version": 1,
                "record": {
                    "classification": "internal",
                    "title": "Unchanged candidate",
                },
            },
        )
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_invalid_source_is_withheld_without_handler_or_fallback(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        result = self._construct(
            _metadata_request(
                classification="not-declared-by-the-contract",
                title="Must not escape",
                provider_ids=(METADATA_PROVIDER_ID,),
            )
        )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(result.withhold_reason, ConstructionWithholdReason.SOURCE_INVALID)
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_cross_subject_and_frontend_only_selection_are_inapplicable_pre_x0(
        self,
    ) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        for provider_id in (GEOMETRY_PROVIDER_ID, FRONTEND_PLUGIN_ID):
            with self.subTest(provider_id=provider_id):
                result = self._construct(
                    _metadata_request(
                        classification="internal",
                        title="Must not reach an unbound participant",
                        provider_ids=(provider_id,),
                    )
                )
                self.assertIs(
                    result.disposition,
                    ExactConstructionSubjectDisposition.INAPPLICABLE,
                )
                self.assertIsNone(result.subject)
                self.assertIsNone(result.withhold_reason)

        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_provider_failure_and_invalid_replacement_never_release_last_good(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()
        _reset_adversarial_handler_calls()
        cases = (
            (_failing_metadata_handler, ConstructionWithholdReason.OPERATOR_FAILED),
            (_invalid_metadata_handler, ConstructionWithholdReason.OPERATOR_INVALID),
        )

        for handler, expected_reason in cases:
            with (
                self.subTest(reason=expected_reason),
                _replace_runtime_handler(
                    self.fixture,
                    METADATA_PROVIDER_ID,
                    handler,
                ),
            ):
                result = self._construct(
                    _metadata_request(
                        classification="internal",
                        title="Last good candidate must not escape",
                        provider_ids=(METADATA_PROVIDER_ID,),
                    )
                )
                self.assertIs(
                    result.disposition,
                    ExactConstructionSubjectDisposition.WITHHELD,
                )
                self.assertIsNone(result.subject)
                self.assertIs(result.withhold_reason, expected_reason)

        self.assertEqual(_adversarial_handler_call_count(), len(cases))
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_fatal_provider_failures_are_operator_uncertain_without_fallback(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()
        _reset_adversarial_handler_calls()

        for handler in (
            _system_exit_metadata_handler,
            _keyboard_interrupt_metadata_handler,
            _memory_error_metadata_handler,
        ):
            with (
                self.subTest(handler=handler.__name__),
                _replace_runtime_handler(
                    self.fixture,
                    METADATA_PROVIDER_ID,
                    handler,
                ),
            ):
                result = self._construct(
                    _metadata_request(
                        classification="internal",
                        title="Fatal provider failure must stay contained",
                        provider_ids=(METADATA_PROVIDER_ID,),
                    )
                )

                self.assertIs(
                    result.disposition,
                    ExactConstructionSubjectDisposition.WITHHELD,
                )
                self.assertIsNone(result.subject)
                self.assertIs(
                    result.withhold_reason,
                    ConstructionWithholdReason.OPERATOR_UNCERTAIN,
                )

        self.assertEqual(_adversarial_handler_call_count(), 3)
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_source_host_runtime_failure_is_source_uncertain(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        with patch.object(
            ExactConstructionSubjectCodec,
            "capture",
            autospec=True,
            side_effect=MemoryError("source runtime canary"),
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Source host failure",
                    provider_ids=(METADATA_PROVIDER_ID,),
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(
            result.withhold_reason,
            ConstructionWithholdReason.SOURCE_UNCERTAIN,
        )
        self.assertNotIn("canary", str(result.to_payload()))
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_operator_codec_runtime_failure_is_operator_uncertain(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        with patch.object(
            ExactConstructionSubjectCodec,
            "decode_response",
            autospec=True,
            side_effect=RuntimeError("operator runtime canary"),
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Operator codec host failure",
                    provider_ids=(METADATA_PROVIDER_ID,),
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(
            result.withhold_reason,
            ConstructionWithholdReason.OPERATOR_UNCERTAIN,
        )
        self.assertNotIn("canary", str(result.to_payload()))
        self.assertEqual(
            self._call_counts(),
            (before_calls[0] + 1, before_calls[1], before_calls[2]),
        )
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_gate_codec_runtime_failure_is_gate_uncertain_before_sink(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        with (
            patch.object(
                ExactConstructionSubjectCodec,
                "release",
                autospec=True,
                side_effect=MemoryError("gate runtime canary"),
            ) as release,
            patch.object(
                exact_subject_operation_module._ExactConstructionLocalReturnSink,
                "claim_and_consume",
                autospec=True,
            ) as sink_claim,
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Gate codec host failure",
                    provider_ids=(),
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(
            result.withhold_reason,
            ConstructionWithholdReason.GATE_UNCERTAIN,
        )
        self.assertNotIn("canary", str(result.to_payload()))
        release.assert_called_once()
        sink_claim.assert_not_called()
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_second_sink_materialization_failure_is_outcome_unknown(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()
        original_release = ExactConstructionSubjectCodec.release
        release_calls = 0

        def release(codec, snapshot):
            nonlocal release_calls

            release_calls += 1
            if release_calls == 2:
                raise MemoryError("post-claim runtime canary")
            return original_release(codec, snapshot)

        with patch.object(
            ExactConstructionSubjectCodec,
            "release",
            autospec=True,
            side_effect=release,
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Unknown sink materialization outcome",
                    provider_ids=(),
                )
            )

        self.assertEqual(release_calls, 2)
        self.assertIs(
            result.disposition,
            ExactConstructionSubjectDisposition.OUTCOME_UNKNOWN,
        )
        self.assertIsNone(result.subject)
        self.assertIsNone(result.withhold_reason)
        self.assertNotIn("canary", str(result.to_payload()))
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_unexpected_currentness_failure_is_unavailable_not_identity_drift(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()
        original_field = plugin_runtime_queries._field

        for failure_type in (RuntimeError, MemoryError):
            with self.subTest(failure_type=failure_type.__name__):
                unavailable = [False]

                def field(
                    value,
                    name,
                    *,
                    selected_unavailable=unavailable,
                    selected_failure=failure_type,
                ):
                    if selected_unavailable[0]:
                        raise selected_failure("currentness runtime canary")
                    return original_field(value, name)

                def fail_currentness(selected_unavailable=unavailable) -> None:
                    selected_unavailable[0] = True

                with (
                    patch.object(plugin_runtime_queries, "_field", new=field),
                    _after_next_decode(fail_currentness) as triggered,
                ):
                    result = self._construct(
                        _metadata_request(
                            classification="internal",
                            title="Host currentness failure",
                            provider_ids=(METADATA_PROVIDER_ID,),
                        )
                    )

                self.assertTrue(triggered())
                self.assertIs(
                    result.disposition,
                    ExactConstructionSubjectDisposition.WITHHELD,
                )
                self.assertIsNone(result.subject)
                self.assertIs(
                    result.withhold_reason,
                    ConstructionWithholdReason.GATE_UNAVAILABLE,
                )
                self.assertNotIn("canary", str(result.to_payload()))
        self.assertEqual(
            self._call_counts(),
            (before_calls[0] + 2, before_calls[1], before_calls[2]),
        )
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_cached_gate_release_envelope_mutation_is_rejected_before_sink_reuse(
        self,
    ) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()
        original_release = ExactConstructionSubjectCodec.release
        release_calls = 0

        def release(codec, snapshot):
            nonlocal release_calls
            release_calls += 1
            result = original_release(codec, snapshot)
            if release_calls == 1:
                object.__setattr__(
                    result.subject,
                    "payload",
                    MappingProxyType({"forged": True}),
                )
            return result

        with patch.object(ExactConstructionSubjectCodec, "release", new=release):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Reject gate-to-sink cached envelope mutation",
                    provider_ids=(),
                )
            )

        self.assertEqual(release_calls, 2)
        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(
            result.withhold_reason,
            ConstructionWithholdReason.SINK_UNAVAILABLE,
        )
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_sink_host_runtime_failure_is_unavailable_not_identity_drift(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()

        with patch.object(
            exact_subject_operation_module,
            "approved_release_commitment",
            side_effect=RuntimeError("sink runtime canary"),
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Sink host failure",
                    provider_ids=(),
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(
            result.withhold_reason,
            ConstructionWithholdReason.SINK_UNAVAILABLE,
        )
        self.assertNotIn("canary", str(result.to_payload()))
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_canonical_response_overflow_is_operator_invalid_without_fallback(
        self,
    ) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()
        failure = ExactConstructionSubjectCanonicalizationError(
            "operator response exceeds canonical integer eligibility."
        )

        with patch.object(
            ExactConstructionSubjectCodec,
            "decode_response",
            autospec=True,
            side_effect=failure,
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Canonical overflow must not release X0",
                    provider_ids=(METADATA_PROVIDER_ID,),
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(result.withhold_reason, ConstructionWithholdReason.OPERATOR_INVALID)
        self.assertEqual(
            self._call_counts(),
            (before_calls[0] + 1, before_calls[1], before_calls[2]),
        )
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def test_result_preflight_failure_withholds_before_one_use_sink_claim(self) -> None:
        before_durable = durable_snapshot(self.fixture.app_home)
        before_calls = self._call_counts()
        failure = ExactConstructionSubjectCanonicalizationError(
            "released result wrapper is ineligible."
        )

        with (
            patch.object(
                ExactConstructionSubjectCodec,
                "release",
                autospec=True,
                side_effect=failure,
            ) as release,
            patch.object(
                exact_subject_operation_module._ExactConstructionLocalReturnSink,
                "claim_and_consume",
                autospec=True,
            ) as sink_claim,
        ):
            result = self._construct(
                _metadata_request(
                    classification="internal",
                    title="Gate-owned result preflight",
                    provider_ids=(),
                )
            )

        self.assertIs(result.disposition, ExactConstructionSubjectDisposition.WITHHELD)
        self.assertIsNone(result.subject)
        self.assertIs(result.withhold_reason, ConstructionWithholdReason.GATE_FAILED)
        release.assert_called_once()
        sink_claim.assert_not_called()
        self.assertEqual(self._call_counts(), before_calls)
        self.assertEqual(durable_snapshot(self.fixture.app_home), before_durable)

    def _construct(self, request: ExactConstructionSubjectRequest):
        return construct_exact_subject(
            request=request,
            source_records=self.fixture.source_records,
            mounted_runtime=self.fixture.mounted_runtime,
            runtime_snapshot=self.fixture.runtime_snapshot,
            app_home=self.fixture.app_home,
            source_roots=(self.fixture.source_root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            initiator_id=EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID,
        )

    def _call_counts(self) -> tuple[int, int, int]:
        return (
            construction_operator_call_count(self.fixture, METADATA_PROVIDER_ID),
            construction_operator_call_count(self.fixture, GEOMETRY_PROVIDER_ID),
            construction_operator_call_count(
                self.fixture,
                EXTERNAL_METADATA_PROVIDER_ID,
            ),
        )


if __name__ == "__main__":
    unittest.main()
