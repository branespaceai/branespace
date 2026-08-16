"""Test-only staged-artifact construction-flow experiment.

The source is a private test-owned staging tree, not a current agent/computer
artifact seam.  ``test.flow.*`` values are feasibility vocabulary only.  An
approved result is not a durable ``core.artifact`` or a publication operation.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NoReturn

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.system.information_flows.artifact_capture_experiment import (
    _MAX_FILE_BYTES,
    _MAX_TOTAL_BYTES,
    ArtifactEntry,
    ArtifactSetSubject,
    DynamicStagedCapturePolicy,
    StagedFileDeclaration,
    _artifact_set,
    _validate_declarations,
    _validate_dynamic_capture_policy,
    capture_dynamic_staged_artifact_set,
    capture_staged_artifact_set,
)
from tests.system.information_flows.linear_flow_experiment import (
    FlowEvaluationFailure,
    FlowGateVerdict,
    LinearFlowStage,
    LinearFlowStageOutcome,
    PreparedLinearFlow,
)

ARTIFACT_PORT_ID = "test.flow.artifacts.before_publish.v1"
ARTIFACT_SET_SUBJECT_ID = "test.flow.immutable_artifact_set.v1"
ARTIFACT_TEXT_PROTOCOL_ID = "test.flow.artifact_text_replace.v1"
ARTIFACT_GATE_PROTOCOL_ID = "test.flow.artifact_declared_text_gate.v1"


class ArtifactFlowPreparationError(ValueError):
    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


ArtifactGateVerdict = FlowGateVerdict


@dataclass(frozen=True, slots=True)
class ArtifactSourceDeclaration:
    source_id: str
    runtime_revision: str
    supported_ports: tuple[str, ...]
    staged_files: tuple[StagedFileDeclaration, ...]
    dynamic_capture_policy: DynamicStagedCapturePolicy | None = None


@dataclass(frozen=True, slots=True)
class ArtifactSourceRuntime:
    source_id: str
    runtime_revision: str
    produce_staging_root: Callable[[], Path] = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True, repr=False)
class ArtifactTextFile:
    relative_path: str
    text: str

    def __repr__(self) -> str:
        return f"<test artifact text path={self.relative_path!r}: redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class ArtifactTextSubject:
    files: tuple[ArtifactTextFile, ...]

    def __repr__(self) -> str:
        return f"<test artifact text subject files={len(self.files)}: redacted>"


@dataclass(frozen=True, slots=True)
class ArtifactOperatorDeclaration:
    operator_id: str
    runtime_revision: str
    port_id: str
    protocol_id: str
    subject_id: str


@dataclass(frozen=True, slots=True)
class ArtifactOperatorRuntime:
    operator_id: str
    runtime_revision: str
    transform: Callable[[ArtifactTextSubject], ArtifactTextSubject] = field(
        repr=False,
        compare=False,
    )


@dataclass(frozen=True, slots=True)
class ArtifactStageSelection:
    stage_id: str
    operator_id: str
    runtime_revision: str
    configuration_digest: str


@dataclass(frozen=True, slots=True)
class ArtifactProcessingProfile:
    profile_id: str
    profile_revision: str
    port_id: str
    stages: tuple[ArtifactStageSelection, ...]


@dataclass(frozen=True, slots=True)
class ArtifactGateRuntime:
    gate_id: str
    runtime_revision: str
    decide: Callable[[ArtifactTextSubject], ArtifactGateVerdict] = field(
        repr=False,
        compare=False,
    )


@dataclass(frozen=True, slots=True)
class ArtifactGateDeclaration:
    gate_id: str
    runtime_revision: str
    port_id: str
    protocol_id: str
    subject_id: str


@dataclass(frozen=True, slots=True)
class ArtifactFlowAuthority:
    operation_id: str
    stage_grants: tuple[tuple[str, str, str], ...]
    gate_grant: tuple[str, str]


@dataclass(frozen=True, slots=True)
class SealedArtifactStage:
    ordinal: int
    stage_id: str
    operator_id: str
    runtime_revision: str
    configuration_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class SealedArtifactFlowPlan:
    source_id: str
    source_runtime_revision: str
    profile_id: str
    profile_revision: str
    operation_id: str
    stages: tuple[SealedArtifactStage, ...]
    gate_id: str
    gate_runtime_revision: str
    plan_digest: str

    def __repr__(self) -> str:
        return f"<sealed test artifact flow digest={self.plan_digest} stages={len(self.stages)}>"


ArtifactStageOutcome = LinearFlowStageOutcome


@dataclass(frozen=True, slots=True, repr=False)
class ArtifactFlowResult:
    state: str
    reason_code: str | None
    approved_artifacts: ArtifactSetSubject | None
    final_generation: int | None
    stage_outcomes: tuple[ArtifactStageOutcome, ...]

    def __post_init__(self) -> None:
        if self.state == "approved":
            if self.reason_code is not None or self.approved_artifacts is None:
                raise ValueError("approved artifact flow result is inconsistent")
        elif self.state == "withheld":
            if self.reason_code is None or self.approved_artifacts is not None:
                raise ValueError("withheld artifact flow result is inconsistent")
        else:
            raise ValueError("artifact flow result state is invalid")

    def __repr__(self) -> str:
        return (
            "<test artifact flow result "
            f"state={self.state} reason={self.reason_code!r} "
            f"stages={len(self.stage_outcomes)}>"
        )


class PreparedArtifactFlow:
    __slots__ = "_linear", "plan"

    def __init__(
        self,
        *,
        plan: SealedArtifactFlowPlan,
        source: ArtifactSourceRuntime,
        staged_files: tuple[StagedFileDeclaration, ...],
        dynamic_capture_policy: DynamicStagedCapturePolicy | None,
        operators: tuple[ArtifactOperatorRuntime, ...],
        gate: ArtifactGateRuntime,
        object_store: LocalObjectStore,
    ) -> None:
        self.plan = plan
        self._linear = PreparedLinearFlow(
            source=_artifact_source(
                source,
                staged_files,
                dynamic_capture_policy,
                object_store,
            ),
            stages=tuple(
                LinearFlowStage(
                    ordinal=stage.ordinal,
                    stage_id=stage.stage_id,
                    operator_id=stage.operator_id,
                    transform=_artifact_transform(runtime, object_store),
                )
                for stage, runtime in zip(plan.stages, operators, strict=True)
            ),
            gate=_artifact_gate(gate, object_store),
            exact_subject_type=ArtifactSetSubject,
        )

    def evaluate(self) -> ArtifactFlowResult:
        try:
            result = self._linear.evaluate()
        except RuntimeError as error:
            if str(error) == "linear_flow_already_evaluated":
                raise RuntimeError("artifact_flow_already_evaluated") from None
            raise
        return ArtifactFlowResult(
            state="approved" if result.state == "released" else "withheld",
            reason_code=result.reason_code,
            approved_artifacts=result.released_subject,
            final_generation=result.final_generation,
            stage_outcomes=result.stage_outcomes,
        )


def prepare_artifact_flow(
    *,
    source_declaration: ArtifactSourceDeclaration,
    source_runtime: ArtifactSourceRuntime,
    operator_declarations: tuple[ArtifactOperatorDeclaration, ...],
    operator_runtimes: tuple[ArtifactOperatorRuntime, ...],
    profile: ArtifactProcessingProfile,
    gate_declaration: ArtifactGateDeclaration,
    gate_runtime: ArtifactGateRuntime,
    authority: ArtifactFlowAuthority,
    object_store: LocalObjectStore,
) -> PreparedArtifactFlow:
    if type(source_declaration) is not ArtifactSourceDeclaration:
        _reject("source_declaration_invalid")
    if type(source_runtime) is not ArtifactSourceRuntime:
        _reject("source_runtime_invalid")
    if type(profile) is not ArtifactProcessingProfile:
        _reject("profile_invalid")
    if type(gate_declaration) is not ArtifactGateDeclaration:
        _reject("gate_declaration_invalid")
    if type(gate_runtime) is not ArtifactGateRuntime:
        _reject("gate_runtime_invalid")
    if type(authority) is not ArtifactFlowAuthority:
        _reject("authority_invalid")
    if type(object_store) is not LocalObjectStore:
        _reject("object_store_invalid")
    if type(profile.stages) is not tuple or any(
        type(stage) is not ArtifactStageSelection for stage in profile.stages
    ):
        _reject("profile_stages_invalid")
    if len({stage.stage_id for stage in profile.stages}) != len(profile.stages):
        _reject("profile_stage_duplicate")
    if profile.port_id != ARTIFACT_PORT_ID:
        _reject("profile_port_mismatch")
    if profile.stages and ARTIFACT_PORT_ID not in source_declaration.supported_ports:
        _reject("source_port_closed")
    _validate_capture_declaration(source_declaration)
    if (
        source_runtime.source_id != source_declaration.source_id
        or source_runtime.runtime_revision != source_declaration.runtime_revision
    ):
        _reject("source_runtime_identity_mismatch")
    _require_arity(source_runtime.produce_staging_root, 0, "source_runtime_invalid")
    if type(operator_declarations) is not tuple or any(
        type(item) is not ArtifactOperatorDeclaration for item in operator_declarations
    ):
        _reject("operator_declaration_invalid")
    if type(operator_runtimes) is not tuple or any(
        type(item) is not ArtifactOperatorRuntime for item in operator_runtimes
    ):
        _reject("operator_runtime_invalid")

    declarations = _unique_operators(operator_declarations, "operator_ambiguous")
    runtimes = _unique_operators(operator_runtimes, "operator_runtime_ambiguous")
    selected_runtimes: list[ArtifactOperatorRuntime] = []
    sealed_stages: list[SealedArtifactStage] = []
    for ordinal, selection in enumerate(profile.stages, start=1):
        identity = (selection.operator_id, selection.runtime_revision)
        declaration = declarations.get(identity)
        if declaration is None:
            _reject("operator_unknown")
        if (
            declaration.port_id != ARTIFACT_PORT_ID
            or declaration.protocol_id != ARTIFACT_TEXT_PROTOCOL_ID
            or declaration.subject_id != ARTIFACT_SET_SUBJECT_ID
        ):
            _reject("operator_incompatible")
        runtime = runtimes.get(identity)
        if runtime is None:
            _reject("operator_runtime_missing")
        if (selection.stage_id, *identity) not in authority.stage_grants:
            _reject("operator_authority_denied")
        _require_arity(runtime.transform, 1, "operator_runtime_invalid")
        selected_runtimes.append(runtime)
        sealed_stages.append(
            SealedArtifactStage(
                ordinal=ordinal,
                stage_id=selection.stage_id,
                operator_id=selection.operator_id,
                runtime_revision=selection.runtime_revision,
                configuration_digest=selection.configuration_digest,
            )
        )

    if (
        gate_declaration.port_id != ARTIFACT_PORT_ID
        or gate_declaration.protocol_id != ARTIFACT_GATE_PROTOCOL_ID
        or gate_declaration.subject_id != ARTIFACT_SET_SUBJECT_ID
    ):
        _reject("gate_incompatible")
    if (
        gate_runtime.gate_id != gate_declaration.gate_id
        or gate_runtime.runtime_revision != gate_declaration.runtime_revision
    ):
        _reject("gate_runtime_identity_mismatch")
    if authority.gate_grant != (
        gate_declaration.gate_id,
        gate_declaration.runtime_revision,
    ):
        _reject("gate_authority_denied")
    _require_arity(gate_runtime.decide, 1, "gate_runtime_invalid")
    plan_payload = {
        "source": [source_declaration.source_id, source_declaration.runtime_revision],
        "profile": [profile.profile_id, profile.profile_revision],
        "operation": authority.operation_id,
        "port": ARTIFACT_PORT_ID,
        "capture": _capture_plan_payload(source_declaration),
        "stages": [
            [
                stage.ordinal,
                stage.stage_id,
                stage.operator_id,
                stage.runtime_revision,
                stage.configuration_digest,
            ]
            for stage in sealed_stages
        ],
        "gate": [gate_declaration.gate_id, gate_declaration.runtime_revision],
        "failure_policy": "withhold",
    }
    digest = hashlib.sha256(
        json.dumps(plan_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return PreparedArtifactFlow(
        plan=SealedArtifactFlowPlan(
            source_id=source_declaration.source_id,
            source_runtime_revision=source_declaration.runtime_revision,
            profile_id=profile.profile_id,
            profile_revision=profile.profile_revision,
            operation_id=authority.operation_id,
            stages=tuple(sealed_stages),
            gate_id=gate_declaration.gate_id,
            gate_runtime_revision=gate_declaration.runtime_revision,
            plan_digest=digest,
        ),
        source=source_runtime,
        staged_files=source_declaration.staged_files,
        dynamic_capture_policy=source_declaration.dynamic_capture_policy,
        operators=tuple(selected_runtimes),
        gate=gate_runtime,
        object_store=object_store,
    )


def _text_subject(
    subject: ArtifactSetSubject,
    object_store: LocalObjectStore,
) -> ArtifactTextSubject:
    files: list[ArtifactTextFile] = []
    for entry in subject.entries:
        if entry.content_kind != "text.utf8":
            continue
        content = object_store.get(ObjectId(entry.object_id))
        if len(content) != entry.size_bytes:
            raise ValueError("artifact_object_size_mismatch")
        files.append(
            ArtifactTextFile(
                relative_path=entry.relative_path,
                text=content.decode("utf-8", errors="strict"),
            )
        )
    return ArtifactTextSubject(tuple(files))


def _replace_text(
    subject: ArtifactSetSubject,
    *,
    original: ArtifactTextSubject,
    replacement: ArtifactTextSubject,
    object_store: LocalObjectStore,
) -> ArtifactSetSubject:
    if type(replacement.files) is not tuple or any(
        type(item) is not ArtifactTextFile for item in replacement.files
    ):
        raise ValueError("artifact_replacement_invalid")
    if tuple(item.relative_path for item in replacement.files) != tuple(
        item.relative_path for item in original.files
    ):
        raise ValueError("artifact_replacement_inventory_changed")
    replacements = {item.relative_path: item.text for item in replacement.files}
    entries: list[ArtifactEntry] = []
    total = 0
    for entry in subject.entries:
        if entry.relative_path not in replacements:
            entries.append(entry)
            total += entry.size_bytes
            continue
        text = replacements[entry.relative_path]
        if type(text) is not str:
            raise ValueError("artifact_replacement_invalid")
        content = text.encode("utf-8")
        if len(content) > _MAX_FILE_BYTES:
            raise ValueError("artifact_replacement_over_limit")
        stored = object_store.put(content)
        entries.append(
            replace(
                entry,
                object_id=stored.object_id.value,
                size_bytes=stored.size_bytes,
            )
        )
        total += stored.size_bytes
    if total > _MAX_TOTAL_BYTES:
        raise ValueError("artifact_replacement_over_limit")
    return _artifact_set(tuple(entries))


def _validate_capture_declaration(declaration: ArtifactSourceDeclaration) -> None:
    dynamic = declaration.dynamic_capture_policy
    if dynamic is None:
        _validate_declarations(declaration.staged_files)
        return
    if declaration.staged_files:
        raise ValueError("source_capture_declaration_ambiguous")
    _validate_dynamic_capture_policy(dynamic)


def _capture_plan_payload(declaration: ArtifactSourceDeclaration) -> object:
    dynamic = declaration.dynamic_capture_policy
    if dynamic is None:
        return {
            "kind": "exact_files",
            "files": [[item.relative_path, item.content_kind] for item in declaration.staged_files],
        }
    return {
        "kind": "dynamic_policy",
        "policy_id": dynamic.policy_id,
        "policy_revision": dynamic.policy_revision,
        "exact_file_count": dynamic.exact_file_count,
        "content_kind": dynamic.content_kind,
    }


def _unique_operators(values: tuple[object, ...], reason: str) -> dict[tuple[str, str], object]:
    indexed: dict[tuple[str, str], object] = {}
    for value in values:
        identity = (value.operator_id, value.runtime_revision)
        if identity in indexed:
            _reject(reason)
        indexed[identity] = value
    return indexed


def _require_arity(handler: Callable[..., object], arity: int, reason: str) -> None:
    try:
        parameters = tuple(inspect.signature(handler).parameters.values())
    except TypeError, ValueError:
        _reject(reason)
    if len(parameters) != arity or any(
        parameter.kind
        not in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
        for parameter in parameters
    ):
        _reject(reason)


def _artifact_source(
    runtime: ArtifactSourceRuntime,
    declarations: tuple[StagedFileDeclaration, ...],
    dynamic_capture_policy: DynamicStagedCapturePolicy | None,
    object_store: LocalObjectStore,
) -> Callable[[], ArtifactSetSubject]:
    def yield_subject() -> ArtifactSetSubject:
        try:
            staging_root = runtime.produce_staging_root()
        except Exception:
            raise RuntimeError("test artifact source failed") from None
        if not isinstance(staging_root, Path):
            raise FlowEvaluationFailure("source_result_invalid")
        try:
            if dynamic_capture_policy is not None:
                return capture_dynamic_staged_artifact_set(
                    staging_root=staging_root,
                    policy=dynamic_capture_policy,
                    object_store=object_store,
                )
            return capture_staged_artifact_set(
                staging_root=staging_root,
                declarations=declarations,
                object_store=object_store,
            )
        except OSError, UnicodeError, ValueError:
            raise FlowEvaluationFailure("source_capture_invalid") from None

    return yield_subject


def _artifact_transform(
    runtime: ArtifactOperatorRuntime,
    object_store: LocalObjectStore,
) -> Callable[[ArtifactSetSubject], ArtifactSetSubject]:
    def transform(subject: ArtifactSetSubject) -> ArtifactSetSubject:
        view = _text_subject(subject, object_store)
        try:
            replacement = runtime.transform(view)
        except Exception:
            raise RuntimeError("test artifact operator failed") from None
        if type(replacement) is not ArtifactTextSubject:
            raise FlowEvaluationFailure("operator_result_invalid")
        try:
            return _replace_text(
                subject,
                original=view,
                replacement=replacement,
                object_store=object_store,
            )
        except UnicodeError, ValueError:
            raise FlowEvaluationFailure("operator_result_invalid") from None

    return transform


def _artifact_gate(
    runtime: ArtifactGateRuntime,
    object_store: LocalObjectStore,
) -> Callable[[ArtifactSetSubject], FlowGateVerdict]:
    def decide(subject: ArtifactSetSubject) -> FlowGateVerdict:
        try:
            return runtime.decide(_text_subject(subject, object_store))
        except Exception:
            raise RuntimeError("test artifact gate failed") from None

    return decide


def _reject(reason_code: str) -> NoReturn:
    raise ArtifactFlowPreparationError(reason_code)
