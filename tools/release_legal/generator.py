"""Isolated orchestration for deterministic Core release compliance evidence."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from tools.release_legal.cargo import inspect_cargo_legal_corpus, inspect_pydantic_core_sbom
from tools.release_legal.custody import (
    assert_distinct_files,
    capture_exact_directory,
    capture_file,
    capture_tree,
    commit_output,
    discard_output,
    stage_output,
    tree_sha256,
)
from tools.release_legal.legal_policy import validate_public_core_legal
from tools.release_legal.locks import parse_lock_pair
from tools.release_legal.model import (
    CapturedFile,
    ComplianceIdentity,
    ComplianceSpec,
    ReleaseLegalError,
)
from tools.release_legal.python_artifacts import (
    inspect_core_sdist,
    inspect_core_wheel,
    inspect_locked_wheel,
    validate_core_dependency_closure,
    validate_core_pair,
)
from tools.release_legal.qualification import bind_qualified_release
from tools.release_legal.render import RenderedEvidence, render_evidence


@dataclass(frozen=True, slots=True)
class _EvaluatedCompliance:
    explicit: tuple[CapturedFile, ...]
    wheelhouse: tuple[CapturedFile, ...]
    cargo_legal_files: tuple[CapturedFile, ...]
    expected_filenames: frozenset[str]
    rendered: RenderedEvidence


def generate_compliance(spec: ComplianceSpec) -> ComplianceIdentity:
    """Generate one no-replace directory from exact, stable release inputs."""

    evaluated = _evaluate_compliance(spec)
    _revalidate_evaluated(spec, evaluated)
    staged = stage_output(spec.output, evaluated.rendered.payloads)
    try:
        _revalidate_evaluated(spec, evaluated)
        output = commit_output(staged)
    except BaseException:
        discard_output(staged)
        raise
    return _compliance_identity(output, evaluated.rendered)


def verify_compliance(spec: ComplianceSpec) -> ComplianceIdentity:
    """Recompute and verify one closed evidence directory against every exact input."""

    evaluated = _evaluate_compliance(spec)
    _revalidate_evaluated(spec, evaluated)
    published = capture_tree(spec.output, label="published release-legal evidence")
    output = spec.output.expanduser().absolute()
    observed = {item.path.relative_to(output).as_posix(): item.contents for item in published}
    if observed != evaluated.rendered.payloads:
        raise ReleaseLegalError(
            "published release-legal evidence differs from the exact release inputs"
        )
    assert_distinct_files(
        (*evaluated.explicit, *evaluated.wheelhouse, *evaluated.cargo_legal_files, *published)
    )
    _revalidate_evaluated(spec, evaluated)
    if capture_tree(output, label="published release-legal evidence") != published:
        raise ReleaseLegalError("published release-legal evidence changed during verification")
    return _compliance_identity(output, evaluated.rendered)


def _evaluate_compliance(spec: ComplianceSpec) -> _EvaluatedCompliance:
    _validate_spec(spec)
    base_explicit = (
        capture_file(spec.core_wheel, label="Core wheel"),
        capture_file(spec.core_sdist, label="Core sdist"),
        capture_file(
            spec.compatibility_lock,
            label="qualified compatibility lock",
            maximum=8 * 1024 * 1024,
        ),
        capture_file(spec.server_lock, label="server dependency lock", maximum=1024 * 1024),
        capture_file(spec.dev_lock, label="development dependency lock", maximum=1024 * 1024),
    )
    legal_explicit: tuple[CapturedFile, ...] = ()
    if spec.strict_public:
        legal_inputs = (
            (spec.core_source_license, "LICENSE"),
            (spec.core_source_notice, "NOTICE"),
            (spec.core_source_copyright, "COPYRIGHT"),
            (spec.core_source_licensing, "LICENSING.md"),
        )
        if any(path is None for path, _ in legal_inputs):
            raise ReleaseLegalError(
                "strict public evidence requires source LICENSE, NOTICE, COPYRIGHT, "
                "and LICENSING.md"
            )
        complete_legal_inputs = tuple(
            (path, label) for path, label in legal_inputs if path is not None
        )
        legal_explicit = tuple(
            capture_file(path, label=f"approved Core source {label}")
            for path, label in complete_legal_inputs
        )
    explicit = (*base_explicit, *legal_explicit)
    assert_distinct_files(explicit)
    (
        core_wheel_file,
        core_sdist_file,
        compatibility_lock_file,
        server_lock_file,
        dev_lock_file,
    ) = base_explicit
    runtime_coordinates, build_coordinates = parse_lock_pair(
        server_lock_file.contents,
        dev_lock_file.contents,
    )
    all_coordinates = (*runtime_coordinates, *build_coordinates)
    expected_filenames = frozenset(item.filename for item in all_coordinates)
    if len(expected_filenames) != len(all_coordinates):
        raise ReleaseLegalError("dependency lock coordinates alias wheelhouse filenames")
    wheelhouse = capture_exact_directory(
        spec.wheelhouse,
        expected_filenames=expected_filenames,
        label="dependency wheelhouse",
    )
    cargo_root = (
        spec.cargo_legal_corpus.expanduser().absolute()
        if spec.cargo_legal_corpus is not None
        else None
    )
    cargo_files = (
        capture_tree(cargo_root, label="Cargo legal corpus") if cargo_root is not None else ()
    )
    _validate_output_separation(
        spec.output,
        wheelhouse_root=spec.wheelhouse,
        explicit=explicit,
        cargo_root=cargo_root,
    )
    assert_distinct_files((*explicit, *wheelhouse, *cargo_files))
    by_filename = {item.path.name: item for item in wheelhouse}
    runtime = tuple(
        inspect_locked_wheel(
            coordinate,
            by_filename[coordinate.filename].contents,
            scope="runtime",
        )
        for coordinate in runtime_coordinates
    )
    build_only = tuple(
        inspect_locked_wheel(
            coordinate,
            by_filename[coordinate.filename].contents,
            scope="build",
        )
        for coordinate in build_coordinates
    )
    core_wheel = inspect_core_wheel(
        core_wheel_file.path.name,
        core_wheel_file.contents,
        strict_public=spec.strict_public,
    )
    core_sdist = inspect_core_sdist(
        core_sdist_file.path.name,
        core_sdist_file.contents,
        strict_public=spec.strict_public,
    )
    validate_core_pair(core_wheel, core_sdist)
    validate_core_dependency_closure(core_wheel, runtime, build_only)
    qualified = bind_qualified_release(
        compatibility_lock_file,
        server_lock=server_lock_file,
        dev_lock=dev_lock_file,
        core_wheel=core_wheel,
        core_sdist=core_sdist,
    )
    core_legal = validate_public_core_legal(
        qualified=qualified,
        source_license=legal_explicit[0] if legal_explicit else None,
        source_notice=legal_explicit[1] if legal_explicit else None,
        source_copyright=legal_explicit[2] if legal_explicit else None,
        source_licensing=legal_explicit[3] if legal_explicit else None,
        wheel=core_wheel,
        sdist=core_sdist,
        strict_public=spec.strict_public,
    )
    pydantic = [item for item in runtime if item.coordinate.name == "pydantic-core"]
    if len(pydantic) != 1 or pydantic[0].embedded_cyclonedx is None:
        raise ReleaseLegalError("runtime closure lacks one exact pydantic-core embedded SBOM")
    cargo = inspect_pydantic_core_sbom(
        pydantic[0].embedded_cyclonedx,
        expected_version=pydantic[0].coordinate.version,
    )
    cargo_legal = (
        inspect_cargo_legal_corpus(cargo_files, inventory=cargo, root=cargo_root)
        if cargo_root is not None
        else None
    )
    rendered = render_evidence(
        core_wheel=core_wheel,
        core_sdist=core_sdist,
        runtime=runtime,
        build_only=build_only,
        cargo=cargo,
        cargo_legal=cargo_legal,
        qualified=qualified,
        core_legal=core_legal,
        server_lock_sha256=server_lock_file.sha256,
        dev_lock_sha256=dev_lock_file.sha256,
        wheelhouse_tree_sha256=tree_sha256(wheelhouse),
        source_date_epoch=spec.source_date_epoch,
        document_namespace=spec.document_namespace,
        strict_public=spec.strict_public,
        redistribute_wheelhouse=False,
    )
    return _EvaluatedCompliance(
        explicit=explicit,
        wheelhouse=wheelhouse,
        cargo_legal_files=cargo_files,
        expected_filenames=expected_filenames,
        rendered=rendered,
    )


def _revalidate_evaluated(spec: ComplianceSpec, evaluated: _EvaluatedCompliance) -> None:
    _revalidate_inputs(
        explicit=evaluated.explicit,
        wheelhouse=evaluated.wheelhouse,
        expected_filenames=evaluated.expected_filenames,
        wheelhouse_root=spec.wheelhouse,
    )
    if spec.cargo_legal_corpus is not None:
        try:
            current = capture_tree(spec.cargo_legal_corpus, label="Cargo legal corpus")
        except ReleaseLegalError as exc:
            raise ReleaseLegalError("Cargo legal corpus changed during generation") from exc
        if current != evaluated.cargo_legal_files:
            raise ReleaseLegalError("Cargo legal corpus changed during generation")


def _compliance_identity(output: Path, rendered: RenderedEvidence) -> ComplianceIdentity:
    manifest_bytes = rendered.payloads["manifest.json"]
    return ComplianceIdentity(
        output=output,
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        spdx_sha256=rendered.spdx_sha256,
        notices_sha256=rendered.notices_sha256,
        legal_tree_sha256=rendered.legal_tree_sha256,
    )


def _validate_spec(spec: ComplianceSpec) -> None:
    if type(spec) is not ComplianceSpec:
        raise ReleaseLegalError("release-legal generation spec is invalid")
    paths = (
        spec.output,
        spec.core_wheel,
        spec.core_sdist,
        spec.compatibility_lock,
        spec.server_lock,
        spec.dev_lock,
        spec.wheelhouse,
    )
    if any(not isinstance(item, Path) for item in paths):
        raise ReleaseLegalError("release-legal input paths must be exact Path values")
    legal_paths = (
        spec.core_source_license,
        spec.core_source_notice,
        spec.core_source_copyright,
        spec.core_source_licensing,
    )
    if any(item is not None and not isinstance(item, Path) for item in legal_paths):
        raise ReleaseLegalError("Core source legal path is invalid")
    if spec.cargo_legal_corpus is not None and not isinstance(spec.cargo_legal_corpus, Path):
        raise ReleaseLegalError("Cargo legal corpus path is invalid")
    if type(spec.strict_public) is not bool or type(spec.redistribute_wheelhouse) is not bool:
        raise ReleaseLegalError("release-legal distribution flags are invalid")
    if spec.redistribute_wheelhouse:
        raise ReleaseLegalError("Python wheelhouse redistribution is unsupported")
    if not spec.strict_public and any(item is not None for item in legal_paths):
        raise ReleaseLegalError("Core source legal anchors require strict public mode")


def _validate_output_separation(
    output: Path,
    *,
    wheelhouse_root: Path,
    explicit: tuple[CapturedFile, ...],
    cargo_root: Path | None,
) -> None:
    absolute = output.expanduser().absolute()
    protected = (wheelhouse_root.resolve(strict=True), *(item.path for item in explicit))
    if cargo_root is not None:
        protected = (*protected, cargo_root.resolve(strict=True))
    if any(
        absolute == path or absolute.is_relative_to(path) or path.is_relative_to(absolute)
        for path in protected
    ):
        raise ReleaseLegalError("release-legal output must be outside every frozen input path")


def _revalidate_inputs(
    *,
    explicit: tuple[CapturedFile, ...],
    wheelhouse: tuple[CapturedFile, ...],
    expected_filenames: frozenset[str],
    wheelhouse_root: Path,
) -> None:
    try:
        current_explicit = tuple(
            capture_file(
                item.path,
                label="release-legal explicit input",
                maximum=max(len(item.contents), 1),
            )
            for item in explicit
        )
        if current_explicit != explicit:
            raise ReleaseLegalError("release-legal explicit input changed during generation")
        current_wheelhouse = capture_exact_directory(
            wheelhouse_root,
            expected_filenames=expected_filenames,
            label="dependency wheelhouse",
        )
        if current_wheelhouse != wheelhouse:
            raise ReleaseLegalError("dependency wheelhouse changed during generation")
    except ReleaseLegalError as exc:
        if "changed during generation" in str(exc):
            raise
        raise ReleaseLegalError("release-legal input changed during generation") from exc


__all__ = (
    "ComplianceIdentity",
    "ComplianceSpec",
    "ReleaseLegalError",
    "generate_compliance",
    "verify_compliance",
)
