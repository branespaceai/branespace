import hashlib
import unittest

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.installed_binding_check import validated_receipt


class InstalledBindingReceiptTests(unittest.TestCase):
    def setUp(self):
        digest = "sha256:" + "a" * 64
        self.inputs = {
            name + "_sha256": digest
            for name in (
                "core_wheel",
                "shell_archive",
                "compatibility_record",
                "compatibility_lock",
                "integration_contract",
            )
        }
        self.commit = "b" * 40
        self.sources = {"installed_renewal.py": digest, "selected_shell.py": digest}
        self.report = {
            "schema": "branespace.installed_browser_renewal_check.v1",
            **self.inputs,
            "source_commit": self.commit,
            "fixture_sha256": self.sources,
            "ordinary_registration_count": 1,
            "valid_unique_renewal_signatures": 2,
            "renewal_requests_received": 2,
            "server_signature_checks": 1,
            "consumed_fresh_challenges": 2,
            "new_authority_grants": 0,
            "cold_sqlite_binding_inventory_unchanged": True,
            "owned_threads_settled": 2,
            "owned_listeners_closed": 2,
            "wire_responses": [
                {
                    "code": "proof_invalid",
                    "status": 401,
                    "no_store": True,
                    "exact_error_envelope": True,
                },
                {
                    "code": "challenge_consumed",
                    "status": 409,
                    "no_store": True,
                    "exact_error_envelope": True,
                },
            ],
        }

    def validate(self, report):
        raw = canonical_json_bytes(report) + b"\n"
        return validated_receipt(raw, self.inputs, self.commit, self.sources)

    def test_exact_different_responses_and_cold_state_are_bound_to_the_actual_selection(self):
        facts = self.validate(self.report)
        digest = hashlib.sha256(canonical_json_bytes(self.report) + b"\n").hexdigest()
        self.assertEqual(facts["installed_endpoint_receipt_sha256"], "sha256:" + digest)
        self.assertEqual(facts["installed_verifier_denial_http_status"], 401)
        self.assertEqual(facts["installed_preconsumed_http_status"], 409)

    def test_origin_refusal_partial_cleanup_or_wrong_coordinates_cannot_supply_the_receipt(self):
        first, second = self.report["wire_responses"]
        replacements = [
            {"wire_responses": [{**first, "status": 403}, second]},
            {"wire_responses": [first, {**second, "no_store": False}]},
            {"wire_responses": [second, first]},
            {"unexpected": True},
            {"new_authority_grants": 1},
            {"valid_unique_renewal_signatures": 1},
            {"owned_threads_settled": 1},
            {"owned_listeners_closed": 1},
            {"cold_sqlite_binding_inventory_unchanged": 1},
            {"fixture_sha256": {}},
            {"source_commit": "c" * 40},
            *({key: "sha256:" + "d" * 64} for key in self.inputs),
        ]
        for change in replacements:
            with self.subTest(field=next(iter(change))), self.assertRaises(WebShellAcceptanceError):
                self.validate({**self.report, **change})
