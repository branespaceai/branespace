from __future__ import annotations

import argparse
import io
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, call, patch

from branespace.app.cli.commands.agentic import construction
from branespace.app.services.construction_flows.exact_subject_operation import (
    EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID,
    EXACT_CONSTRUCTION_SUBJECT_COMMAND,
    EXACT_CONSTRUCTION_SUBJECT_COMMAND_POLICY,
    ExactConstructionSubjectCommandError,
    construct_exact_subject,
    require_exact_construction_subject_command_allowed,
)
from branespace.app.services.construction_flows.exact_subjects import (
    MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandRequest,
)
from tests.support.extensions.construction_operator_runtime import (
    METADATA_CONTRACT_DIGEST,
    METADATA_CONTRACT_ID,
    METADATA_PLUGIN_ID,
    METADATA_PROVIDER_ID,
    METADATA_REQUEST_SCHEMA_ID,
)


class ExactSubjectCliCommandTests(unittest.TestCase):
    def test_closed_request_parser_preserves_explicit_repeated_provider_tuple(self) -> None:
        request = construction._exact_construction_request_from_stdin(
            io.BytesIO(_valid_request_bytes())
        )

        self.assertEqual(
            request.operator_provider_ids,
            (METADATA_PROVIDER_ID, METADATA_PROVIDER_ID),
        )
        self.assertEqual(request.subject.subject_contract.steward_id, METADATA_PLUGIN_ID)
        self.assertEqual(request.subject.contract_schema_id, METADATA_REQUEST_SCHEMA_ID)
        self.assertEqual(
            request.subject.to_payload()["payload"],
            {
                "schema_version": 1,
                "record": {"classification": "internal", "title": "Private title"},
            },
        )

    def test_request_rejects_authority_fields_duplicates_and_oversize(self) -> None:
        with self.subTest("authority field"):
            payload = _valid_request_payload()
            payload["origin"] = LOCAL_CLI_COMMAND_ORIGIN
            with self.assertRaises(ValueError):
                construction._exact_construction_request_from_stdin(
                    io.BytesIO(_json_bytes(payload))
                )

        with self.subTest("duplicate key"):
            raw = _valid_request_bytes()
            duplicate = raw[:-1] + b',"schema_version":1}'
            with self.assertRaises(ValueError):
                construction._exact_construction_request_from_stdin(io.BytesIO(duplicate))

        with self.subTest("oversize"):
            oversized = b" " * MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES + b"x"
            with self.assertRaises(ValueError):
                construction._read_bounded_exact_construction_input(io.BytesIO(oversized))

    def test_policy_admits_only_literal_local_cli(self) -> None:
        allowed = EXACT_CONSTRUCTION_SUBJECT_COMMAND_POLICY.decide(
            CommandRequest(
                command_name=EXACT_CONSTRUCTION_SUBJECT_COMMAND,
                origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        )
        denied = EXACT_CONSTRUCTION_SUBJECT_COMMAND_POLICY.decide(
            CommandRequest(
                command_name=EXACT_CONSTRUCTION_SUBJECT_COMMAND,
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )

        self.assertTrue(allowed.allowed)
        self.assertFalse(denied.allowed)
        self.assertEqual(
            require_exact_construction_subject_command_allowed(LOCAL_CLI_COMMAND_ORIGIN),
            LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.assertRaises(ExactConstructionSubjectCommandError):
            require_exact_construction_subject_command_allowed(
                _LocalCliStringSubclass(LOCAL_CLI_COMMAND_ORIGIN)
            )
        with self.assertRaises(ExactConstructionSubjectCommandError):
            construct_exact_subject(
                request=None,
                source_records=(),
                mounted_runtime=None,
                runtime_snapshot=None,
                app_home=Path("."),
                source_roots=(),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                initiator_id=_LocalCliStringSubclass(EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID),
            )

    def test_denied_admission_precedes_discovery_and_runtime_loading(self) -> None:
        args = argparse.Namespace(home=None, plugin_source_roots=())
        with (
            patch("sys.stdin", _BinaryStdin(_valid_request_bytes())),
            patch.object(
                construction,
                "require_exact_construction_subject_command_allowed",
                side_effect=ExactConstructionSubjectCommandError("private canary"),
            ),
            patch.object(construction, "discover_source_plugins") as discovery,
            patch.object(construction, "load_and_mount_plugin_runtime") as runtime_load,
            patch.object(construction.os, "write", return_value=0),
        ):
            exit_code = construction.run_construction_apply(args)

        self.assertEqual(exit_code, 1)
        discovery.assert_not_called()
        runtime_load.assert_not_called()

    def test_result_projection_is_one_non_retrying_native_write(self) -> None:
        result = construction.ExactConstructionSubjectResult.inapplicable()
        with patch.object(
            construction.os,
            "write",
            return_value=len(result.canonical_bytes),
        ) as native_write:
            projected = construction._project_exact_construction_result(result)

        self.assertFalse(projected)
        native_write.assert_called_once_with(1, result.canonical_bytes + b"\n")

    def test_projection_materialization_fault_emits_only_fixed_error(self) -> None:
        args = argparse.Namespace(home=None, plugin_source_roots=())
        result = construction.ExactConstructionSubjectResult.inapplicable()
        quarantine = MagicMock()
        quarantine.clean = True
        quarantine.__enter__.return_value = quarantine
        quarantine.__exit__.return_value = False
        with (
            patch("sys.stdin", _BinaryStdin(_valid_request_bytes())),
            patch.object(
                construction,
                "_CommandOutputQuarantine",
                return_value=quarantine,
            ),
            patch.object(
                construction,
                "_execute_admitted_construction",
                return_value=(result, True),
            ),
            patch.object(
                construction.ExactConstructionSubjectResult,
                "canonical_bytes",
                new_callable=PropertyMock,
                side_effect=RuntimeError("private projection canary"),
            ),
            patch.object(construction.os, "write", return_value=0) as native_write,
        ):
            exit_code = construction.run_construction_apply(args)

        self.assertEqual(exit_code, 1)
        self.assertEqual(
            native_write.call_args_list,
            [call(2, b"Construction result projection failed.\n")],
        )


class _BinaryStdin:
    def __init__(self, value: bytes) -> None:
        self.buffer = io.BytesIO(value)


class _LocalCliStringSubclass(str):
    pass


def _valid_request_bytes() -> bytes:
    return _json_bytes(_valid_request_payload())


def _valid_request_payload() -> dict[str, object]:
    return {
        "schema_id": "construction.exact_subject_request.v1",
        "schema_version": 1,
        "subject": {
            "schema_id": "construction.subject_envelope.v1",
            "schema_version": 1,
            "subject_contract": {
                "steward_plugin_id": METADATA_PLUGIN_ID,
                "contract_id": METADATA_CONTRACT_ID,
                "contract_digest": METADATA_CONTRACT_DIGEST,
            },
            "contract_schema_id": METADATA_REQUEST_SCHEMA_ID,
            "payload": {
                "schema_version": 1,
                "record": {
                    "classification": "internal",
                    "title": "Private title",
                },
            },
        },
        "operator_provider_ids": [METADATA_PROVIDER_ID, METADATA_PROVIDER_ID],
    }


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")


if __name__ == "__main__":
    unittest.main()
