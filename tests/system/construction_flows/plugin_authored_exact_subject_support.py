from __future__ import annotations

import stat
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import (
    RUNTIME_ARTIFACT_DIRECTORY_NAME,
)
from branespace.app.services.construction_flows import (
    exact_subject_evidence as exact_subject_evidence_module,
)
from branespace.app.services.construction_flows.exact_subject_codec import (
    ExactConstructionSubjectCodec,
)
from branespace.app.services.construction_flows.exact_subjects import (
    ExactConstructionSubjectCandidate,
    ExactConstructionSubjectRequest,
)
from branespace.app.services.construction_flows.operator_bindings import (
    _bounded_wrapped_chain,
)
from branespace.app.services.extensions.runtime import PluginRuntimeOperationScopeRegistry
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionContractIdentity,
    Sha256Digest,
)
from tests.support.extensions.construction_operator_runtime import (
    GEOMETRY_CONTRACT_DIGEST,
    GEOMETRY_CONTRACT_ID,
    GEOMETRY_PLUGIN_ID,
    GEOMETRY_REQUEST_SCHEMA_ID,
    METADATA_CONTRACT_DIGEST,
    METADATA_CONTRACT_ID,
    METADATA_PLUGIN_ID,
    METADATA_PROVIDER_ID,
    METADATA_REQUEST_SCHEMA_ID,
)

_ADVERSARIAL_HANDLER_CALLS = 0


def _metadata_contract() -> ConstructionContractIdentity:
    return ConstructionContractIdentity(
        steward_id=METADATA_PLUGIN_ID,
        contract_id=METADATA_CONTRACT_ID,
        contract_digest=Sha256Digest(METADATA_CONTRACT_DIGEST),
    )


def _geometry_contract() -> ConstructionContractIdentity:
    return ConstructionContractIdentity(
        steward_id=GEOMETRY_PLUGIN_ID,
        contract_id=GEOMETRY_CONTRACT_ID,
        contract_digest=Sha256Digest(GEOMETRY_CONTRACT_DIGEST),
    )


def _metadata_request(
    *,
    classification: str,
    title: str,
    provider_ids: tuple[str, ...],
) -> ExactConstructionSubjectRequest:
    return ExactConstructionSubjectRequest(
        subject=ExactConstructionSubjectCandidate(
            subject_contract=_metadata_contract(),
            contract_schema_id=METADATA_REQUEST_SCHEMA_ID,
            payload={
                "schema_version": 1,
                "record": {
                    "classification": classification,
                    "title": title,
                },
            },
        ),
        operator_provider_ids=provider_ids,
    )


def _geometry_request(
    *,
    vertices: tuple[tuple[int, int, int], ...],
    provider_ids: tuple[str, ...],
) -> ExactConstructionSubjectRequest:
    return ExactConstructionSubjectRequest(
        subject=ExactConstructionSubjectCandidate(
            subject_contract=_geometry_contract(),
            contract_schema_id=GEOMETRY_REQUEST_SCHEMA_ID,
            payload={
                "schema_version": 1,
                "unit": "mm",
                "vertices": [list(vertex) for vertex in vertices],
            },
        ),
        operator_provider_ids=provider_ids,
    )


@contextmanager
def _after_next_encode(callback):
    original = ExactConstructionSubjectCodec.encode_request
    fired = [False]

    def encode(codec, snapshot, configuration):
        encoded = original(codec, snapshot, configuration)
        if not fired[0]:
            callback()
            fired[0] = True
        return encoded

    with patch.object(ExactConstructionSubjectCodec, "encode_request", new=encode):
        yield lambda: fired[0]


@contextmanager
def _after_next_decode(callback):
    original = ExactConstructionSubjectCodec.decode_response
    fired = [False]

    def decode(codec, payload):
        decoded = original(codec, payload)
        if not fired[0]:
            callback()
            fired[0] = True
        return decoded

    with patch.object(ExactConstructionSubjectCodec, "decode_response", new=decode):
        yield lambda: fired[0]


@contextmanager
def _drift_source_manifest_after_stage_admission(fixture):
    original_discovery = exact_subject_evidence_module.discover_source_plugins
    drifted = [False]

    def drift() -> None:
        drifted[0] = True

    def discover(source_roots):
        result = original_discovery(source_roots)
        if drifted[0]:
            matches = tuple(
                record for record in result.records if record.manifest.id == METADATA_PLUGIN_ID
            )
            if len(matches) != 1:
                raise AssertionError("expected one fresh metadata source record")
            selected = matches[0]
            changed = replace(
                selected, manifest=replace(selected.manifest, name="Drifted metadata source")
            )
            return replace(
                result,
                records=tuple(
                    changed if record is selected else record for record in result.records
                ),
            )
        return result

    with (
        patch.object(
            exact_subject_evidence_module,
            "discover_source_plugins",
            new=discover,
        ),
        _after_next_encode(drift) as fired,
    ):
        yield fired


@contextmanager
def _drift_sidecar_after_stage_admission(fixture):
    sidecar = _runtime_sidecar(fixture, METADATA_PROVIDER_ID)
    retained_digest = sidecar.contract_digest

    def drift() -> None:
        object.__setattr__(sidecar, "contract_digest", "sha256:" + "0" * 64)

    try:
        with _after_next_encode(drift) as fired:
            yield fired
    finally:
        object.__setattr__(sidecar, "contract_digest", retained_digest)


@contextmanager
def _drift_artifact_after_stage_admission(fixture):
    artifact = _runtime_artifact_path(fixture, METADATA_PLUGIN_ID)
    retained_content = artifact.read_bytes()
    retained_mode = stat.S_IMODE(artifact.stat().st_mode)

    def drift() -> None:
        artifact.chmod(0o600)
        artifact.write_bytes(retained_content + b"\n# adversarial construction drift\n")

    try:
        with _after_next_encode(drift) as fired:
            yield fired
    finally:
        artifact.chmod(0o600)
        artifact.write_bytes(retained_content)
        artifact.chmod(retained_mode)


@contextmanager
def _drift_runtime_generation_after_stage_admission(fixture):
    mounted = fixture.mounted_runtime
    retained = fixture.runtime_snapshot
    replacement = replace(retained)

    def drift() -> None:
        with mounted._generation_lock:
            mounted._loading_result = replacement

    try:
        with _after_next_encode(drift) as fired:
            yield fired
    finally:
        with mounted._generation_lock:
            mounted._loading_result = retained


@contextmanager
def _drift_handler_after_stage_admission(fixture):
    reference = _runtime_handler_reference(fixture, METADATA_PROVIDER_ID)
    retained = object.__getattribute__(reference, "handler")

    def drift() -> None:
        object.__setattr__(reference, "handler", _failing_metadata_handler)

    try:
        with _after_next_encode(drift) as fired:
            yield fired
    finally:
        object.__setattr__(reference, "handler", retained)


@contextmanager
def _drift_handler_closure_after_stage_admission(fixture):
    reference = _runtime_handler_reference(fixture, METADATA_PROVIDER_ID)
    handler = object.__getattribute__(reference, "handler")
    artifact_snapshot = object.__getattribute__(reference, "_runtime_artifact_snapshot")
    matching_cells = tuple(
        cell
        for function in _bounded_wrapped_chain(handler)
        for cell in function.__closure__ or ()
        if cell.cell_contents is artifact_snapshot
    )
    if len(matching_cells) != 1:
        raise AssertionError("expected one retained runtime artifact closure cell")
    cell = matching_cells[0]
    replacement = replace(artifact_snapshot)

    def drift() -> None:
        cell.cell_contents = replacement

    try:
        with _after_next_encode(drift) as fired:
            yield fired
    finally:
        cell.cell_contents = artifact_snapshot


@contextmanager
def _drift_scope_registry_after_stage_admission(fixture):
    mounted = fixture.mounted_runtime
    retained = object.__getattribute__(mounted, "_operation_scope_registry")
    replacement = PluginRuntimeOperationScopeRegistry()

    def drift() -> None:
        object.__setattr__(mounted, "_operation_scope_registry", replacement)

    try:
        with _after_next_encode(drift) as fired:
            yield fired
    finally:
        object.__setattr__(mounted, "_operation_scope_registry", retained)
        replacement.stop()


@contextmanager
def _drift_sidecar_after_operator_success(fixture):
    sidecar = _runtime_sidecar(fixture, METADATA_PROVIDER_ID)
    retained_digest = sidecar.contract_digest

    def drift() -> None:
        object.__setattr__(sidecar, "contract_digest", "sha256:" + "0" * 64)

    try:
        with _after_next_decode(drift) as fired:
            yield fired
    finally:
        object.__setattr__(sidecar, "contract_digest", retained_digest)


def _runtime_sidecar(fixture, provider_id: str):
    matches = tuple(
        sidecar
        for sidecar in fixture.runtime_snapshot.provider_contract_sidecars
        if sidecar.provider_id == provider_id
    )
    if len(matches) != 1:
        raise AssertionError(f"expected one sidecar for {provider_id!r}")
    return matches[0]


def _runtime_handler_reference(fixture, provider_id: str):
    matches = tuple(
        reference
        for reference in fixture.runtime_snapshot.provider_handlers
        if reference.provider_id == provider_id
    )
    if len(matches) != 1:
        raise AssertionError(f"expected one handler for {provider_id!r}")
    return matches[0]


@contextmanager
def _replace_runtime_artifact_snapshot_content(fixture, provider_id: str):
    reference = _runtime_handler_reference(fixture, provider_id)
    snapshot = object.__getattribute__(reference, "_runtime_artifact_snapshot")
    retained = object.__getattribute__(snapshot, "contents")
    path, content = retained[0]
    if not content:
        raise AssertionError("expected non-empty retained runtime artifact bytes")
    mismatched = bytes((content[0] ^ 1,)) + content[1:]
    replacement = ((path, mismatched), *retained[1:])
    object.__setattr__(snapshot, "contents", replacement)
    try:
        yield
    finally:
        object.__setattr__(snapshot, "contents", retained)


def _runtime_artifact_path(fixture, plugin_id: str) -> Path:
    activation_matches = tuple(
        activation
        for activation in fixture.runtime_snapshot.activated_manifest_digests
        if activation.plugin_id == plugin_id
    )
    record_matches = tuple(
        record for record in fixture.source_records if record.manifest.id == plugin_id
    )
    if len(activation_matches) != 1 or len(record_matches) != 1:
        raise AssertionError(f"expected exact runtime evidence for {plugin_id!r}")
    artifact_paths = record_matches[0].manifest.runtime_artifacts
    if len(artifact_paths) != 1:
        raise AssertionError(f"expected one runtime artifact for {plugin_id!r}")
    revision = activation_matches[0].runtime_artifact_revision
    if type(revision) is not str:
        raise AssertionError(f"expected one runtime artifact revision for {plugin_id!r}")
    return (
        fixture.app_home
        / RUNTIME_ARTIFACT_DIRECTORY_NAME
        / revision.removeprefix("sha256:")
        / artifact_paths[0]
    )


@contextmanager
def _replace_runtime_handler(fixture, provider_id: str, handler):
    reference = _runtime_handler_reference(fixture, provider_id)
    retained = object.__getattribute__(reference, "handler")
    object.__setattr__(reference, "handler", handler)
    try:
        yield
    finally:
        object.__setattr__(reference, "handler", retained)


def _reset_adversarial_handler_calls() -> None:
    global _ADVERSARIAL_HANDLER_CALLS

    _ADVERSARIAL_HANDLER_CALLS = 0


def _adversarial_handler_call_count() -> int:
    return _ADVERSARIAL_HANDLER_CALLS


def _failing_metadata_handler(_payload):
    global _ADVERSARIAL_HANDLER_CALLS

    _ADVERSARIAL_HANDLER_CALLS += 1
    raise RuntimeError("fixed provider failure")


def _invalid_metadata_handler(_payload):
    global _ADVERSARIAL_HANDLER_CALLS

    _ADVERSARIAL_HANDLER_CALLS += 1
    return {
        "schema_version": 1,
        "record": {"classification": "shared"},
    }


def _system_exit_metadata_handler(_payload):
    global _ADVERSARIAL_HANDLER_CALLS

    _ADVERSARIAL_HANDLER_CALLS += 1
    raise SystemExit("hostile provider exit")


def _keyboard_interrupt_metadata_handler(_payload):
    global _ADVERSARIAL_HANDLER_CALLS

    _ADVERSARIAL_HANDLER_CALLS += 1
    raise KeyboardInterrupt("hostile provider interrupt")


def _memory_error_metadata_handler(_payload):
    global _ADVERSARIAL_HANDLER_CALLS

    _ADVERSARIAL_HANDLER_CALLS += 1
    raise MemoryError("hostile provider memory failure")
