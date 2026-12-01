"""Closed row evidence and multi-session aggregation for Web Shell acceptance."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    ROW_IDS,
    WebShellAcceptanceError,
)
from tools.web_shell.accessibility.first_stable_review import SCOPE_DIGEST

PHASE_EVIDENCE_SCHEMA_ID = "branespace.web_shell_acceptance_phase_evidence.v1"
BROWSER_PHASE_IDS = ROW_IDS[2:12]
_OBSERVATION_NAME_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}")
_SESSION_FIELDS = {
    "session_id_sha256",
    "fresh_w3c_session",
    "origin_storage_preflight_empty",
    "origin_cache_storage_preflight_empty",
    "origin_storage_postcondition_empty",
    "origin_cache_storage_postcondition_empty",
    "reduced_motion",
}
_SIGNED_SESSION_FIELDS = _SESSION_FIELDS | {"evidence_tier"}
_SIGNED_REVIEW_EVIDENCE_TIER = "independent_signed_review"


def phase_evidence(
    phase_id: str,
    observations: Mapping[str, object],
    *,
    webdriver_sessions: Sequence[Mapping[str, object]] = (),
    signed_review_sessions: Sequence[Mapping[str, object]] = (),
) -> dict[str, object]:
    """Build one closed, content-free, directly retained phase record."""

    if phase_id not in ROW_IDS or type(observations) is not dict or not observations:
        raise WebShellAcceptanceError("Web Shell phase observations are invalid")
    values: list[dict[str, object]] = []
    for name in sorted(observations):
        value = observations[name]
        if type(name) is not str or _OBSERVATION_NAME_PATTERN.fullmatch(name) is None:
            raise WebShellAcceptanceError("Web Shell phase observation name is invalid")
        if type(value) is bool:
            kind = "boolean"
        elif type(value) is int and 0 <= value <= (2**63) - 1:
            kind = "count"
        elif _valid_digest(value):
            kind = "digest"
        else:
            raise WebShellAcceptanceError("Web Shell phase observation value is invalid")
        values.append(
            {
                "observation_id": f"{phase_id}.{name}",
                "kind": kind,
                "value": value,
            }
        )
    evidence = {
        "schema_id": PHASE_EVIDENCE_SCHEMA_ID,
        "schema_version": 1,
        "phase_id": phase_id,
        "status": "passed",
        "observations": values,
        "webdriver_sessions": [dict(session) for session in webdriver_sessions],
        "signed_review_sessions": [dict(session) for session in signed_review_sessions],
        "skipped": 0,
    }
    validate_phase_evidence(evidence)
    return evidence


def validate_phase_evidence(value: Mapping[str, object]) -> None:
    """Reject extras, skips, disclosure-shaped values, and incomplete browser custody."""

    expected = {
        "schema_id",
        "schema_version",
        "phase_id",
        "status",
        "observations",
        "webdriver_sessions",
        "signed_review_sessions",
        "skipped",
    }
    phase_id = value.get("phase_id")
    observations = value.get("observations")
    webdriver_sessions = value.get("webdriver_sessions")
    signed_review_sessions = value.get("signed_review_sessions")
    if (
        type(value) is not dict
        or set(value) != expected
        or value.get("schema_id") != PHASE_EVIDENCE_SCHEMA_ID
        or value.get("schema_version") != 1
        or phase_id not in ROW_IDS
        or value.get("status") != "passed"
        or value.get("skipped") != 0
        or type(observations) is not list
        or not 1 <= len(observations) <= 128
        or type(webdriver_sessions) is not list
        or len(webdriver_sessions) > 32
        or ((phase_id in BROWSER_PHASE_IDS) != bool(webdriver_sessions))
        or type(signed_review_sessions) is not list
        or len(signed_review_sessions) > 2
    ):
        raise WebShellAcceptanceError("Web Shell phase evidence is invalid")
    _validate_observations(phase_id, observations)
    _validate_sessions(phase_id, webdriver_sessions)
    scoped = _first_stable_scope(value)
    if scoped:
        if (
            signed_review_sessions
            or phase_id not in {"accessibility", "spatial_semantics", "compatibility_closeout"}
            or any(session["reduced_motion"] for session in webdriver_sessions)
        ):
            raise WebShellAcceptanceError("first stable review includes incompatible observations")
        facts = {row["observation_id"].split(".", 1)[1]: row["value"] for row in observations}
        if phase_id == "accessibility":
            expected = {
                "direct_completed_conversations": 9,
                "direct_final_answers_checked": 9,
                "ordinary_motion_observed": True,
                "independent_review_scope_sha256": SCOPE_DIGEST,
                "orphan_child_count": 0,
                "orphan_listener_count": 0,
                "provider_scenario_count": 9,
            }
            if len(webdriver_sessions) != 1 or canonical_json_bytes(facts) != canonical_json_bytes(
                expected
            ):
                raise WebShellAcceptanceError(
                    "first stable Safari functional observations are incomplete"
                )
        if any(
            key.startswith(
                (
                    "reduced_",
                    "signed_",
                    "accessibility_review",
                    "manual_review",
                    "voiceover",
                    "keyboard_focus",
                )
            )
            for key in facts
        ):
            raise WebShellAcceptanceError("first stable review claims independent observations")
    else:
        _validate_signed_review_sessions(phase_id, signed_review_sessions)
    direct_identifiers = {session["session_id_sha256"] for session in webdriver_sessions}
    signed_identifiers = {session["session_id_sha256"] for session in signed_review_sessions}
    if direct_identifiers & signed_identifiers:
        raise WebShellAcceptanceError("Web Shell accessibility session identity was reused")


def _first_stable_scope(evidence: Mapping[str, object]) -> bool:
    if type(evidence) is not dict:
        return False
    rows = evidence.get("observations")
    if type(rows) is not list:
        return False
    name = f"{evidence.get('phase_id')}.independent_review_scope_sha256"
    selected = [row for row in rows if type(row) is dict and row.get("observation_id") == name]
    if selected and (len(selected) != 1 or selected[0].get("value") != SCOPE_DIGEST):
        raise WebShellAcceptanceError("Web Shell independent review scope digest changed")
    return bool(selected)


def browser_session_summary_from_records(
    records: Mapping[str, Mapping[str, object]],
) -> dict[str, object]:
    """Derive one canonical distinct-session aggregate from exact row records."""

    if type(records) is not dict or set(records) != set(ROW_IDS):
        raise WebShellAcceptanceError("Web Shell browser row evidence is incomplete")
    scoped = _first_stable_scope(records["accessibility"])
    if any(
        _first_stable_scope(records[row]) != scoped
        for row in ("spatial_semantics", "compatibility_closeout")
    ):
        raise WebShellAcceptanceError("Web Shell review scope differs across phase evidence")
    by_identifier: dict[str, dict[str, object]] = {}
    for phase_id in ROW_IDS:
        evidence = records[phase_id]
        validate_phase_evidence(evidence)
        if evidence.get("phase_id") != phase_id:
            raise WebShellAcceptanceError("Web Shell browser row evidence is misbound")
        direct_sessions = evidence["webdriver_sessions"]
        signed_sessions = evidence["signed_review_sessions"]
        assert type(direct_sessions) is list and type(signed_sessions) is list
        for session in (*direct_sessions, *signed_sessions):
            identifier = session["session_id_sha256"]
            assert type(identifier) is str
            if identifier in by_identifier:
                raise WebShellAcceptanceError("Web Shell WebDriver session identity was reused")
            by_identifier[identifier] = session
    identifiers = sorted(by_identifier)
    sessions = [by_identifier[identifier] for identifier in identifiers]
    reduced_count = sum(session["reduced_motion"] is True for session in sessions)
    ordinary_count = len(sessions) - reduced_count
    if not sessions or ordinary_count < 1 or (reduced_count != 0 if scoped else reduced_count < 1):
        raise WebShellAcceptanceError("Web Shell motion session coverage is incomplete")
    return {
        "webdriver_session_set_sha256": _digest(canonical_json_bytes(identifiers)),
        "session_count": len(sessions),
        "all_sessions_fresh": all(session["fresh_w3c_session"] is True for session in sessions),
        "all_origin_storage_preflight_empty": all(
            session["origin_storage_preflight_empty"] is True for session in sessions
        ),
        "all_origin_cache_storage_preflight_empty": all(
            session["origin_cache_storage_preflight_empty"] is True for session in sessions
        ),
        "all_origin_storage_postcondition_empty": all(
            session["origin_storage_postcondition_empty"] is True for session in sessions
        ),
        "all_origin_cache_storage_postcondition_empty": all(
            session["origin_cache_storage_postcondition_empty"] is True for session in sessions
        ),
        "reduced_motion_session_count": reduced_count,
        "ordinary_motion_session_count": ordinary_count,
    }


def _validate_observations(phase_id: object, observations: list[object]) -> None:
    previous = ""
    for observation in observations:
        if type(observation) is not dict or set(observation) != {
            "observation_id",
            "kind",
            "value",
        }:
            raise WebShellAcceptanceError("Web Shell phase observation is invalid")
        observation_id = observation.get("observation_id")
        prefix = f"{phase_id}."
        local_name = (
            observation_id[len(prefix) :]
            if type(observation_id) is str and observation_id.startswith(prefix)
            else ""
        )
        if _OBSERVATION_NAME_PATTERN.fullmatch(local_name) is None or observation_id <= previous:
            raise WebShellAcceptanceError("Web Shell phase observation id is invalid")
        previous = observation_id
        kind = observation.get("kind")
        observed = observation.get("value")
        valid = (
            (kind == "boolean" and type(observed) is bool)
            or (kind == "count" and type(observed) is int and 0 <= observed <= (2**63) - 1)
            or (kind == "digest" and _valid_digest(observed))
        )
        if not valid:
            raise WebShellAcceptanceError("Web Shell phase observation value is invalid")


def _validate_sessions(phase_id: object, sessions: list[object]) -> None:
    identifiers: list[str] = []
    for session in sessions:
        if type(session) is not dict or set(session) != _SESSION_FIELDS:
            raise WebShellAcceptanceError("Web Shell WebDriver session evidence is invalid")
        identifier = session.get("session_id_sha256")
        if not _valid_digest(identifier) or any(
            session.get(name) is not True
            for name in _SESSION_FIELDS - {"session_id_sha256", "reduced_motion"}
        ):
            raise WebShellAcceptanceError("Web Shell WebDriver session did not pass")
        if type(session.get("reduced_motion")) is not bool:
            raise WebShellAcceptanceError("Web Shell motion evidence is invalid")
        identifiers.append(identifier)
    if identifiers != sorted(set(identifiers)):
        raise WebShellAcceptanceError("Web Shell phase session inventory is invalid")
    if phase_id == "spatial_semantics" and (
        len(sessions) != 1 or sessions[0]["reduced_motion"] is not False
    ):
        raise WebShellAcceptanceError(
            "Web Shell Spatial direct ordinary-motion coverage is incomplete"
        )


def _validate_signed_review_sessions(phase_id: object, sessions: list[object]) -> None:
    if phase_id != "accessibility":
        if sessions:
            raise WebShellAcceptanceError("Web Shell signed review is misbound")
        return
    if len(sessions) != 2:
        raise WebShellAcceptanceError("Web Shell signed review sessions are incomplete")
    identifiers: list[str] = []
    modes: list[bool] = []
    for session in sessions:
        if type(session) is not dict or set(session) != _SIGNED_SESSION_FIELDS:
            raise WebShellAcceptanceError("Web Shell signed review session is invalid")
        identifier = session.get("session_id_sha256")
        if (
            not _valid_digest(identifier)
            or session.get("evidence_tier") != _SIGNED_REVIEW_EVIDENCE_TIER
            or any(
                session.get(name) is not True
                for name in _SESSION_FIELDS - {"session_id_sha256", "reduced_motion"}
            )
            or type(session.get("reduced_motion")) is not bool
        ):
            raise WebShellAcceptanceError("Web Shell signed review session did not pass")
        identifiers.append(identifier)
        modes.append(session["reduced_motion"])
    if len(set(identifiers)) != 2 or modes != [False, True]:
        raise WebShellAcceptanceError("Web Shell signed review motion coverage is invalid")


def _valid_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _digest(raw: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


__all__ = (
    "BROWSER_PHASE_IDS",
    "PHASE_EVIDENCE_SCHEMA_ID",
    "browser_session_summary_from_records",
    "phase_evidence",
    "validate_phase_evidence",
)
