"""Native Core Memory Job authorization lifecycle on the supplied SQLServer session."""

import heapq
from contextlib import closing

from pyodbc import Connection, DatabaseError

from branespace.data_layer.common.memory_corpus.job_records import (
    _live_record_from_row,
    _record_from_row,
    _require_authorization,
    _require_digest,
    _require_generation,
    _require_live_scan_limit,
    _require_text,
    _require_timestamp,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.snapshots import decode, encode
from branespace.data_layer.sqlserver.database.statements import iter_rows, native_error_number
from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
    validate_memory_revectorize_job_authorization_state,
    validate_memory_revectorize_job_authorization_transition,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
)
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
    MemoryRevectorizeLiveBuildConflict,
    MemoryRevectorizeLiveJobAuthorizationRecord,
)

_AUTHORIZATION_COLUMNS = (
    "\n    job_id,\n    authorization_json,\n    authorization_digest,\n    provider_id,\n    "
    "provider_plugin_id,\n    provider_activated_manifest_digest,\n    "
    "provider_runtime_artifact_revision,\n    memory_scope_id,\n    memory_scope_digest,\n   "
    " authority_scope_schema_id,\n    authority_scope_digest,\n    binding_schema_id,\n    "
    "binding_digest,\n    state,\n    acquisition_generation,\n    created_at,\n    "
    "updated_at,\n    last_acquired_at,\n    cancel_requested_at,\n    cutover_reserved_at,\n "
    "   invalidated_at\n"
)
_LIVE_SCAN_COLUMNS = (
    "\n    jobs.id AS live_job_id,\n    jobs.job_type AS live_job_type,\n    jobs.state AS "
    "live_job_state,\n    jobs.payload_json AS live_job_payload_json,\n    jobs.created_at "
    "AS live_job_created_at,\n    jobs.updated_at AS live_job_updated_at,\n    "
    "authorizations.job_id AS job_id,\n    authorizations.authorization_json AS "
    "authorization_json,\n    authorizations.authorization_digest AS "
    "authorization_digest,\n    authorizations.provider_id AS provider_id,\n    "
    "authorizations.provider_plugin_id AS provider_plugin_id,\n    "
    "authorizations.provider_activated_manifest_digest AS "
    "provider_activated_manifest_digest,\n    "
    "authorizations.provider_runtime_artifact_revision AS "
    "provider_runtime_artifact_revision,\n    authorizations.memory_scope_id AS "
    "memory_scope_id,\n    authorizations.memory_scope_digest AS memory_scope_digest,\n    "
    "authorizations.authority_scope_schema_id AS authority_scope_schema_id,\n    "
    "authorizations.authority_scope_digest AS authority_scope_digest,\n    "
    "authorizations.binding_schema_id AS binding_schema_id,\n    "
    "authorizations.binding_digest AS binding_digest,\n    authorizations.state AS state,\n "
    "   authorizations.acquisition_generation AS acquisition_generation,\n    "
    "authorizations.created_at AS created_at,\n    authorizations.updated_at AS "
    "updated_at,\n    authorizations.last_acquired_at AS last_acquired_at,\n    "
    "authorizations.cancel_requested_at AS cancel_requested_at,\n    "
    "authorizations.cutover_reserved_at AS cutover_reserved_at,\n    "
    "authorizations.invalidated_at AS invalidated_at\n"
)


class SQLServerMemoryRevectorizeJobAuthorizationStore:
    def __init__(self, connection: Connection, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def latest_job_id(self, *, provider_id: str, memory_scope_id: str) -> str | None:
        with closing(
            iter_rows(
                self._connection,
                (
                    "SELECT job_id,created_at,creation_order FROM "
                    "memory_revectorization_job_authorizations WHERE (CASE WHEN "
                    "CONVERT(varbinary(max),provider_id)=CONVERT(varbinary(max),%(provider)"
                    "s) THEN 0 WHEN provider_id IS NULL OR %(provider)s IS NULL THEN NULL "
                    "ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),memory_scope_id)=C"
                    "ONVERT(varbinary(max),%(scope)s) THEN 0 WHEN memory_scope_id IS NULL "
                    "OR %(scope)s IS NULL THEN NULL ELSE 1 END)=0"
                ),
                {"provider": provider_id, "scope": memory_scope_id},
            )
        ) as records:
            latest = max(
                records,
                key=lambda record: (record["created_at"], record["creation_order"]),
                default=None,
            )
        return None if latest is None else latest["job_id"]

    def create(
        self, *, authorization: MemoryRevectorizeJobAuthorization, now: str
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        self._transactions.require_writable(self._connection)
        exact_authorization = _require_authorization(authorization)
        exact_now = _require_timestamp("now", now)
        self._require_matching_nonterminal_job(exact_authorization)
        payload = exact_authorization.payload
        provider = payload["provider"]
        memory_scope = payload["memory_scope"]
        authority_scope = payload["authority_scope"]
        binding = payload["binding"]
        try:
            authorization_json = encode(dict(payload))
        except ValueError as exc:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization must be JSON-serializable."
            ) from exc
        try:
            row = mutate_returning(
                self._connection,
                self._transactions,
                (
                    "INSERT INTO memory_revectorization_job_authorizations ( job_id, "
                    "authorization_json, authorization_digest, provider_id, "
                    "provider_plugin_id, provider_activated_manifest_digest, "
                    "provider_runtime_artifact_revision, memory_scope_id, "
                    "memory_scope_digest, authority_scope_schema_id, "
                    "authority_scope_digest, binding_schema_id, binding_digest, state, "
                    "acquisition_generation, created_at, updated_at, last_acquired_at, "
                    "cancel_requested_at, cutover_reserved_at, invalidated_at ) VALUES "
                    "(%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, "
                    "%(10)s, %(11)s, %(12)s, %(13)s, 'active', 0, %(14)s, %(15)s, NULL, "
                    "NULL, NULL, NULL)"
                ),
                (
                    exact_authorization.job_id,
                    authorization_json,
                    exact_authorization.digest,
                    provider["provider_id"],
                    provider["provider_plugin_id"],
                    provider["activated_manifest_digest"],
                    provider["runtime_artifact_revision"],
                    memory_scope["memory_scope_id"],
                    memory_scope["digest"],
                    authority_scope["schema_id"],
                    authority_scope["digest"],
                    binding["schema_id"],
                    binding["digest"],
                    exact_now,
                    exact_now,
                ),
                select="SELECT * FROM memory_revectorization_job_authorizations WHERE job_id=%(1)s",
                select_bindings=("1",),
            )
        except DatabaseError as error:
            if native_error_number(error) == 50027:
                raise MemoryRevectorizeLiveBuildConflict(
                    "A Memory build is already active."
                ) from None
            raise
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization was not persisted."
            )
        return _record_from_row(row, decode=decode)

    def get(self, job_id: str) -> MemoryRevectorizeJobAuthorizationRecord | None:
        exact_job_id = _require_text("job_id", job_id)
        row = native_row(
            self._connection,
            (
                "SELECT job_id, authorization_json, authorization_digest, provider_id, "
                "provider_plugin_id, provider_activated_manifest_digest, "
                "provider_runtime_artifact_revision, memory_scope_id, memory_scope_digest, "
                "authority_scope_schema_id, authority_scope_digest, binding_schema_id, "
                "binding_digest, state, acquisition_generation, created_at, updated_at, "
                "last_acquired_at, cancel_requested_at, cutover_reserved_at, "
                "invalidated_at FROM memory_revectorization_job_authorizations WHERE "
                "job_id = %(1)s"
            ),
            native_bindings((exact_job_id,)),
        )
        return None if row is None else _record_from_row(row, decode=decode)

    def list_live(self, *, limit: int) -> tuple[MemoryRevectorizeLiveJobAuthorizationRecord, ...]:
        """Return one bounded, deterministic startup-recovery snapshot."""
        exact_limit = _require_live_scan_limit(limit)
        with closing(
            iter_rows(
                self._connection,
                (
                    f"SELECT "
                    f"{_LIVE_SCAN_COLUMNS}"
                    f" FROM jobs LEFT JOIN memory_revectorization_job_authorizations "
                    f"authorizations ON authorizations.job_id=jobs.id WHERE (CASE WHEN "
                    f"CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),%(job_type)s)"
                    f" THEN 0 WHEN jobs.job_type IS NULL OR %(job_type)s IS NULL THEN NULL ELSE "
                    f"1 END)=0 AND jobs.state IN ('queued','running')"
                ),
                {"job_type": MEMORY_REVECTORIZE_JOB_TYPE},
            )
        ) as candidates:
            rows = heapq.nsmallest(
                exact_limit,
                candidates,
                key=lambda record: (
                    record["last_acquired_at"] is not None,
                    record["last_acquired_at"] or "",
                    record["live_job_created_at"],
                    record["live_job_id"],
                ),
            )
        if len(rows) > exact_limit:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization live scan exceeded its limit."
            )
        records: list[MemoryRevectorizeLiveJobAuthorizationRecord] = []
        previous_ordering_key: tuple[int, str, str, str] | None = None
        seen_job_ids: set[str] = set()
        for row in rows:
            record = _live_record_from_row(row, decode=decode)
            last_acquired_at = record.authorization_record.last_acquired_at
            ordering_key = (
                int(last_acquired_at is not None),
                "" if last_acquired_at is None else last_acquired_at,
                record.job.created_at,
                record.job.id,
            )
            if record.job.id in seen_job_ids or (
                previous_ordering_key is not None and ordering_key <= previous_ordering_key
            ):
                raise MemoryRevectorizationValidationError(
                    "Memory revectorization live scan evidence is duplicate or unordered."
                )
            seen_job_ids.add(record.job.id)
            previous_ordering_key = ordering_key
            records.append(record)
        return tuple(records)

    def acquire(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_state: MemoryRevectorizeJobAuthorizationState,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        self._transactions.require_writable(self._connection)
        exact_job_id = _require_text("job_id", job_id)
        exact_digest = _require_digest("authorization_digest", authorization_digest)
        exact_state = validate_memory_revectorize_job_authorization_state(expected_state)
        if exact_state is MemoryRevectorizeJobAuthorizationState.INVALIDATED:
            raise MemoryRevectorizationValidationError(
                "invalidated Memory revectorization authority cannot be acquired."
            )
        exact_now = _require_timestamp("now", now)
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE memory_revectorization_job_authorizations SET "
                "acquisition_generation = acquisition_generation + 1, last_acquired_at = "
                "%(1)s, updated_at = %(2)s WHERE job_id = %(3)s AND authorization_digest = "
                "%(4)s AND state = %(5)s AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = "
                "memory_revectorization_job_authorizations.job_id AND (CASE WHEN "
                "CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),%(6)s) THEN "
                "0 WHEN jobs.job_type IS NULL OR %(6)s IS NULL THEN NULL ELSE 1 END)=0 AND "
                "jobs.state IN ('queued', 'running') )"
            ),
            (
                exact_now,
                exact_now,
                exact_job_id,
                exact_digest,
                exact_state.value,
                MEMORY_REVECTORIZE_JOB_TYPE,
            ),
            select="SELECT * FROM memory_revectorization_job_authorizations WHERE job_id=%(3)s",
            select_bindings=("3",),
        )
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization is unavailable for acquisition."
            )
        return _record_from_row(row, decode=decode)

    def reserve_cutover(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        self._transactions.require_writable(self._connection)
        exact_job_id = _require_text("job_id", job_id)
        exact_digest = _require_digest("authorization_digest", authorization_digest)
        exact_generation = _require_generation(expected_acquisition_generation)
        exact_now = _require_timestamp("now", now)
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE memory_revectorization_job_authorizations SET state = "
                "'cutover_reserved', updated_at = %(1)s, cutover_reserved_at = %(2)s WHERE "
                "job_id = %(3)s AND authorization_digest = %(4)s AND state = 'active' AND "
                "acquisition_generation = %(5)s AND EXISTS (SELECT 1 FROM settings WHERE "
                "(CASE WHEN CONVERT(varbinary(max),settings.scope_type)=CONVERT(varbinary(m"
                "ax),%(6)s) THEN 0 WHEN settings.scope_type IS NULL OR %(6)s IS NULL THEN "
                "NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),settings.scope_id"
                ")=CONVERT(varbinary(max),memory_revectorization_job_authorizations.provide"
                "r_plugin_id) THEN 0 WHEN settings.scope_id IS NULL OR "
                "memory_revectorization_job_authorizations.provider_plugin_id IS NULL THEN "
                "NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),settings.setting_"
                "key)=CONVERT(varbinary(max),%(7)s) THEN 0 WHEN settings.setting_key IS "
                "NULL OR %(7)s IS NULL THEN NULL ELSE 1 END)=0 AND ((CASE "
                "[__core__].core_json_type(settings.value_json,NULL,NULL) WHEN 0 THEN "
                "'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
                "WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='object' AND (CASE "
                "[__core__].core_json_type(settings.value_json,N'$',N'revision') WHEN 0 "
                "THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                "'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string') AND "
                "(CASE WHEN CONVERT(varbinary(max),([__core__].core_json_scalar(settings.va"
                "lue_json,N'$',N'revision',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),([__core__].core_jso"
                "n_scalar(memory_revectorization_job_authorizations.authorization_json,N'$'"
                ",N'desired_settings_revision',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8)) THEN 0 WHEN "
                "([__core__].core_json_scalar(settings.value_json,N'$',N'revision',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR "
                "([__core__].core_json_scalar(memory_revectorization_job_authorizations.aut"
                "horization_json,N'$',N'desired_settings_revision',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) IS NULL THEN NULL ELSE 1 END)=0)"
            ),
            (
                exact_now,
                exact_now,
                exact_job_id,
                exact_digest,
                exact_generation,
                PLUGIN_SETTINGS_SCOPE_TYPE,
                PLUGIN_SETTINGS_DOCUMENT_KEY,
            ),
            select="SELECT * FROM memory_revectorization_job_authorizations WHERE job_id=%(3)s",
            select_bindings=("3",),
        )
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization cutover reservation lost its settings or lifecycle fence."
            )
        return _record_from_row(row, decode=decode)

    def transition(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_state: MemoryRevectorizeJobAuthorizationState,
        expected_acquisition_generation: int,
        state: MemoryRevectorizeJobAuthorizationState,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        self._transactions.require_writable(self._connection)
        exact_job_id = _require_text("job_id", job_id)
        exact_digest = _require_digest("authorization_digest", authorization_digest)
        exact_expected_state = validate_memory_revectorize_job_authorization_state(expected_state)
        exact_generation = _require_generation(expected_acquisition_generation)
        exact_state = validate_memory_revectorize_job_authorization_state(state)
        if exact_state is MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED:
            raise MemoryRevectorizationValidationError(
                "cutover reservation requires reserve_cutover."
            )
        validate_memory_revectorize_job_authorization_transition(exact_expected_state, exact_state)
        exact_now = _require_timestamp("now", now)
        timestamp_assignment = {
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED: (
                "cancel_requested_at = %(3)s",
                (exact_now,),
            ),
            MemoryRevectorizeJobAuthorizationState.INVALIDATED: (
                "invalidated_at = %(3)s",
                (exact_now,),
            ),
        }.get(exact_state)
        if timestamp_assignment is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization cannot transition to active."
            )
        assignment, assignment_parameters = timestamp_assignment
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                f"UPDATE memory_revectorization_job_authorizations SET state = %(1)s, "
                f"updated_at = %(2)s, "
                f"{assignment}"
                f" WHERE job_id = %(4)s AND authorization_digest = %(5)s AND state = %(6)s "
                f"AND acquisition_generation = %(7)s"
            ),
            (
                exact_state.value,
                exact_now,
                *assignment_parameters,
                exact_job_id,
                exact_digest,
                exact_expected_state.value,
                exact_generation,
            ),
            select="SELECT * FROM memory_revectorization_job_authorizations WHERE job_id=%(4)s",
            select_bindings=("4",),
        )
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization transition lost its fence."
            )
        return _record_from_row(row, decode=decode)

    def _require_matching_nonterminal_job(
        self, authorization: MemoryRevectorizeJobAuthorization
    ) -> None:
        row = native_row(
            self._connection,
            "SELECT job_type, state, payload_json FROM jobs WHERE id = %(1)s",
            native_bindings((authorization.job_id,)),
        )
        if (
            row is None
            or row["job_type"] != MEMORY_REVECTORIZE_JOB_TYPE
            or row["state"] not in ("queued", "running")
        ):
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization requires its exact nonterminal Job."
            )
        try:
            metadata = MemoryRevectorizeJobMetadata.from_payload(decode(row["payload_json"]))
        except (ValueError, MemoryRevectorizationValidationError) as exc:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job metadata is invalid."
            ) from exc
        if metadata.digest != authorization.payload["job_metadata_digest"]:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job metadata does not match authorization."
            )
        authorization_payload = authorization.payload
        metadata_payload = metadata.payload
        for field_name in (
            "job_type",
            "provider",
            "memory_scope",
            "target_embedding",
            "desired_settings_revision",
            "binding",
            "authority_scope",
        ):
            if authorization_payload[field_name] != metadata_payload[field_name]:
                raise MemoryRevectorizationValidationError(
                    "Memory revectorization Job metadata does not match authorization."
                )
