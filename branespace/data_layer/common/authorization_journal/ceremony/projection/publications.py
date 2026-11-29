"""Canonical candidate evidence and atomic generation/pointer publication."""

from dataclasses import fields
from types import MappingProxyType

from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    AuthorizationCustodySnapshot,
)
from branespace.kernel.domain.external_authorizations.effects import (
    ExternalCustodyState,
    ExternalEffectState,
)
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationOperationState,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    OAuthCeremonyApproval,
    ceremony_allows_granted_scopes,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    OAuthCeremonyEffect,
    OAuthPendingAttempt,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    BINDING_SCHEMA_ID,
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
    OAuthCredentialValidation,
    authorization_binding,
    credential_pointer,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshEffect,
    OAuthRefreshValidation,
    require_refresh_candidate,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.issuer_candidates import (
    OAuthAuthorizationServerCandidates,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    OAuthMetadataEffectSnapshot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OAuthOperationSnapshot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAuthAuthorizationOperation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    record,
    value_digest,
)

_PREFIX = "kernel.connection_authorization.oauth."
CANDIDATE_VALIDATED = _PREFIX + "credential_candidate.validated"
BINDING_PUBLISHED = _PREFIX + "binding.published"
POINTER_PUBLISHED = _PREFIX + "credential_pointer.published"
QUARANTINE_RECORDED = _PREFIX + "quarantine.recorded"
QUARANTINE_SCHEMA_ID = "connection.authorization.oauth.quarantine.v1"
PUBLICATION_EVENTS = (
    CANDIDATE_VALIDATED,
    BINDING_PUBLISHED,
    POINTER_PUBLISHED,
    QUARANTINE_RECORDED,
)
_BASE = {
    "schema_version",
    "subject_id",
    "revision",
    "expected_revision",
    "authorization_id",
    "operation_id",
    "generation",
    "lease_generation",
}
_FIELDS = {
    CANDIDATE_VALIDATED: _BASE | {"bundle_revision", "validation_fact", "validation_fact_digest"},
    BINDING_PUBLISHED: _BASE
    | {"binding_record", "binding_digest", "validation_fact_digest", "prior_binding_digest"},
    POINTER_PUBLISHED: _BASE
    | {
        "bundle_revision",
        "pointer_record",
        "pointer_digest",
        "validation_fact_digest",
        "prior_pointer_digest",
    },
    QUARANTINE_RECORDED: _BASE
    | {
        "bundle_kind",
        "bundle_revision",
        "candidate_metadata",
        "candidate_metadata_digest",
        "invocation_digest",
        "trace_record_digest",
        "outcome",
        "diagnostic_code",
        "protocol_error_code",
    },
}
_PARENT_PROOF_TYPES = frozenset(
    (
        OAuthCredentialValidation,
        OAuthRefreshValidation,
        OAuthOperationSnapshot,
        OAuthAuthorizationOperation,
        ExternalAuthorizationOperationState,
        OAuthCeremonyApproval,
        OAuthMetadataEffectSnapshot,
        OAuthCeremonyEffect,
        OAuthRefreshEffect,
        ExternalEffectState,
        OAuthPendingAttempt,
        OAuthAuthorizationServerCandidates,
        AuthorizationCustodySnapshot,
        ExternalCustodyState,
    )
)


class _UncacheableParentProof(Exception):
    pass


def _parent_proof_witness(validation, parents):
    """Detach exact replay inputs, including mutable descendants of frozen DTOs.

    This is proof reuse within one serial reconstruction, not live authority.
    Unknown shapes and capture limits retain the original complete validation.
    """
    active = set()
    nodes, characters = 0, 0

    def capture(value, depth):
        nonlocal nodes, characters
        nodes += 1
        kind = type(value)
        if nodes > 65536 or depth > 64:
            raise _UncacheableParentProof
        if kind is str:
            characters += len(value)
            if characters > 1048576:
                raise _UncacheableParentProof
        if kind is int and not -(1 << 63) <= value < 1 << 63:
            raise _UncacheableParentProof
        if value is None or kind in (str, int, bool):
            return kind, value
        if id(value) in active:
            raise _UncacheableParentProof
        active.add(id(value))
        try:
            if kind in (dict, MappingProxyType):
                return kind, tuple(
                    (capture(key, depth + 1), capture(item, depth + 1))
                    for key, item in value.items()
                )
            if kind in (tuple, list, FrozenJsonArray):
                return kind, tuple(capture(item, depth + 1) for item in value)
            if kind in _PARENT_PROOF_TYPES:
                return kind, tuple(
                    (field.name, capture(getattr(value, field.name), depth + 1))
                    for field in fields(value)
                )
            raise _UncacheableParentProof
        finally:
            active.remove(id(value))

    try:
        return capture((validation, parents), 0)
    except _UncacheableParentProof:
        return None


class AuthorizationPublicationConflict(ValueError):
    def __init__(self):
        super().__init__("authorization_publication_conflict")


def candidate_parents(
    *, operation, approval, effects, custody, lifecycle, pointer=None, binding=None
):
    op_id = operation.record.payload["operation_id"]
    selected = tuple(
        e
        for e in effects
        if e.record.payload["capability_name"]
        in (
            "connection.authorization.oauth.code.exchange",
            "connection.authorization.oauth.token.refresh",
        )
        and e.record.payload["operation_id"] == op_id
    )
    bundles = tuple(
        c
        for c in custody
        if c.record["operation_id"] == op_id and c.record["bundle_kind"] == "credential"
    )
    if len(selected) != 1 or len(bundles) != 1:
        raise AuthorizationPublicationConflict
    return {
        "operation": operation,
        "approval": approval,
        "effect": selected[0],
        "custody": bundles[0],
        "authorization_revision": lifecycle.revision,
        "credential_revision": 0 if pointer is None else pointer["bundle_revision"],
        **({"binding": binding, "pointer": pointer} if operation.state.kind == "refresh" else {}),
    }


def _base(validation):
    v = validation.payload
    return {
        "schema_version": 1,
        "subject_id": v["authorization_id"],
        "revision": 1,
        "expected_revision": 0,
        **{k: v[k] for k in ("authorization_id", "operation_id", "generation", "lease_generation")},
    }


def validation_event(validation):
    return _base(validation) | {
        "bundle_revision": validation.payload["bundle_revision"],
        "validation_fact": validation.payload,
        "validation_fact_digest": validation.digest,
    }


def publication_events(
    *,
    validation,
    operation,
    approval,
    prior_binding=None,
    prior_pointer=None,
    binding_revision=0,
    pointer_revision=0,
):
    refresh = type(validation) is OAuthRefreshValidation
    binding = (
        prior_binding
        if refresh
        else authorization_binding(validation=validation, operation=operation, approval=approval)
    )
    pointer = credential_pointer(validation=validation, binding=binding)
    if (
        (prior_binding is None) != (prior_pointer is None)
        or (
            not refresh
            and prior_binding is not None
            and binding["generation"] <= prior_binding["generation"]
        )
        or (
            refresh
            and (
                prior_binding is None
                or prior_pointer is None
                or validation.payload["authorization_binding_digest"]
                != value_digest(BINDING_SCHEMA_ID, binding)
                or validation.payload["prior_pointer_digest"]
                != value_digest(POINTER_SCHEMA_ID, prior_pointer)
            )
        )
        or validation.payload["expected_credential_revision"]
        != (0 if prior_pointer is None else prior_pointer["bundle_revision"])
    ):
        raise AuthorizationPublicationConflict
    base = _base(validation) | {"validation_fact_digest": validation.digest}
    events = (
        (
            BINDING_PUBLISHED,
            base
            | {
                "binding_record": binding,
                "binding_digest": value_digest(BINDING_SCHEMA_ID, binding),
                "prior_binding_digest": None
                if prior_binding is None
                else value_digest(BINDING_SCHEMA_ID, prior_binding),
                "revision": binding_revision + 1,
                "expected_revision": binding_revision,
            },
        ),
        (
            POINTER_PUBLISHED,
            base
            | {
                "bundle_revision": validation.payload["bundle_revision"],
                "pointer_record": pointer,
                "pointer_digest": value_digest(POINTER_SCHEMA_ID, pointer),
                "prior_pointer_digest": None
                if prior_pointer is None
                else value_digest(POINTER_SCHEMA_ID, prior_pointer),
                "revision": pointer_revision + 1,
                "expected_revision": pointer_revision,
            },
        ),
    )
    return events[1:] if refresh else events


def quarantine_event(
    *,
    operation,
    approval,
    effect,
    custody,
    candidate,
    diagnostic_code,
    protocol_error_code=None,
    binding=None,
    pointer=None,
):
    """Complete negative/uncertain observation. It cannot mint validation or a pointer."""
    if (
        effect.record.kind not in ("code_exchange", "refresh")
        or not effect.state.dispatched
        or effect.state.stage != "traced"
        or custody.record["bundle_kind"] != "credential"
        or custody.state.status not in ("reserved", "written")
    ):
        raise AuthorizationPublicationConflict
    refresh = operation.state.kind == "refresh"
    if refresh:
        effect.record.require_parents(
            operation=operation, approval=approval, binding=binding, pointer=pointer
        )
        if candidate is not None:
            require_refresh_candidate(
                candidate,
                operation=operation,
                approval=approval,
                effect=effect,
                custody=custody,
                binding=binding,
                pointer=pointer,
            )
    else:
        effect.record.require_parents(operation, approval, effect.pending)
    if candidate is not None and not refresh:
        candidate.require_parents(
            operation=operation, approval=approval, pending=effect.pending, custody=custody
        )
    if diagnostic_code == "scope_changed":
        if (
            candidate is None
            or effect.trace["terminal_state"] != "succeeded"
            or custody.state.status != "written"
            or (
                tuple(candidate.payload["granted_scopes"]) == tuple(binding["granted_scopes"])
                if refresh
                else ceremony_allows_granted_scopes(
                    approval=approval, granted_scopes=candidate.payload["granted_scopes"]
                )
            )
            or protocol_error_code is not None
        ):
            raise AuthorizationPublicationConflict
        outcome = "action_required"
    elif diagnostic_code == "token_rejected":
        if (
            candidate is not None
            or custody.state.status != "reserved"
            or effect.trace["terminal_state"] != "succeeded"
            or protocol_error_code
            not in (
                "invalid_request",
                "invalid_client",
                "invalid_grant",
                "unauthorized_client",
                "unsupported_grant_type",
                "invalid_scope",
            )
        ):
            raise AuthorizationPublicationConflict
        outcome = "action_required"
    elif diagnostic_code == ("refresh_outcome_unknown" if refresh else "exchange_outcome_unknown"):
        if protocol_error_code is not None:
            raise AuthorizationPublicationConflict
        outcome = "outcome_unknown"
    else:
        raise AuthorizationPublicationConflict
    if operation.record.payload["predecessor_state"] == "outcome_unknown":
        outcome = "outcome_unknown"
    v = custody.record
    return bounded_value(
        {
            "schema_version": 1,
            "subject_id": v["authorization_id"],
            "revision": 1,
            "expected_revision": 0,
            **{
                k: v[k]
                for k in (
                    "authorization_id",
                    "operation_id",
                    "generation",
                    "lease_generation",
                    "bundle_revision",
                    "bundle_kind",
                )
            },
            "candidate_metadata": None if candidate is None else candidate.payload,
            "candidate_metadata_digest": None if candidate is None else candidate.digest,
            "invocation_digest": effect.record.digest,
            "trace_record_digest": value_digest(effect.trace["schema_id"], effect.trace),
            "outcome": outcome,
            "diagnostic_code": diagnostic_code,
            "protocol_error_code": protocol_error_code,
        },
        maximum_bytes=32768,
    )


class CredentialPublicationReplay:
    def __init__(self, require_refresh_grant):
        self._require_refresh_grant = require_refresh_grant
        self.validations = {}
        self.quarantines = {}
        self.binding = self.pointer = self._binding_event = None
        self.binding_revision = self.pointer_revision = 0
        self._pending_pointer_event = None
        self._last_parent_proof = None

    def _require_validation_parents(self, validation, parents, *, initial=False):
        witness = _parent_proof_witness(validation, parents)
        if initial or witness is None or witness != self._last_parent_proof:
            self._last_parent_proof = None
            validation.require_parents(**parents)
            self._last_parent_proof = witness

    def apply(self, event, *, operation, approval, effects, custody, lifecycle, lease, previous):
        v = record(bounded_value(event.payload, maximum_bytes=65536), _FIELDS[event.event_type])
        if any(
            type(v[k]) is not int
            for k in (
                "schema_version",
                "revision",
                "expected_revision",
                "generation",
                "lease_generation",
            )
        ) or ("bundle_revision" in v and type(v["bundle_revision"]) is not int):
            raise AuthorizationPublicationConflict
        if (
            operation is None
            or approval is None
            or lifecycle.state
            != ("refreshing" if operation.state.kind == "refresh" else "authorizing")
            or lease.unresolved
            or lease.operation_id != v["operation_id"]
            or lease.generation != v["lease_generation"]
        ):
            raise AuthorizationPublicationConflict
        if operation.state.kind == "refresh" and (
            event.event_type != QUARANTINE_RECORDED or v["outcome"] != "outcome_unknown"
        ):
            effect = next(
                e for e in effects if e.record.payload["operation_id"] == v["operation_id"]
            )
            self._require_refresh_grant(
                authority=effect.record.payload["authority_scope"],
                revision=effect.record.payload["grant_event_revision"],
                before_sequence=event.sequence,
            )
        if event.event_type == QUARANTINE_RECORDED:
            if v["operation_id"] in self.quarantines or (
                self.pointer is not None
                and any(
                    f.payload["operation_id"] == v["operation_id"]
                    and f.digest == self.pointer["validation_fact_digest"]
                    for f in self.validations.values()
                )
            ):
                raise AuthorizationPublicationConflict
            parents = candidate_parents(
                operation=operation,
                approval=approval,
                effects=effects,
                custody=custody,
                lifecycle=lifecycle,
                pointer=self.pointer,
                binding=self.binding,
            )
            expected = quarantine_event(
                operation=operation,
                approval=approval,
                effect=parents["effect"],
                custody=parents["custody"],
                candidate=None
                if v["candidate_metadata"] is None
                else OAuthCredentialBundleMetadata(v["candidate_metadata"]),
                diagnostic_code=v["diagnostic_code"],
                protocol_error_code=v["protocol_error_code"],
                binding=self.binding,
                pointer=self.pointer,
            )
            if v != expected:
                raise AuthorizationPublicationConflict
            self.quarantines[v["operation_id"]] = bounded_value(v, maximum_bytes=32768)
            return
        if event.event_type == CANDIDATE_VALIDATED:
            validation = (
                OAuthRefreshValidation
                if operation.state.kind == "refresh"
                else OAuthCredentialValidation
            )(v["validation_fact"])
            self._require_validation_parents(
                validation,
                candidate_parents(
                    operation=operation,
                    approval=approval,
                    effects=effects,
                    custody=custody,
                    lifecycle=lifecycle,
                    pointer=self.pointer,
                    binding=self.binding,
                ),
                initial=True,
            )
            if v != validation_event(validation) or v["operation_id"] in self.validations:
                raise AuthorizationPublicationConflict
            self.validations[v["operation_id"]] = validation
            return
        validation = self.validations.get(v["operation_id"])
        if validation is None:
            raise AuthorizationPublicationConflict
        self._require_validation_parents(
            validation,
            candidate_parents(
                operation=operation,
                approval=approval,
                effects=effects,
                custody=custody,
                lifecycle=lifecycle,
                pointer=self.pointer,
                binding=self.binding,
            ),
        )
        if operation.state.kind == "refresh":
            expected = dict(
                publication_events(
                    validation=validation,
                    operation=operation,
                    approval=approval,
                    prior_binding=self.binding,
                    prior_pointer=self.pointer,
                    binding_revision=self.binding_revision,
                    pointer_revision=self.pointer_revision,
                )
            )
            if (
                event.event_type != POINTER_PUBLISHED
                or v != expected[POINTER_PUBLISHED]
                or self._pending_pointer_event is not None
            ):
                raise AuthorizationPublicationConflict
            self.pointer, self.pointer_revision = v["pointer_record"], v["revision"]
        elif event.event_type == BINDING_PUBLISHED:
            expected = dict(
                publication_events(
                    validation=validation,
                    operation=operation,
                    approval=approval,
                    prior_binding=self.binding,
                    prior_pointer=self.pointer,
                    binding_revision=self.binding_revision,
                    pointer_revision=self.pointer_revision,
                )
            )
            if self._pending_pointer_event is not None or v != expected[BINDING_PUBLISHED]:
                raise AuthorizationPublicationConflict
            self._pending_pointer_event = expected[POINTER_PUBLISHED]
            self.binding, self._binding_event = v["binding_record"], event
            self.binding_revision = v["revision"]
        else:
            if (
                self._binding_event is None
                or v != self._pending_pointer_event
                or previous != self._binding_event
                or previous.sequence + 1 != event.sequence
            ):
                raise AuthorizationPublicationConflict
            self.pointer = v["pointer_record"]
            self.pointer_revision = v["revision"]
            self._pending_pointer_event = None

    def require_superseded_custody(self, value, custody):
        old = next((c for c in custody if c.record["subject_id"] == value["subject_id"]), None)
        if (
            old is None
            or old.state.status != "current"
            or self.pointer is None
            or value["bundle_kind"] != "credential"
            or (value["generation"], value["bundle_revision"])
            >= (self.pointer["generation"], self.pointer["bundle_revision"])
            or value["evidence_digest"] != value_digest(POINTER_SCHEMA_ID, self.pointer)
        ):
            raise AuthorizationPublicationConflict

    def require_current_custody(self, value):
        pointer = self.pointer
        if (
            pointer is None
            or value["bundle_kind"] != "credential"
            or any(
                value[k] != pointer[k]
                for k in ("authorization_id", "generation", "bundle_revision")
            )
        ):
            raise AuthorizationPublicationConflict

        validation = self.validations.get(value["operation_id"])
        if validation is None or pointer["validation_fact_digest"] != validation.digest:
            raise AuthorizationPublicationConflict

    def require_quarantined_custody(self, value):
        quarantine = self.quarantines.get(value["operation_id"])
        if (
            quarantine is None
            or any(
                value[k] != quarantine[k]
                for k in ("authorization_id", "generation", "bundle_kind", "bundle_revision")
            )
            or value["evidence_digest"] != value_digest(QUARANTINE_SCHEMA_ID, quarantine)
        ):
            raise AuthorizationPublicationConflict

    def finish(self, custody):
        if self._pending_pointer_event is not None or (self.binding is None) != (
            self.pointer is None
        ):
            raise AuthorizationPublicationConflict
        if sum(c.state.status == "current" for c in custody) != int(self.pointer is not None):
            raise AuthorizationPublicationConflict
        if self.pointer is not None and not any(
            c.record["bundle_kind"] == "credential"
            and c.state.status == "current"
            and all(
                c.record[k] == self.pointer[k]
                for k in ("authorization_id", "generation", "bundle_revision")
            )
            for c in custody
        ):
            raise AuthorizationPublicationConflict
        return tuple(self.validations.values()), self.binding, self.pointer
