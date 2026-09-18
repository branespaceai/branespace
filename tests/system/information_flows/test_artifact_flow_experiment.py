from __future__ import annotations

import os
import tempfile
import time
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.computer.supervisor import ComputerProviderSupervisorManager
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.support.computer.supervision.supervisor import _OPERATION_ID, _SupervisorFixture
from tests.system.information_flows import artifact_publication_experiment as publication_module
from tests.system.information_flows.artifact_flow_experiment import (
    ARTIFACT_GATE_PROTOCOL_ID,
    ARTIFACT_PORT_ID,
    ARTIFACT_SET_SUBJECT_ID,
    ARTIFACT_TEXT_PROTOCOL_ID,
    ArtifactFlowAuthority,
    ArtifactGateDeclaration,
    ArtifactGateRuntime,
    ArtifactGateVerdict,
    ArtifactOperatorDeclaration,
    ArtifactOperatorRuntime,
    ArtifactProcessingProfile,
    ArtifactSourceDeclaration,
    ArtifactSourceRuntime,
    ArtifactStageSelection,
    ArtifactTextFile,
    ArtifactTextSubject,
    DynamicStagedCapturePolicy,
    StagedFileDeclaration,
    prepare_artifact_flow,
)
from tests.system.information_flows.artifact_publication_experiment import (
    ArtifactPublicationError,
    publish_approved_artifact_set,
)

_SOURCE_ID = "test.flow.source.private_staging_tree"
_SOURCE_REVISION = "sha256:" + "a" * 64
_LINK_FILTER_ID = "test.flow.operator.artifact_link_filter"
_LINK_FILTER_REVISION = "sha256:" + "b" * 64
_NEWLINE_ID = "test.flow.operator.final_newline"
_NEWLINE_REVISION = "sha256:" + "c" * 64
_GATE_ID = "test.flow.gate.artifact_declared_text_publication"
_GATE_REVISION = "sha256:" + "d" * 64
_CONFIGURATION_DIGEST = "sha256:" + "e" * 64
_PRIVATE_FAILURE = "artifact-private-failure-7092c0"

_README_ORIGINAL = b"Guide https://example.invalid/docs"
_APP_ORIGINAL = b"print('http://example.invalid')"
_BINARY_ORIGINAL = b"\x00http://binary.example\xff"
_SCRIPT_ORIGINAL = b"#!/bin/sh\necho https://script.example\n"


class ArtifactFlowExperimentTests(unittest.TestCase):
    def test_private_staging_tree_flows_through_immutable_artifact_generations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = root / "stage"
            store = self._object_store(root)
            calls: list[str] = []

            def produce() -> Path:
                calls.append("source")
                self._write_stage(stage)
                return stage

            def remove_links(subject: ArtifactTextSubject) -> ArtifactTextSubject:
                calls.append("links")
                self.assertEqual(
                    tuple(item.relative_path for item in subject.files),
                    ("README.md", "src/app.py"),
                )
                return ArtifactTextSubject(
                    tuple(
                        ArtifactTextFile(
                            item.relative_path,
                            item.text.replace(
                                "https://example.invalid/docs",
                                "[link removed]",
                            ).replace("http://example.invalid", "[link removed]"),
                        )
                        for item in subject.files
                    )
                )

            def ensure_newline(subject: ArtifactTextSubject) -> ArtifactTextSubject:
                calls.append("newline")
                return ArtifactTextSubject(
                    tuple(
                        ArtifactTextFile(
                            item.relative_path,
                            item.text if item.text.endswith("\n") else item.text + "\n",
                        )
                        for item in subject.files
                    )
                )

            def gate(subject: ArtifactTextSubject) -> ArtifactGateVerdict:
                calls.append("gate")
                combined = "".join(item.text for item in subject.files)
                return (
                    ArtifactGateVerdict.ALLOW
                    if "http://" not in combined and "https://" not in combined
                    else ArtifactGateVerdict.DENY
                )

            def unselected_bomb(_subject: ArtifactTextSubject) -> ArtifactTextSubject:
                self.fail("an unselected artifact operator received content")

            prepared = self._prepare(
                source=ArtifactSourceRuntime(_SOURCE_ID, _SOURCE_REVISION, produce),
                store=store,
                declarations=(self._newline_declaration(), self._link_declaration()),
                runtimes=(
                    ArtifactOperatorRuntime(
                        _NEWLINE_ID,
                        _NEWLINE_REVISION,
                        ensure_newline,
                    ),
                    ArtifactOperatorRuntime(
                        "test.flow.operator.unselected_artifact",
                        "sha256:" + "f" * 64,
                        unselected_bomb,
                    ),
                    ArtifactOperatorRuntime(
                        _LINK_FILTER_ID,
                        _LINK_FILTER_REVISION,
                        remove_links,
                    ),
                ),
                profile=self._profile(),
                gate=gate,
            )
            self.assertEqual(calls, [])
            self.assertEqual(
                [item.operator_id for item in prepared.plan.stages],
                [_LINK_FILTER_ID, _NEWLINE_ID],
            )

            result = prepared.evaluate()

            self.assertEqual(calls, ["source", "links", "newline", "gate"])
            self.assertEqual(result.state, "approved")
            self.assertEqual(result.final_generation, 2)
            self.assertEqual(
                [item.status for item in result.stage_outcomes],
                ["succeeded", "succeeded"],
            )
            self.assertIsNotNone(result.approved_artifacts)
            final = {item.relative_path: item for item in result.approved_artifacts.entries}
            self.assertEqual(
                store.get(ObjectId(final["README.md"].object_id)),
                b"Guide [link removed]\n",
            )
            self.assertEqual(
                store.get(ObjectId(final["src/app.py"].object_id)),
                b"print('[link removed]')\n",
            )
            self.assertEqual(
                store.get(ObjectId(final["assets/logo.bin"].object_id)),
                _BINARY_ORIGINAL,
            )
            self.assertEqual(
                store.get(ObjectId(final["scripts/build.sh"].object_id)),
                _SCRIPT_ORIGINAL,
            )
            self.assertFalse(final["assets/logo.bin"].executable)
            self.assertTrue(final["scripts/build.sh"].executable)

            original_ids = {
                "README.md": ObjectId.from_bytes(_README_ORIGINAL),
                "src/app.py": ObjectId.from_bytes(_APP_ORIGINAL),
                "assets/logo.bin": ObjectId.from_bytes(_BINARY_ORIGINAL),
                "scripts/build.sh": ObjectId.from_bytes(_SCRIPT_ORIGINAL),
            }
            for relative_path, object_id in original_ids.items():
                self.assertEqual(
                    store.get(object_id),
                    {
                        "README.md": _README_ORIGINAL,
                        "src/app.py": _APP_ORIGINAL,
                        "assets/logo.bin": _BINARY_ORIGINAL,
                        "scripts/build.sh": _SCRIPT_ORIGINAL,
                    }[relative_path],
                )
            self.assertEqual((stage / "README.md").read_bytes(), _README_ORIGINAL)
            self.assertEqual((stage / "src" / "app.py").read_bytes(), _APP_ORIGINAL)
            self.assertNotIn(_README_ORIGINAL.decode(), repr(result))
            self.assertNotIn(_APP_ORIGINAL.decode(), repr(prepared.plan))

    def test_real_supervised_producer_yields_dynamic_name_then_publishes_xn(self) -> None:
        fixture = _SupervisorFixture(real_subprocess_execution=True)
        manager: ComputerProviderSupervisorManager | None = None
        try:
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                stage = root / "host-owned-stage"
                publication_parent = root / "publication"
                stage.mkdir(mode=0o700)
                publication_parent.mkdir(mode=0o700)
                store = self._object_store(root)
                calls: list[str] = []

                manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
                proxy = manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
                lease = proxy.freeze_for_operation(_OPERATION_ID)
                request = ComputerExecutionRequest.from_payload(
                    {
                        "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
                        "executable": "/bin/sh",
                        "arguments": [
                            "-c",
                            (
                                'set -eu; umask 077; name="generated-$$.txt"; '
                                'printf "%s\\n" "Visit https://example.invalid/docs" '
                                '> "$name"'
                            ),
                        ],
                        "cwd": os.fspath(stage),
                    },
                    contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                )

                def produce() -> Path:
                    calls.append("computer")
                    response = lease.invoke(
                        request=request,
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                    self.assertEqual(response.outcome, "completed")
                    self.assertEqual(
                        dict(response.payload["termination"]),
                        {"kind": "exit_code", "code": 0},
                    )
                    return stage

                def remove_links(subject: ArtifactTextSubject) -> ArtifactTextSubject:
                    calls.append("links")
                    return ArtifactTextSubject(
                        tuple(
                            ArtifactTextFile(
                                item.relative_path,
                                item.text.replace(
                                    "https://example.invalid/docs",
                                    "[link removed]",
                                ),
                            )
                            for item in subject.files
                        )
                    )

                def ensure_newline(subject: ArtifactTextSubject) -> ArtifactTextSubject:
                    calls.append("newline")
                    return ArtifactTextSubject(
                        tuple(
                            ArtifactTextFile(
                                item.relative_path,
                                item.text if item.text.endswith("\n") else item.text + "\n",
                            )
                            for item in subject.files
                        )
                    )

                def gate(subject: ArtifactTextSubject) -> ArtifactGateVerdict:
                    calls.append("gate")
                    text = "".join(item.text for item in subject.files)
                    return (
                        ArtifactGateVerdict.ALLOW
                        if "http://" not in text and "https://" not in text
                        else ArtifactGateVerdict.DENY
                    )

                prepared = self._prepare(
                    source=ArtifactSourceRuntime(_SOURCE_ID, _SOURCE_REVISION, produce),
                    store=store,
                    declarations=(self._link_declaration(), self._newline_declaration()),
                    runtimes=(
                        ArtifactOperatorRuntime(
                            _LINK_FILTER_ID,
                            _LINK_FILTER_REVISION,
                            remove_links,
                        ),
                        ArtifactOperatorRuntime(
                            _NEWLINE_ID,
                            _NEWLINE_REVISION,
                            ensure_newline,
                        ),
                    ),
                    profile=self._profile(),
                    gate=gate,
                    staged_files=(),
                    dynamic_capture_policy=DynamicStagedCapturePolicy(
                        policy_id="test.flow.capture.one_utf8_file.v1",
                        policy_revision="sha256:" + "2" * 64,
                        exact_file_count=1,
                        content_kind="text.utf8",
                    ),
                )
                self.assertEqual(calls, [])
                self.assertEqual(tuple(stage.iterdir()), ())

                result = prepared.evaluate()

                self.assertEqual(calls, ["computer", "links", "newline", "gate"])
                self.assertEqual(result.state, "approved")
                self.assertIsNotNone(result.approved_artifacts)
                assert result.approved_artifacts is not None
                self.assertEqual(len(result.approved_artifacts.entries), 1)
                dynamic_name = result.approved_artifacts.entries[0].relative_path
                self.assertRegex(dynamic_name, r"^generated-[1-9][0-9]*\.txt$")
                self.assertEqual(
                    (stage / dynamic_name).read_bytes(),
                    b"Visit https://example.invalid/docs\n",
                )

                published = publish_approved_artifact_set(
                    flow_result=result,
                    object_store=store,
                    publication_parent=publication_parent,
                    leaf_name="approved-generation",
                )
                published_file = published / dynamic_name
                self.assertEqual(published_file.read_bytes(), b"Visit [link removed]\n")
                self.assertNotEqual(
                    os.stat(stage / dynamic_name).st_ino,
                    os.stat(published_file).st_ino,
                )
                self.assertEqual(
                    tuple(path.name for path in publication_parent.iterdir()),
                    ("approved-generation",),
                )
                with self.assertRaisesRegex(
                    ArtifactPublicationError,
                    "publication_target_exists",
                ):
                    publish_approved_artifact_set(
                        flow_result=result,
                        object_store=store,
                        publication_parent=publication_parent,
                        leaf_name="approved-generation",
                    )
                self.assertEqual(published_file.read_bytes(), b"Visit [link removed]\n")

                def rename_then_raise(
                    *,
                    parent_descriptor: int,
                    source_name: str,
                    destination_name: str,
                    function: object,
                    flag: int,
                ) -> bool:
                    del function, flag
                    os.rename(
                        source_name,
                        destination_name,
                        src_dir_fd=parent_descriptor,
                        dst_dir_fd=parent_descriptor,
                    )
                    raise OSError("private post-rename failure")

                with (
                    patch.object(
                        publication_module,
                        "_rename_no_replace",
                        side_effect=rename_then_raise,
                    ),
                    self.assertRaises(ArtifactPublicationError) as raised,
                ):
                    publish_approved_artifact_set(
                        flow_result=result,
                        object_store=store,
                        publication_parent=publication_parent,
                        leaf_name="ambiguous-generation",
                    )
                self.assertEqual(raised.exception.reason_code, "publication_outcome_unknown")
                self.assertEqual(
                    (publication_parent / "ambiguous-generation" / dynamic_name).read_bytes(),
                    b"Visit [link removed]\n",
                )
                self.assertNotIn("private post-rename failure", repr(raised.exception))
        finally:
            if manager is not None:
                manager.close()
            fixture.close()

    def test_unsafe_or_undeclared_staging_entries_fail_before_operators(self) -> None:
        invalid_capture_declarations: tuple[object, ...] = (
            StagedFileDeclaration("a//b", "text.utf8"),
            StagedFileDeclaration("a/./b", "text.utf8"),
            StagedFileDeclaration("a/", "text.utf8"),
            DynamicStagedCapturePolicy(True, "revision", 1, "text.utf8"),
        )
        for invalid in invalid_capture_declarations:
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                calls: list[str] = []
                with self.assertRaisesRegex(
                    ValueError,
                    "staged_file_path_invalid|dynamic_capture_policy_invalid",
                ):
                    self._prepare(
                        source=ArtifactSourceRuntime(
                            _SOURCE_ID,
                            _SOURCE_REVISION,
                            self._recording_path_source(calls, root / "stage"),
                        ),
                        store=self._object_store(root),
                        declarations=(),
                        runtimes=(),
                        profile=replace(self._profile(), stages=()),
                        gate=lambda _subject: ArtifactGateVerdict.ALLOW,
                        stage_grants=(),
                        staged_files=(invalid,) if type(invalid) is StagedFileDeclaration else (),
                        dynamic_capture_policy=(
                            invalid if type(invalid) is DynamicStagedCapturePolicy else None
                        ),
                    )
                self.assertEqual(calls, [])

        for mutation in ("symlink", "hardlink", "undeclared", "many-directories"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                stage = root / "stage"
                store = self._object_store(root)
                calls: list[str] = []

                prepared = self._prepare(
                    source=ArtifactSourceRuntime(
                        _SOURCE_ID,
                        _SOURCE_REVISION,
                        self._mutating_source(calls, root, stage, mutation),
                    ),
                    store=store,
                    declarations=(self._link_declaration(),),
                    runtimes=(
                        ArtifactOperatorRuntime(
                            _LINK_FILTER_ID,
                            _LINK_FILTER_REVISION,
                            self._recording_identity_operator(calls),
                        ),
                    ),
                    profile=replace(self._profile(), stages=self._profile().stages[:1]),
                    gate=self._recording_allow_gate(calls),
                    stage_grants=self._stage_grants()[:1],
                )
                result = prepared.evaluate()

                self.assertEqual(calls, ["source"])
                self.assertEqual(result.state, "withheld")
                self.assertEqual(result.reason_code, "source_capture_invalid")
                self.assertIsNone(result.approved_artifacts)

    def test_operator_failure_is_sanitized_and_never_mutates_staging_tree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = root / "stage"
            calls: list[str] = []

            def produce() -> Path:
                calls.append("source")
                self._write_stage(stage)
                return stage

            def fail(_subject: ArtifactTextSubject) -> ArtifactTextSubject:
                calls.append("operator")
                raise RuntimeError(f"failed with {_PRIVATE_FAILURE}")

            def later(subject: ArtifactTextSubject) -> ArtifactTextSubject:
                calls.append("later")
                return subject

            def gate(_subject: ArtifactTextSubject) -> ArtifactGateVerdict:
                calls.append("gate")
                return ArtifactGateVerdict.ALLOW

            prepared = self._prepare(
                source=ArtifactSourceRuntime(_SOURCE_ID, _SOURCE_REVISION, produce),
                store=self._object_store(root),
                declarations=(self._link_declaration(), self._newline_declaration()),
                runtimes=(
                    ArtifactOperatorRuntime(_LINK_FILTER_ID, _LINK_FILTER_REVISION, fail),
                    ArtifactOperatorRuntime(_NEWLINE_ID, _NEWLINE_REVISION, later),
                ),
                profile=self._profile(),
                gate=gate,
            )
            result = prepared.evaluate()

            self.assertEqual(calls, ["source", "operator"])
            self.assertEqual(result.state, "withheld")
            self.assertEqual(result.reason_code, "operator_failed")
            self.assertIsNone(result.approved_artifacts)
            self.assertNotIn(_PRIVATE_FAILURE, repr(result))
            self.assertEqual((stage / "README.md").read_bytes(), _README_ORIGINAL)
            with self.assertRaisesRegex(RuntimeError, "artifact_flow_already_evaluated"):
                prepared.evaluate()

    def test_final_gate_denial_or_failure_withholds_the_candidate_set(self) -> None:
        cases: tuple[tuple[str, Callable[[ArtifactTextSubject], object], str], ...] = (
            ("denied", lambda _subject: ArtifactGateVerdict.DENY, "gate_denied"),
            ("invalid", lambda _subject: "allow", "gate_result_invalid"),
            (
                "failed",
                lambda _subject: (_ for _ in ()).throw(RuntimeError(_PRIVATE_FAILURE)),
                "gate_failed",
            ),
        )
        for label, gate, reason in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                stage = root / "stage"
                store = self._object_store(root)
                calls: list[str] = []

                prepared = self._prepare(
                    source=ArtifactSourceRuntime(
                        _SOURCE_ID,
                        _SOURCE_REVISION,
                        self._writing_source(calls, stage),
                    ),
                    store=store,
                    declarations=(),
                    runtimes=(),
                    profile=replace(self._profile(), stages=()),
                    gate=self._recording_gate(calls, gate),
                    stage_grants=(),
                )
                result = prepared.evaluate()

                self.assertEqual(calls, ["source", "gate"])
                self.assertEqual(result.state, "withheld")
                self.assertEqual(result.reason_code, reason)
                self.assertIsNone(result.approved_artifacts)
                self.assertNotIn(_PRIVATE_FAILURE, repr(result))
                self.assertEqual((stage / "README.md").read_bytes(), _README_ORIGINAL)
                publication_parent = root / "must-not-be-created"
                with self.assertRaisesRegex(
                    ArtifactPublicationError,
                    "artifact_flow_result_withheld",
                ):
                    publish_approved_artifact_set(
                        flow_result=result,
                        object_store=store,
                        publication_parent=publication_parent,
                        leaf_name="forbidden-generation",
                    )
                self.assertFalse(publication_parent.exists())

    def _prepare(
        self,
        *,
        source: ArtifactSourceRuntime,
        store: LocalObjectStore,
        declarations: tuple[ArtifactOperatorDeclaration, ...],
        runtimes: tuple[ArtifactOperatorRuntime, ...],
        profile: ArtifactProcessingProfile,
        gate: Callable[[ArtifactTextSubject], object],
        stage_grants: tuple[tuple[str, str, str], ...] | None = None,
        staged_files: tuple[StagedFileDeclaration, ...] | None = None,
        dynamic_capture_policy: DynamicStagedCapturePolicy | None = None,
    ):
        return prepare_artifact_flow(
            source_declaration=ArtifactSourceDeclaration(
                source_id=_SOURCE_ID,
                runtime_revision=_SOURCE_REVISION,
                supported_ports=(ARTIFACT_PORT_ID,),
                staged_files=self._staged_files() if staged_files is None else staged_files,
                dynamic_capture_policy=dynamic_capture_policy,
            ),
            source_runtime=source,
            operator_declarations=declarations,
            operator_runtimes=runtimes,
            profile=profile,
            gate_declaration=ArtifactGateDeclaration(
                gate_id=_GATE_ID,
                runtime_revision=_GATE_REVISION,
                port_id=ARTIFACT_PORT_ID,
                protocol_id=ARTIFACT_GATE_PROTOCOL_ID,
                subject_id=ARTIFACT_SET_SUBJECT_ID,
            ),
            gate_runtime=ArtifactGateRuntime(_GATE_ID, _GATE_REVISION, gate),
            authority=ArtifactFlowAuthority(
                operation_id="test.flow.operation.artifact_publication",
                stage_grants=self._stage_grants() if stage_grants is None else stage_grants,
                gate_grant=(_GATE_ID, _GATE_REVISION),
            ),
            object_store=store,
        )

    @staticmethod
    def _profile() -> ArtifactProcessingProfile:
        return ArtifactProcessingProfile(
            profile_id="test.flow.profile.artifact_private",
            profile_revision="sha256:" + "1" * 64,
            port_id=ARTIFACT_PORT_ID,
            stages=(
                ArtifactStageSelection(
                    "remove-links",
                    _LINK_FILTER_ID,
                    _LINK_FILTER_REVISION,
                    _CONFIGURATION_DIGEST,
                ),
                ArtifactStageSelection(
                    "final-newline",
                    _NEWLINE_ID,
                    _NEWLINE_REVISION,
                    _CONFIGURATION_DIGEST,
                ),
            ),
        )

    @staticmethod
    def _stage_grants() -> tuple[tuple[str, str, str], ...]:
        return (
            ("remove-links", _LINK_FILTER_ID, _LINK_FILTER_REVISION),
            ("final-newline", _NEWLINE_ID, _NEWLINE_REVISION),
        )

    @staticmethod
    def _link_declaration() -> ArtifactOperatorDeclaration:
        return ArtifactOperatorDeclaration(
            _LINK_FILTER_ID,
            _LINK_FILTER_REVISION,
            ARTIFACT_PORT_ID,
            ARTIFACT_TEXT_PROTOCOL_ID,
            ARTIFACT_SET_SUBJECT_ID,
        )

    @staticmethod
    def _newline_declaration() -> ArtifactOperatorDeclaration:
        return ArtifactOperatorDeclaration(
            _NEWLINE_ID,
            _NEWLINE_REVISION,
            ARTIFACT_PORT_ID,
            ARTIFACT_TEXT_PROTOCOL_ID,
            ARTIFACT_SET_SUBJECT_ID,
        )

    @staticmethod
    def _staged_files() -> tuple[StagedFileDeclaration, ...]:
        return (
            StagedFileDeclaration("README.md", "text.utf8"),
            StagedFileDeclaration("src/app.py", "text.utf8"),
            StagedFileDeclaration("assets/logo.bin", "binary.opaque"),
            StagedFileDeclaration("scripts/build.sh", "binary.opaque"),
        )

    @staticmethod
    def _write_stage(stage: Path) -> None:
        stage.mkdir(mode=0o700)
        for directory in (stage / "src", stage / "assets", stage / "scripts"):
            directory.mkdir(mode=0o700)
        files = {
            stage / "README.md": (_README_ORIGINAL, 0o600),
            stage / "src" / "app.py": (_APP_ORIGINAL, 0o600),
            stage / "assets" / "logo.bin": (_BINARY_ORIGINAL, 0o600),
            stage / "scripts" / "build.sh": (_SCRIPT_ORIGINAL, 0o700),
        }
        for path, (content, mode) in files.items():
            path.write_bytes(content)
            path.chmod(mode)

    @staticmethod
    def _recording_gate(
        calls: list[str],
        gate: Callable[[ArtifactTextSubject], object],
    ) -> Callable[[ArtifactTextSubject], object]:
        def tracked(subject: ArtifactTextSubject) -> object:
            calls.append("gate")
            return gate(subject)

        return tracked

    @classmethod
    def _writing_source(cls, calls: list[str], stage: Path) -> Callable[[], Path]:
        def produce() -> Path:
            calls.append("source")
            cls._write_stage(stage)
            return stage

        return produce

    @classmethod
    def _mutating_source(
        cls,
        calls: list[str],
        root: Path,
        stage: Path,
        mutation: str,
    ) -> Callable[[], Path]:
        def produce() -> Path:
            calls.append("source")
            cls._write_stage(stage)
            target = root / "outside"
            if mutation == "symlink":
                target.write_bytes(b"outside")
                target.chmod(0o600)
                (stage / "README.md").unlink()
                (stage / "README.md").symlink_to(target)
            elif mutation == "hardlink":
                target.write_bytes(_README_ORIGINAL)
                target.chmod(0o600)
                (stage / "README.md").unlink()
                os.link(target, stage / "README.md")
            elif mutation == "undeclared":
                extra = stage / "unexpected.txt"
                extra.write_bytes(b"unexpected")
                extra.chmod(0o600)
            else:
                for ordinal in range(129):
                    (stage / f"empty-{ordinal:03d}").mkdir(mode=0o700)
            return stage

        return produce

    @staticmethod
    def _recording_identity_operator(
        calls: list[str],
    ) -> Callable[[ArtifactTextSubject], ArtifactTextSubject]:
        def operator(subject: ArtifactTextSubject) -> ArtifactTextSubject:
            calls.append("operator")
            return subject

        return operator

    @staticmethod
    def _recording_allow_gate(
        calls: list[str],
    ) -> Callable[[ArtifactTextSubject], ArtifactGateVerdict]:
        def gate(_subject: ArtifactTextSubject) -> ArtifactGateVerdict:
            calls.append("gate")
            return ArtifactGateVerdict.ALLOW

        return gate

    @staticmethod
    def _recording_path_source(calls: list[str], path: Path) -> Callable[[], Path]:
        def source() -> Path:
            calls.append("source")
            return path

        return source

    @staticmethod
    def _object_store(root: Path) -> LocalObjectStore:
        object_root = root / "objects"
        object_root.mkdir(mode=0o700)
        return LocalObjectStore(root=object_root)


if __name__ == "__main__":
    unittest.main()
