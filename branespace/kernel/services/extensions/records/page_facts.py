"""Private lookup over one detached page; contains no live authority or I/O."""

from branespace.kernel.domain.domain_records.pages import RecordPageEvidence, RecordSetEvidence
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


def _unique(values, key):
    result = {}
    for value in values:
        identity = key(value)
        if identity in result:
            raise RecordFieldsIntegrityError("Record page repeats a fact identity.")
        result[identity] = value
    return result


class RecordPageFacts:
    """Host-validator implementation detail, never a plugin repository or port."""

    def __init__(self, evidence):
        if type(evidence) not in (RecordPageEvidence, RecordSetEvidence):
            raise RecordFieldsIntegrityError("Record page evidence is invalid.")
        self._evidence = evidence
        self._branes = _unique(evidence.branes, lambda item: item.id)
        self._events = _unique(evidence.events, lambda item: item.id)
        self._relations = _unique(
            evidence.relations, lambda item: (item.relation_type, item.participants)
        )
        self._owners = _unique(evidence.ownerships, lambda item: item.resource_id)
        self._documents = _unique(evidence.documents, lambda item: item.version)
        self._versions = _unique(
            evidence.historical_versions,
            lambda item: (
                item.record_type_id,
                item.version.record_id,
                item.version.revision,
            ),
        )
        try:
            for brane in evidence.branes:
                require_brane_fact(
                    brane, self._events.get(brane.source_event_id), brane_type=brane.brane_type
                )
            for relation in evidence.relations:
                require_relation_fact(
                    relation,
                    self._events.get(relation.source_event_id),
                    relation_type=relation.relation_type,
                    participants=relation.participants,
                )
        except ResourceAuthorityError as exc:
            raise RecordFieldsIntegrityError(
                "Record page graph provenance is inconsistent."
            ) from exc
        self.branes = self.events = self.relations = self.ownership = self.record_fields = self

    def get_brane(self, brane_id):
        return self._branes.get(brane_id)

    def get_event(self, event_id):
        return self._events.get(event_id)

    def find_relation_by_type_and_participants(self, *, relation_type, participants):
        return self._relations.get((relation_type, tuple(participants)))

    def get_owned(self, resource_id, principal_scope):
        if principal_scope != self._evidence.principal:
            raise RecordFieldsIntegrityError("Record page private scope differs.")
        fact = self._owners.get(resource_id)
        if fact is not None and (fact.principal_id, fact.private_space_id) != (
            principal_scope.principal_id,
            principal_scope.private_space_id,
        ):
            raise RecordFieldsIntegrityError("Record page owner differs.")
        return fact

    def read(self, *, request, record_type_id, version):
        if (
            request != self._evidence.request.schema
            or record_type_id != self._evidence.request.record_type_id
        ):
            raise RecordFieldsIntegrityError("Record page document selector differs.")
        fact = self._documents.get(version)
        if fact is None:
            raise RecordFieldsIntegrityError("Record page document is missing.")
        return fact.document

    def resolve_version(self, *, request, record_type_id, record_id, revision):
        if (
            request != self._evidence.request.schema
            or self.get_owned(record_id, self._evidence.principal) is None
        ):
            raise RecordFieldsIntegrityError("Historical record page selector differs.")
        fact = self._versions.get((record_type_id, record_id, revision))
        return None if fact is None else fact.version
