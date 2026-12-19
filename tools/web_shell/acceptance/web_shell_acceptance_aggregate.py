"""Derive closed Web Shell result aggregates from retained fixed-row evidence."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.phase_contracts import (
    AcceptanceContext,
    QualificationOutcome,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    _BUILD_DIGEST_FIELDS,
    ROW_IDS,
    WebShellAcceptanceError,
    require_digest,
)
from tools.web_shell.acceptance.web_shell_acceptance_diagnostics import browser_session_summary


def qualification_outcome(
    context: AcceptanceContext,
    *,
    evidence_by_phase: Mapping[str, Mapping[str, object]],
    row_evidence_sha256: Mapping[str, str],
) -> QualificationOutcome:
    """Mechanically derive build, privacy, lifecycle, and browser aggregates."""

    if set(evidence_by_phase) != set(ROW_IDS) or set(row_evidence_sha256) != set(ROW_IDS):
        raise WebShellAcceptanceError("Web Shell aggregate phase inventory is incomplete")
    artifact = _phase_observations(evidence_by_phase["artifact_custody"])
    privacy = _phase_observations(evidence_by_phase["privacy_and_recovery"])

    def build(build_id: str) -> dict[str, str]:
        return {
            "source_commit": context.spec.runtime_pin,
            **{
                name: _digest_observation(artifact, f"build_{build_id}_{name}")
                for _, name in _BUILD_DIGEST_FIELDS
            },
        }

    first, second = build("a"), build("b")
    return QualificationOutcome(
        builds={"a": first, "b": second, "equality": _build_equality(first, second)},
        artifact_manifest_sha256=first["manifest_sha256"],
        qualified_build_receipt_sha256=first["qualified_build_receipt_sha256"],
        row_evidence_sha256=dict(row_evidence_sha256),
        browser_session_summary=browser_session_summary(context.diagnostics.root),
        privacy_scan_sha256=_digest_observation(privacy, "privacy_scan_sha256"),
        lifecycle_evidence_sha256=_digest_observation(privacy, "lifecycle_evidence_sha256"),
        orphan_child_count=_count_observation(privacy, "orphan_child_count"),
        orphan_listener_count=_count_observation(privacy, "orphan_listener_count"),
    )


def _build_equality(first: Mapping[str, object], second: Mapping[str, object]) -> dict[str, bool]:
    equality = {
        "source": first["source_commit"] == second["source_commit"],
        **{key: first[field] == second[field] for key, field in _BUILD_DIGEST_FIELDS},
    }
    equality["all_equal"] = all(equality.values())
    return equality


def validated_browser_session_summary(
    value: Mapping[str, object],
    *,
    diagnostic_directory: Path,
) -> dict[str, object]:
    """Require the outcome summary to equal evidence-derived multi-session facts."""

    expected = {
        "webdriver_session_set_sha256": None,
        "session_count": None,
        "all_sessions_fresh": True,
        "all_origin_storage_preflight_empty": True,
        "all_origin_cache_storage_preflight_empty": True,
        "all_origin_storage_postcondition_empty": True,
        "all_origin_cache_storage_postcondition_empty": True,
        "reduced_motion_session_count": None,
        "ordinary_motion_session_count": None,
    }
    derived = browser_session_summary(diagnostic_directory)
    if "chrome" in derived:
        expected["chrome"] = None
    if (
        type(value) is not dict
        or canonical_json_bytes(value) != canonical_json_bytes(derived)
        or set(derived) != set(expected)
    ):
        raise WebShellAcceptanceError("Web Shell browser-session evidence is invalid")
    if any(
        derived.get(name) is not True for name, required in expected.items() if required is True
    ):
        raise WebShellAcceptanceError("Web Shell browser-session evidence did not pass")
    session_count = derived.get("session_count")
    reduced_count = derived.get("reduced_motion_session_count")
    ordinary_count = derived.get("ordinary_motion_session_count")
    if (
        type(session_count) is not int
        or type(reduced_count) is not int
        or type(ordinary_count) is not int
        or reduced_count < 0
        or ordinary_count < 1
        or reduced_count + ordinary_count != session_count
    ):
        raise WebShellAcceptanceError("Web Shell browser-session counts are invalid")
    return {
        **derived,
        "webdriver_session_set_sha256": require_digest(
            derived.get("webdriver_session_set_sha256"),
            label="WebDriver session set",
        ),
    }


def _phase_observations(evidence: Mapping[str, object]) -> dict[str, object]:
    phase_id = evidence.get("phase_id")
    observations = evidence.get("observations")
    if type(phase_id) is not str or type(observations) is not list:
        raise WebShellAcceptanceError("Web Shell phase observations are unavailable")
    prefix = f"{phase_id}."
    values: dict[str, object] = {}
    for observation in observations:
        if type(observation) is not dict:
            raise WebShellAcceptanceError("Web Shell phase observation is unavailable")
        observation_id = observation.get("observation_id")
        if type(observation_id) is not str or not observation_id.startswith(prefix):
            raise WebShellAcceptanceError("Web Shell phase observation id is invalid")
        values[observation_id[len(prefix) :]] = observation.get("value")
    return values


def _digest_observation(observations: Mapping[str, object], name: str) -> str:
    value = observations.get(name)
    if type(value) is not str:
        raise WebShellAcceptanceError(f"Web Shell {name} observation is unavailable")
    return require_digest(value, label=name)


def _count_observation(observations: Mapping[str, object], name: str) -> int:
    value = observations.get(name)
    if type(value) is not int:
        raise WebShellAcceptanceError(f"Web Shell {name} observation is unavailable")
    if value < 0:
        raise WebShellAcceptanceError(f"Web Shell {name} observation is invalid")
    return value


__all__ = ("qualification_outcome", "validated_browser_session_summary")
