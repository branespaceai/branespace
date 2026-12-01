from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import tempfile
import unittest
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.accessibility_fixture import (
    ACCESSIBILITY_FIXTURE_SCENARIOS,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility import (
    web_shell_accessibility_coordinates as accessibility_coordinates,
)
from tools.web_shell.accessibility.first_stable_review import (
    INTEGRATION_PATH,
    SCOPE_BYTES,
    SCOPE_DIGEST,
)
from tools.web_shell.accessibility.web_shell_accessibility_probe import (
    _trusted_launch_coordinates,
    publish_probe_evidence,
)
from tools.web_shell.accessibility.web_shell_accessibility_review import (
    ACCESSIBILITY_COORDINATE_FIELDS,
    CHECK_IDS,
    PROBE_CHECK_IDS,
    SIGNATURE_NAMESPACE,
    SIGNED_REVIEW_EVIDENCE_TIER,
    AccessibilityReviewerTrustAnchor,
    accessibility_reviewer_trust_anchor,
    probe_evidence_bytes,
    repository_accessibility_reviewer_trust_anchor,
    validate_probe_evidence_bytes,
    validate_signed_accessibility_owner_review_bytes,
)
from tools.web_shell_acceptance_phases import accessibility as accessibility_phase

_SSH_KEYGEN = Path("/usr/bin/ssh-keygen")
_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_NOW = datetime(2026, 8, 25, 7, 0, tzinfo=UTC)
_ATTESTATION = (
    "I independently reviewed the fixed Web Shell accessibility checklist and "
    "repository-owned probe evidence against the bound release coordinates, using "
    "genuine ordinary-motion and reduced-motion operating-system settings without "
    "media emulation or global-setting automation."
)


class SignedAccessibilityReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary = tempfile.TemporaryDirectory(prefix="branespace-accessibility-review-test-")
        cls._root = Path(cls._temporary.name)
        cls._key = cls._root / "reviewer"
        _generate_ed25519_key(cls._key)
        cls._public_key = _canonical_public_key(cls._key.with_suffix(".pub"))
        cls._anchor = accessibility_reviewer_trust_anchor(
            principal="accessibility-reviewer@test",
            public_key=cls._public_key,
        )
        cls._counter = 0

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def test_valid_detached_review_projects_two_closed_signed_sessions(self) -> None:
        coordinates = _coordinates()
        value = _review(coordinates, anchor=self._anchor)
        raw, signature = self._signed(value)

        validated = validate_signed_accessibility_owner_review_bytes(
            raw,
            signature,
            expected_coordinates=coordinates,
            trust_anchor=self._anchor,
            now=_NOW,
        )

        self.assertEqual(validated.value, value)
        self.assertEqual(
            [session["reduced_motion"] for session in validated.signed_review_sessions],
            [False, True],
        )
        self.assertTrue(
            all(
                session["evidence_tier"] == SIGNED_REVIEW_EVIDENCE_TIER
                for session in validated.signed_review_sessions
            )
        )
        self.assertEqual(
            validated.probe_evidence_sha256,
            (
                value["probe_runs"]["ordinary_motion"]["evidence_sha256"],
                value["probe_runs"]["reduced_motion"]["evidence_sha256"],
            ),
        )
        self.assertEqual(validated.signature_sha256, _digest(signature))
        self.assertEqual(validated.reviewer_key_fingerprint, self._anchor.fingerprint)
        self.assertNotIn("session-ordinary", raw.decode("utf-8"))

    def test_repository_pin_accepts_only_the_selected_release_reviewer(self) -> None:
        anchor = repository_accessibility_reviewer_trust_anchor()
        self.assertEqual(anchor.principal, "ivansivak86")
        self.assertEqual(
            anchor.fingerprint,
            "sha256:866eba2e68f9032c8b061768cfeb48ff9fd81efb391eb1c7499a082181337732",
        )
        coordinates = _coordinates()
        raw, signature = self._signed(_review(coordinates, anchor=self._anchor))
        with self.assertRaisesRegex(WebShellAcceptanceError, "signature binding is invalid"):
            validate_signed_accessibility_owner_review_bytes(
                raw,
                signature,
                expected_coordinates=coordinates,
                now=_NOW,
            )
        for field in ("REPOSITORY_REVIEWER_PRINCIPAL", "REPOSITORY_REVIEWER_ED25519_PUBLIC_KEY"):
            with (
                self.subTest(field=field),
                patch(
                    f"tools.web_shell.accessibility.web_shell_accessibility_review.{field}",
                    "UNASSIGNED",
                ),
                self.assertRaisesRegex(WebShellAcceptanceError, "unassigned"),
            ):
                repository_accessibility_reviewer_trust_anchor()

    def test_repository_review_and_signature_templates_are_canonical_non_evidence(self) -> None:
        templates = _REPOSITORY_ROOT / "docs/release/web-shell"
        signature = (
            templates / "0.1.0rc1-web-shell-accessibility-owner-review-signature-template.sig"
        ).read_bytes()
        self.assertEqual(signature, b"UNASSIGNED\n")
        for version, mac_build, safari_build in (
            ("0.1.0rc1", "25F84", "21624.2.5.11.8"),
            ("0.1.0", "26A434", "22625.1.29.11.28"),
        ):
            with self.subTest(version=version):
                template = (
                    templates / f"{version}-web-shell-accessibility-owner-review-template.json"
                ).read_bytes()
                draft = json.loads(template)
                self.assertEqual(template, canonical_json_bytes(draft))
                coordinates = draft["coordinates"]
                self.assertEqual(coordinates["operating_system_build"], mac_build)
                self.assertEqual(coordinates["safari_build"], safari_build)
                for run in draft["probe_runs"].values():
                    self.assertEqual(run["coordinates"], coordinates)
                with self.assertRaises(WebShellAcceptanceError):
                    validate_signed_accessibility_owner_review_bytes(
                        template,
                        signature,
                        expected_coordinates=coordinates,
                        trust_anchor=self._anchor,
                        now=_NOW,
                    )

    def test_detached_signature_rejects_content_namespace_and_key_drift(self) -> None:
        coordinates = _coordinates()
        value = _review(coordinates, anchor=self._anchor)
        raw, signature = self._signed(value)
        changed = deepcopy(value)
        changed["reviewer_identity"] = "A Different Reviewer"

        with self.assertRaisesRegex(WebShellAcceptanceError, "verification failed"):
            validate_signed_accessibility_owner_review_bytes(
                canonical_json_bytes(changed),
                signature,
                expected_coordinates=coordinates,
                trust_anchor=self._anchor,
                now=_NOW,
            )

        wrong_namespace = self._sign(raw, namespace="unrelated.namespace")
        with self.assertRaisesRegex(WebShellAcceptanceError, "verification failed"):
            validate_signed_accessibility_owner_review_bytes(
                raw,
                wrong_namespace,
                expected_coordinates=coordinates,
                trust_anchor=self._anchor,
                now=_NOW,
            )

        other_key = self._root / "other-reviewer"
        _generate_ed25519_key(other_key)
        wrong_key_signature = self._sign(raw, key=other_key)
        with self.assertRaisesRegex(WebShellAcceptanceError, "verification failed"):
            validate_signed_accessibility_owner_review_bytes(
                raw,
                wrong_key_signature,
                expected_coordinates=coordinates,
                trust_anchor=self._anchor,
                now=_NOW,
            )

        with self.assertRaisesRegex(WebShellAcceptanceError, "signature is invalid"):
            validate_signed_accessibility_owner_review_bytes(
                raw,
                b"UNASSIGNED\n",
                expected_coordinates=coordinates,
                trust_anchor=self._anchor,
                now=_NOW,
            )

        with self.assertRaisesRegex(WebShellAcceptanceError, "owner review is invalid"):
            validate_signed_accessibility_owner_review_bytes(
                b"x" * (512 * 1024 + 1),
                signature,
                expected_coordinates=coordinates,
                trust_anchor=self._anchor,
                now=_NOW,
            )

    def test_signed_semantic_drift_still_fails_closed(self) -> None:
        coordinates = _coordinates()
        cases: list[tuple[str, dict[str, object], str]] = []

        duplicate = _review(coordinates, anchor=self._anchor)
        duplicate["probe_runs"]["reduced_motion"]["session"]["session_id_sha256"] = duplicate[
            "probe_runs"
        ]["ordinary_motion"]["session"]["session_id_sha256"]
        duplicate = _recompute_probe_digest(duplicate, "reduced_motion")
        cases.append(("duplicate sessions", duplicate, "not distinct"))

        self_review = _review(coordinates, anchor=self._anchor)
        self_review["reviewer_identity"] = self_review["artifact_preparer_identity"]
        cases.append(("self review", self_review, "independently identified"))

        failed = _review(coordinates, anchor=self._anchor)
        failed["checklist"]["manual_paths_complete"]["outcome"] = "fail"
        cases.append(("failed checklist", failed, "did not pass"))

        disclosure = _review(coordinates, anchor=self._anchor)
        disclosure["checklist"]["visible_focus"]["notes"] = "/Users/reviewer/private"
        cases.append(("free-form note", disclosure, "owner review is invalid"))

        future = _review(coordinates, anchor=self._anchor)
        future["reviewed_at_utc"] = "2026-08-25T07:00:01Z"
        cases.append(("future timestamp", future, "timestamp is invalid"))

        drifted_transcript = _review(coordinates, anchor=self._anchor)
        drifted_transcript["probe_runs"]["ordinary_motion"]["transcript"]["visible_focus"][
            "observation_sha256"
        ] = _digest(b"changed observation")
        cases.append(("transcript digest", drifted_transcript, "transcript digest changed"))

        for label, candidate, expected_error in cases:
            with self.subTest(label=label):
                raw, signature = self._signed(candidate)
                with self.assertRaisesRegex(WebShellAcceptanceError, expected_error):
                    validate_signed_accessibility_owner_review_bytes(
                        raw,
                        signature,
                        expected_coordinates=coordinates,
                        trust_anchor=self._anchor,
                        now=_NOW,
                    )

    def test_exact_release_coordinates_and_signature_binding_are_enforced(self) -> None:
        coordinates = _coordinates()
        value = _review(coordinates, anchor=self._anchor)
        raw, signature = self._signed(value)

        changed_coordinates = dict(coordinates)
        changed_coordinates["core_wheel_sha256"] = _digest(b"different wheel")
        with self.assertRaisesRegex(WebShellAcceptanceError, "release coordinates"):
            validate_signed_accessibility_owner_review_bytes(
                raw,
                signature,
                expected_coordinates=changed_coordinates,
                trust_anchor=self._anchor,
                now=_NOW,
            )

        changed_binding = deepcopy(value)
        changed_binding["signature_binding"]["reviewer_principal"] = "different@test"
        changed_raw, changed_signature = self._signed(changed_binding)
        with self.assertRaisesRegex(WebShellAcceptanceError, "signature binding"):
            validate_signed_accessibility_owner_review_bytes(
                changed_raw,
                changed_signature,
                expected_coordinates=coordinates,
                trust_anchor=self._anchor,
                now=_NOW,
            )

    def test_only_exact_comment_free_ed25519_anchor_is_accepted(self) -> None:
        with self.assertRaisesRegex(WebShellAcceptanceError, "public key"):
            accessibility_reviewer_trust_anchor(
                principal="accessibility-reviewer@test",
                public_key=f"{self._public_key} a-comment",
            )
        with self.assertRaisesRegex(WebShellAcceptanceError, "principal"):
            accessibility_reviewer_trust_anchor(
                principal="two words",
                public_key=self._public_key,
            )

        rsa_key = self._root / "rsa-reviewer"
        _generate_rsa_key(rsa_key)
        with self.assertRaisesRegex(WebShellAcceptanceError, "public key"):
            accessibility_reviewer_trust_anchor(
                principal="accessibility-reviewer@test",
                public_key=_canonical_public_key(rsa_key.with_suffix(".pub")),
            )

        forged = AccessibilityReviewerTrustAnchor(
            principal=self._anchor.principal,
            public_key=self._anchor.public_key,
            fingerprint=_digest(b"forged fingerprint"),
        )
        coordinates = _coordinates()
        raw, signature = self._signed(_review(coordinates, anchor=forged))
        with self.assertRaisesRegex(WebShellAcceptanceError, "trust anchor"):
            validate_signed_accessibility_owner_review_bytes(
                raw,
                signature,
                expected_coordinates=coordinates,
                trust_anchor=forged,
                now=_NOW,
            )

    def _signed(self, value: dict[str, object]) -> tuple[bytes, bytes]:
        raw = canonical_json_bytes(value)
        return raw, self._sign(raw)

    def _sign(
        self,
        raw: bytes,
        *,
        namespace: str = SIGNATURE_NAMESPACE,
        key: Path | None = None,
    ) -> bytes:
        type(self)._counter += 1
        source = self._root / f"review-{self._counter}.json"
        source.write_bytes(raw)
        completed = subprocess.run(
            (
                str(_SSH_KEYGEN),
                "-Y",
                "sign",
                "-f",
                str(key or self._key),
                "-n",
                namespace,
                str(source),
            ),
            check=False,
            close_fds=True,
            cwd=self._root,
            env={"HOME": str(self._root), "LANG": "C", "PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10.0,
        )
        self.assertEqual(completed.returncode, 0)
        return source.with_suffix(".json.sig").read_bytes()


class AccessibilityProbeEvidenceTests(unittest.TestCase):
    def test_trusted_probe_launch_is_exact_loopback_session_handoff(self) -> None:
        self.assertEqual(
            _trusted_launch_coordinates(
                "http://127.0.0.1:54321/?session=session_0123456789abcdef#one-use"
            ),
            ("http://127.0.0.1:54321", "session_0123456789abcdef"),
        )
        for candidate in (
            "http://localhost:54321/?session=session_0123456789abcdef#one-use",
            "http://127.0.0.1:54321/developer?session=session_0123456789abcdef#one-use",
            "http://127.0.0.1:54321/?other=session_0123456789abcdef#one-use",
            "http://127.0.0.1:54321/?session=session_0123456789abcdef",
            "http://user@127.0.0.1:54321/?session=session_0123456789abcdef#one-use",
            "http://127.0.0.1:54321/?session=%20#one-use",
        ):
            with (
                self.subTest(candidate=candidate),
                self.assertRaisesRegex(WebShellAcceptanceError, "trusted launch"),
            ):
                _trusted_launch_coordinates(candidate)

    def test_probe_evidence_is_canonical_content_free_and_no_replace(self) -> None:
        coordinates = _coordinates()
        raw = _probe(coordinates, "ordinary_motion", b"ordinary session")
        self.assertEqual(raw, canonical_json_bytes(json.loads(raw)))
        self.assertNotIn(b"ordinary session", raw)
        self.assertEqual(validate_probe_evidence_bytes(raw)["motion_mode"], "ordinary_motion")

        with tempfile.TemporaryDirectory(prefix="branespace-probe-publication-") as raw_root:
            root = Path(raw_root).resolve()
            os.chmod(root, 0o700)
            target = root / "ordinary.json"
            published = publish_probe_evidence(target, raw)
            self.assertEqual(published, target)
            self.assertEqual(target.read_bytes(), raw)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            with self.assertRaisesRegex(WebShellAcceptanceError, "unsafe"):
                publish_probe_evidence(target, raw)
            self.assertEqual(target.read_bytes(), raw)

        with self.assertRaisesRegex(WebShellAcceptanceError, "probe evidence"):
            publish_probe_evidence(Path("relative.json"), canonical_json_bytes({"safe": True}))

    def test_probe_builder_rejects_zero_or_incomplete_observations(self) -> None:
        coordinates = _coordinates()
        session = _session(b"ordinary session", reduced=False)
        observations = _observations("ordinary_motion")
        observations["visible_focus"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(WebShellAcceptanceError, "did not pass"):
            probe_evidence_bytes(
                motion_mode="ordinary_motion",
                coordinates=coordinates,
                session=session,
                observation_digests=observations,
            )

        observations.pop("visible_focus")
        with self.assertRaisesRegex(WebShellAcceptanceError, "transcript"):
            probe_evidence_bytes(
                motion_mode="ordinary_motion",
                coordinates=coordinates,
                session=session,
                observation_digests=observations,
            )


class AccessibilityPhaseBindingTests(unittest.TestCase):
    def test_first_stable_row_measures_real_session_shape_without_an_independent_reviewer(
        self,
    ) -> None:
        root = Path(__file__).resolve().parents[4]
        content = (root / INTEGRATION_PATH).read_bytes()
        context = SimpleNamespace(
            lock={
                "release": {"product": "branespace", "channel": "stable", "version": "0.1.0"},
                "operator_documents": {
                    "web_shell_integration": {
                        "bundle_path": INTEGRATION_PATH,
                        "sha256": _digest(content),
                    }
                },
                "models": {
                    "inference": {"model_id": "locked-model", "manifest_sha256": _digest(b"model")}
                },
            },
            captures={
                "accessibility_review": SimpleNamespace(contents=SCOPE_BYTES, sha256=SCOPE_DIGEST),
                "integration_contract": SimpleNamespace(contents=content, sha256=_digest(content)),
            },
        )
        peer = Mock(base_url="http://127.0.0.1:49159")
        peer.observation.return_value = SimpleNamespace(completed_scenario_count=9)
        workspace = Mock()
        workspace.prepare_ollama_agentic_profile.return_value = SimpleNamespace(
            model_id="locked-model", endpoint_kind="scripted_loopback"
        )
        workspace.launch.return_value = nullcontext(SimpleNamespace(launch=object()))
        workspace.require_quiescent.return_value = SimpleNamespace(
            orphan_child_count=0, orphan_listener_count=0
        )
        browser = SimpleNamespace(reduced_motion=False)
        product = Mock()
        product.finish_session.return_value = _session(b"ordinary functional", reduced=False)
        ui = Mock()
        with (
            patch.object(
                accessibility_phase, "scripted_ollama", return_value=nullcontext(peer)
            ) as peer_factory,
            patch.object(
                accessibility_phase,
                "installed_web_shell_workspace",
                return_value=nullcontext(workspace),
            ),
            patch.object(accessibility_phase, "safari_phase", return_value=nullcontext(browser)),
            patch.object(accessibility_phase, "ProductUi", return_value=product),
            patch.object(accessibility_phase, "AgenticUi", return_value=ui),
            patch.object(
                accessibility_phase,
                "prepare_accessibility_semantic_fixture",
                return_value=tuple(str(n) for n in range(9)),
            ) as seed,
            patch.object(accessibility_phase, "run_fixed_accessibility_probe") as full_probe,
            patch.object(
                accessibility_phase, "validate_signed_accessibility_owner_review_bytes"
            ) as signer,
        ):
            evidence = accessibility_phase.run(context)
        self.assertEqual(evidence["signed_review_sessions"], [])
        self.assertEqual(evidence["webdriver_sessions"], [product.finish_session.return_value])
        self.assertTrue(peer_factory.call_args.kwargs["semantic_turns"])
        seed.assert_called_once_with(ui, peer)
        full_probe.assert_not_called()
        signer.assert_not_called()

    def test_coordinate_builder_preserves_already_prefixed_artifact_digests(self) -> None:
        manifest_digest = _digest(b"manifest")
        receipt_digest = _digest(b"receipt")
        captures = {
            name: SimpleNamespace(sha256=_digest(name.encode("ascii")))
            for name in (
                "shell_archive",
                "compatibility_record",
                "compatibility_lock",
                "core_wheel",
                "integration_contract",
            )
        }
        safari = SimpleNamespace(
            safari_version="27.0.1",
            safari_build="22625.1.29.11.28",
            safari_bundle_identifier="com.apple.Safari",
            safari_executable_sha256=_digest(b"Safari"),
            safaridriver_version="safaridriver 22625.1.29.11.28",
            safaridriver_binary_sha256=_digest(b"safaridriver"),
            safaridriver_version_output_sha256=_digest(b"version output"),
            safari_info_plist_sha256=_digest(b"Info.plist"),
        )
        identity = SimpleNamespace(
            manifest_bytes=b"manifest bytes",
            manifest_sha256=manifest_digest,
        )
        artifact_workspace = Mock()
        artifact_workspace.validate_selected_artifact.return_value = identity
        context = SimpleNamespace(
            captures=captures,
            safari=safari,
            artifact_workspace=artifact_workspace,
        )
        captures["shell_archive"].contents = b"shell archive"
        manifest = {
            "build": {
                "qualified_build_receipt": {
                    "sha256": receipt_digest,
                }
            }
        }
        with (
            patch.object(
                accessibility_coordinates,
                "validate_manifest_bytes",
                return_value=manifest,
            ),
            patch.object(
                accessibility_coordinates,
                "accessibility_probe_source_sha256",
                return_value=_digest(b"fixed probe source bundle"),
            ),
        ):
            coordinates = accessibility_coordinates.accessibility_review_coordinates(context)

        self.assertEqual(coordinates["artifact_manifest_sha256"], manifest_digest)
        self.assertEqual(coordinates["qualified_build_receipt_sha256"], receipt_digest)
        self.assertEqual(
            coordinates["accessibility_probe_source_sha256"],
            _digest(b"fixed probe source bundle"),
        )
        self.assertNotIn("sha256:sha256:", coordinates.values())
        artifact_workspace.validate_selected_artifact.assert_called_once_with(b"shell archive")

    def test_row_binds_one_direct_and_two_signed_disjoint_sessions(self) -> None:
        coordinates = _coordinates()
        signature_digest = _digest(b"detached signature")
        signed_sessions = (
            {
                **_session(b"signed ordinary", reduced=False),
                "evidence_tier": SIGNED_REVIEW_EVIDENCE_TIER,
            },
            {
                **_session(b"signed reduced", reduced=True),
                "evidence_tier": SIGNED_REVIEW_EVIDENCE_TIER,
            },
        )
        review = SimpleNamespace(
            signature_sha256=signature_digest,
            signed_review_sessions=signed_sessions,
            probe_evidence_sha256=(_digest(b"ordinary probe"), _digest(b"reduced probe")),
            reviewer_key_fingerprint=_digest(b"reviewer key"),
        )
        context = SimpleNamespace(
            captures={
                "accessibility_review": SimpleNamespace(contents=b"review"),
                "accessibility_review_signature": SimpleNamespace(
                    contents=b"signature",
                    sha256=signature_digest,
                ),
            },
            lock={
                "models": {
                    "inference": {
                        "model_id": "locked-model",
                        "manifest_sha256": _digest(b"model manifest"),
                    }
                }
            },
        )
        peer = Mock()
        peer.base_url = "http://127.0.0.1:54321"
        peer.observation.return_value = SimpleNamespace(
            completed_scenario_count=len(ACCESSIBILITY_FIXTURE_SCENARIOS)
        )
        workspace = Mock()
        workspace.prepare_ollama_agentic_profile.return_value = SimpleNamespace(
            model_id="locked-model",
            endpoint_kind="scripted_loopback",
        )
        workspace.launch.return_value = nullcontext(SimpleNamespace(launch=object()))
        workspace.require_quiescent.return_value = SimpleNamespace(
            orphan_child_count=0,
            orphan_listener_count=0,
        )
        browser = SimpleNamespace(reduced_motion=False)
        product_ui = Mock()
        product_ui.finish_session.return_value = _session(b"gate direct", reduced=False)
        ui = Mock()
        observations = {
            check_id: _digest(f"direct:{check_id}".encode("ascii"))
            for check_id in PROBE_CHECK_IDS["ordinary_motion"]
        }

        with (
            patch.object(
                accessibility_phase,
                "accessibility_review_coordinates",
                return_value=coordinates,
            ),
            patch.object(
                accessibility_phase,
                "validate_signed_accessibility_owner_review_bytes",
                return_value=review,
            ) as validate,
            patch.object(
                accessibility_phase,
                "scripted_ollama",
                return_value=nullcontext(peer),
            ),
            patch.object(
                accessibility_phase,
                "installed_web_shell_workspace",
                return_value=nullcontext(workspace),
            ),
            patch.object(
                accessibility_phase,
                "safari_phase",
                return_value=nullcontext(browser),
            ),
            patch.object(accessibility_phase, "ProductUi", return_value=product_ui),
            patch.object(accessibility_phase, "AgenticUi", return_value=ui),
            patch.object(
                accessibility_phase,
                "prepare_accessibility_semantic_fixture",
                return_value=tuple(
                    f"session-{index}" for index in range(len(ACCESSIBILITY_FIXTURE_SCENARIOS))
                ),
            ) as prepare_fixture,
            patch.object(
                accessibility_phase,
                "run_fixed_accessibility_probe",
                return_value=observations,
            ) as probe,
        ):
            evidence = accessibility_phase.run(context)

        validate.assert_called_once_with(
            b"review",
            b"signature",
            expected_coordinates=coordinates,
        )
        prepare_fixture.assert_called_once_with(ui, peer)
        probe.assert_called_once_with(browser, motion_mode="ordinary_motion")
        self.assertEqual(evidence["webdriver_sessions"], [_session(b"gate direct", reduced=False)])
        self.assertEqual(evidence["signed_review_sessions"], list(signed_sessions))
        self.assertEqual(
            {item["observation_id"]: item["value"] for item in evidence["observations"]}[
                "accessibility.review_signature_sha256"
            ],
            signature_digest,
        )

    def test_row_never_launches_safari_when_signed_review_is_untrusted(self) -> None:
        context = SimpleNamespace(
            lock={},
            captures={
                "accessibility_review": SimpleNamespace(contents=b"review"),
                "accessibility_review_signature": SimpleNamespace(
                    contents=b"signature",
                    sha256=_digest(b"signature"),
                ),
            },
        )
        with (
            patch.object(
                accessibility_phase,
                "accessibility_review_coordinates",
                return_value=_coordinates(),
            ),
            patch.object(
                accessibility_phase,
                "validate_signed_accessibility_owner_review_bytes",
                side_effect=WebShellAcceptanceError("untrusted review"),
            ),
            patch.object(accessibility_phase, "safari_phase") as safari,
            self.assertRaisesRegex(WebShellAcceptanceError, "untrusted review"),
        ):
            accessibility_phase.run(context)
        safari.assert_not_called()


def _review(
    coordinates: dict[str, str],
    *,
    anchor: object,
) -> dict[str, object]:
    ordinary = json.loads(_probe(coordinates, "ordinary_motion", b"ordinary session"))
    reduced = json.loads(_probe(coordinates, "reduced_motion", b"reduced session"))
    return {
        "schema_id": "branespace.web_shell_accessibility_owner_review.v1",
        "schema_version": 1,
        "attestation_kind": "independent_signed_accessibility_review",
        "attestation": _ATTESTATION,
        "artifact_preparer_identity": "Release Preparer",
        "reviewer_identity": "Independent Reviewer",
        "reviewed_at_utc": "2026-08-25T06:00:00Z",
        "signature_binding": {
            "algorithm": "openssh-sshsig-ed25519",
            "namespace": SIGNATURE_NAMESPACE,
            "reviewer_principal": anchor.principal,
            "reviewer_key_fingerprint": anchor.fingerprint,
        },
        "coordinates": coordinates,
        "probe_runs": {
            "ordinary_motion": ordinary,
            "reduced_motion": reduced,
        },
        "checklist": {
            check_id: {"outcome": "pass", "notes": "Independently reviewed and passed."}
            for check_id in CHECK_IDS
        },
    }


def _recompute_probe_digest(
    review: dict[str, object],
    motion_mode: str,
) -> dict[str, object]:
    probe = review["probe_runs"][motion_mode]
    body = {name: item for name, item in probe.items() if name != "evidence_sha256"}
    probe["evidence_sha256"] = _digest(canonical_json_bytes(body))
    return review


def _probe(coordinates: dict[str, str], motion_mode: str, session_seed: bytes) -> bytes:
    return probe_evidence_bytes(
        motion_mode=motion_mode,
        coordinates=coordinates,
        session=_session(session_seed, reduced=motion_mode == "reduced_motion"),
        observation_digests=_observations(motion_mode),
    )


def _session(seed: bytes, *, reduced: bool) -> dict[str, object]:
    return {
        "session_id_sha256": _digest(seed),
        "fresh_w3c_session": True,
        "origin_storage_preflight_empty": True,
        "origin_cache_storage_preflight_empty": True,
        "origin_storage_postcondition_empty": True,
        "origin_cache_storage_postcondition_empty": True,
        "reduced_motion": reduced,
    }


def _observations(motion_mode: str) -> dict[str, str]:
    return {
        check_id: _digest(f"{motion_mode}:{check_id}".encode("ascii"))
        for check_id in PROBE_CHECK_IDS[motion_mode]
    }


def _coordinates() -> dict[str, str]:
    constants = {
        "operating_system": "macos",
        "operating_system_version": "27.0.1",
        "operating_system_build": "26A434",
        "architecture": "arm64",
        "safari_version": "27.0.1",
        "safari_build": "22625.1.29.11.28",
        "safari_bundle_identifier": "com.apple.Safari",
        "safaridriver_version": "safaridriver 22625.1.29.11.28",
    }
    return {
        name: constants.get(name, _digest(name.encode("ascii")))
        for name in ACCESSIBILITY_COORDINATE_FIELDS
    }


def _generate_ed25519_key(path: Path) -> None:
    _generate_key(path, key_type="ed25519")


def _generate_rsa_key(path: Path) -> None:
    _generate_key(path, key_type="rsa")


def _generate_key(path: Path, *, key_type: str) -> None:
    completed = subprocess.run(
        (
            str(_SSH_KEYGEN),
            "-q",
            "-t",
            key_type,
            "-N",
            "",
            "-f",
            str(path),
        ),
        check=False,
        close_fds=True,
        cwd=path.parent,
        env={"HOME": str(path.parent), "LANG": "C", "PATH": "/usr/bin:/bin"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10.0,
    )
    if completed.returncode != 0:
        raise RuntimeError("ephemeral OpenSSH fixture key generation failed")


def _canonical_public_key(path: Path) -> str:
    parts = path.read_text(encoding="ascii").strip().split(" ")
    return " ".join(parts[:2])


def _digest(raw: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


if __name__ == "__main__":
    unittest.main()
